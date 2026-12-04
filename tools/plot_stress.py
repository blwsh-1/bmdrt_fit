# -*- coding: utf-8 -*-
"""出图路径压测：figure 泄漏（RSS）+ pyplot 全局状态串号。

对应 CODE_REVIEW_PLAN §4 B2 的「figure 泄漏（50 次 /api/plot 看 RSS）」与
§2 F-08 的 matplotlib 全局状态问题。直接在进程内调 `_make_plot`，绕过 HTTP，
测的是同一段代码。

用法：
  D:/dmdrt/env/Scripts/python.exe tools/plot_stress.py --n 50
  D:/dmdrt/env/Scripts/python.exe tools/plot_stress.py --threads 4   # 并发出图
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'panel'))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

import server


def rss_mb():
    """当前进程 RSS（MB）。Windows 走 psutil 不可用时退回 Win32 API。"""
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                        ('PeakWorkingSetSize', ctypes.c_size_t),
                        ('WorkingSetSize', ctypes.c_size_t),
                        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                        ('PagefileUsage', ctypes.c_size_t),
                        ('PeakPagefileUsage', ctypes.c_size_t)]
        pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
        ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize / 1024 / 1024
    except Exception:
        return float('nan')


OPTS = dict(show_data=True, show_fit=True, order='1', linecolor='auto',
            linestyle='auto', pointcolor='auto', marker='auto', model='auto',
            xaxis='auto', models='', resms='', styles={}, legendx=1.0,
            legendy=1.0, title='', legend={})


def pick_ids(n=3):
    with server.LOCK:
        sids = list(server.STATE['results'])[:n]
    return sids


def loop_serial(n, kinds):
    ids = pick_ids()
    if not ids:
        raise SystemExit('state.json 里没有结果，先跑一次拟合')
    server._make_plot(kinds[0], ids, dict(OPTS))          # 预热：字体缓存/编译
    base = rss_mb()
    nfig_before = len(plt.get_fignums())
    # 分 3 轮各 n 次：真泄漏会每轮线性增长；缓存/碎片化会在第 2 轮起走平。
    for r in range(3):
        b = rss_mb()
        t0 = time.time()
        for i in range(n):
            kind = kinds[i % len(kinds)]
            buf = server._make_plot(kind, ids[:1], dict(OPTS))
            if buf is None:
                raise SystemExit(f'{kind} 无可绘图数据')
        dt = time.time() - t0
        a = rss_mb()
        print(f'  第 {r+1} 轮 {n} 次：{b:.1f} → {a:.1f} MB '
              f'({a-b:+.1f} MB, {100*(a-b)/b:+.1f}%)，'
              f'{1000*dt/n:.0f} ms/张')
    after = rss_mb()
    nfig_after = len(plt.get_fignums())
    print(f'串行 {3*n} 次（{",".join(kinds)}）')
    print(f'  RSS {base:.1f} → {after:.1f} MB，累计 {after-base:+.1f} MB '
          f'({100*(after-base)/base:+.1f}%)')
    print(f'  未关闭 figure：{nfig_before} → {nfig_after}')
    return after - base


def loop_threads(n_thread, n_each):
    ids = pick_ids()
    errs = []
    outs = []

    def worker(k):
        try:
            for i in range(n_each):
                buf = server._make_plot('circuit', ids[:1], dict(OPTS))
                outs.append(buf is not None)
        except Exception as e:                     # noqa: BLE001
            errs.append(f'T{k}: {type(e).__name__}: {e}')

    font_before = matplotlib.rcParams['font.family']
    th = [threading.Thread(target=worker, args=(k,)) for k in range(n_thread)]
    t0 = time.time()
    for t in th:
        t.start()
    for t in th:
        t.join()
    dt = time.time() - t0
    font_after = matplotlib.rcParams['font.family']
    print(f'并发 {n_thread} 线程 × {n_each} 次 circuit 出图')
    print(f'  成功 {sum(outs)} / {n_thread*n_each}，异常 {len(errs)}，墙钟 {dt:.1f} s')
    for e in errs[:5]:
        print('   ', e)
    print(f"  font.family: {font_before} → {font_after}"
          + ('  ← 被改坏（应为 Microsoft YaHei）' if font_after != font_before else '  （未变）'))
    print(f'  残留未关闭 figure：{len(plt.get_fignums())}')


def probe_font_window(n=40):
    """证据：出电路图期间，进程级 font.family 会被改成 Times New Roman。

    `circuit_draw` 用 `set_circuit_font()` / `restore_font()` 做「存-改-还」，
    改的是 `matplotlib.rcParams`（进程级全局，不是线程级）。这里在另一个线程里
    高频采样，统计「有多少次采样看到非默认字体」——只要 >0，就说明同一时刻
    别的线程出图会拿到错误字体（中文标题变方块）。
    """
    ids = pick_ids()
    default = list(matplotlib.rcParams['font.family'])
    seen = {'other': 0, 'total': 0, 'values': set()}
    stop = threading.Event()

    def sampler():
        while not stop.is_set():
            v = list(matplotlib.rcParams['font.family'])
            seen['total'] += 1
            if v != default:
                seen['other'] += 1
                seen['values'].add(tuple(v))
            time.sleep(0.0005)          # 让出 GIL，否则采样线程会饿死主线程

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    try:
        for _ in range(n):
            server._make_plot('circuit', ids[:1], dict(OPTS))
    finally:
        stop.set()
        th.join(timeout=2)
    pct = 100.0 * seen['other'] / max(seen['total'], 1)
    print(f'电路图出图期间采样 {seen["total"]} 次：'
          f'{seen["other"]} 次看到字体被改（{pct:.1f}%）')
    print(f'  默认 {default}；被改成 {sorted(seen["values"])}')
    print('  结论：' + ('全局字体在出图窗口内被改写 → 并发出图会串字体'
                       if seen['other'] else '本次未捕捉到改写窗口'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=50)
    ap.add_argument('--kinds', default='fit,compare,bode,resid,circuit')
    ap.add_argument('--threads', type=int, default=0)
    ap.add_argument('--each', type=int, default=5)
    ap.add_argument('--probe', action='store_true')
    a = ap.parse_args()
    print(f'已恢复 {len(server.STATE["results"])} 条结果')
    if a.probe:
        probe_font_window(a.n)
    elif a.threads:
        loop_threads(a.threads, a.each)
    else:
        loop_serial(a.n, a.kinds.split(','))


if __name__ == '__main__':
    main()
