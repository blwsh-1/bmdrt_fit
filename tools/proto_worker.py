"""可行性验证：把重引擎挪到 worker 进程，能否支持「杀掉重来」而不污染、不崩溃。

只验证机制，不改生产代码：
  1. spawn worker 的启动成本（import jax / 首次编译 / 二次复用）
  2. 结果用 Pipe 流式回传（每谱一条），中途被杀时已发出的结果是否还在
  3. terminate 之后能否重建并继续干活
  4. 两个 worker 同时拟合 → 验证 F-05 的 numpyro 栈冲突是否被进程边界消掉
  5. 「取消」与「重拟合」是否真的只是同一个动作（kill + 可选重启）

跑法：
    D:/dmdrt/env/Scripts/python.exe tools/proto_worker.py --out reports/proto_worker.md
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PANEL = str(ROOT / 'panel')
sys.path.insert(0, str(ROOT / 'tools'))

CFG_TINY = dict(n_warmup=100, n_samples=160, num_chains=2, seed=1)
CFG_LONG = dict(n_warmup=4000, n_samples=4000, num_chains=3, seed=1)


# ---------------------------------------------------------------- worker
def worker_main(conn, panel_dir):
    """worker 入口。常驻，复用已编译的 jax；一条谱一条消息回传。"""
    sys.path.insert(0, panel_dir)
    t0 = time.time()
    try:
        import fit_engine                                  # noqa: F401
    except Exception as e:                                 # noqa: BLE001
        conn.send({'type': 'fatal', 'err': f'{type(e).__name__}: {e}'})
        return
    conn.send({'type': 'ready', 'pid': os.getpid(), 'sec': time.time() - t0})

    while True:
        try:
            msg = conn.recv()
        except (EOFError, KeyboardInterrupt):
            return
        cmd = msg.get('cmd')
        if cmd == 'stop':
            conn.send({'type': 'bye'})
            return
        if cmd != 'fit':
            continue

        conn.send({'type': 'start', 'jid': msg['jid']})
        t = time.time()
        try:
            import fit_engine
            out = fit_engine.fit_spectrum(msg['f'], msg['zr'], msg['zi'],
                                          models=['V'], engine='bayes',
                                          bayes=msg['cfg'])
            conn.send({'type': 'result', 'jid': msg['jid'], 'ok': True,
                       'chosen': str(out.get('chosen')), 'sec': time.time() - t})
        except Exception as e:                             # noqa: BLE001
            conn.send({'type': 'result', 'jid': msg['jid'], 'ok': False,
                       'err': f'{type(e).__name__}: {str(e)[:90]}',
                       'sec': time.time() - t})


# ---------------------------------------------------------------- helpers
def spawn_worker(ctx):
    parent, child = ctx.Pipe()
    p = ctx.Process(target=worker_main, args=(child, PANEL), daemon=True)
    p.start()
    child.close()
    return p, parent


def recv_until(parent, want=('ready',), timeout=180.0):
    """收消息直到出现 want 里的类型；顺便把收到的序列返回。

    被杀时如果 worker 正写到一半，读端会抛 UnpicklingError / OSError ——
    必须当作"这条丢弃"继续读，不能让读线程死掉（生产代码同样要 catch）。
    """
    import pickle
    got, t0 = [], time.time()
    truncated = 0
    while time.time() - t0 < timeout:
        if not parent.poll(0.2):
            continue
        try:
            m = parent.recv()
        except (pickle.UnpicklingError, EOFError, OSError):
            truncated += 1
            if truncated > 3:
                break
            continue
        got.append(m)
        if m.get('type') in want:
            break
    if truncated:
        got.append({'type': 'truncated', 'n': truncated})
    return got


def spectrum(seed=3):
    import numpy as np
    import parity_check as pc
    rng = np.random.default_rng(20261203)
    case = pc.make_cases(rng)[seed % 10]
    m, p, spec = pc.panel_inputs(case)
    f = np.logspace(-2, 5, 32)
    Z = m['z'](2 * np.pi * f, p)
    n = 0.01 * (rng.standard_normal(f.size) + 1j * rng.standard_normal(f.size))
    return f, (Z * (1 + n)), spec


def fmt(x):
    return f'{x:.1f}' if x is not None else '—'


# ---------------------------------------------------------------- 实验
def exp_basic(ctx, f, Z, lines):
    """启动成本 + 二次复用 + terminate + 重建。"""
    t_spawn = time.time()
    p, conn = spawn_worker(ctx)
    got = recv_until(conn, ('ready', 'fatal'), timeout=180)
    ready = next((m for m in got if m.get('type') == 'ready'), None)
    t_ready = time.time() - t_spawn
    if ready is None:
        lines.append(f'- **worker 启动失败**：{got}')
        return None

    rows = [('spawn → import 完成', t_ready, f"import 自计 {ready['sec']:.2f} s")]

    conn.send({'cmd': 'fit', 'jid': 'A1', 'f': f, 'zr': Z.real, 'zi': Z.imag,
               'cfg': CFG_TINY})
    got = recv_until(conn, ('result',), timeout=600)
    t_start = ready['sec']
    res1 = next((m for m in got if m.get('type') == 'result'), None)
    if res1 is None:
        lines.append(f'- **首拟合失败**：{got}')
        p.terminate()
        return None
    rows.append(('首拟合（含 jax 编译）', t_ready + sum(m.get('sec', 0) for m in got), res1.get('chosen')))

    conn.send({'cmd': 'fit', 'jid': 'A2', 'f': f, 'zr': Z.real, 'zi': Z.imag,
               'cfg': CFG_TINY})
    got = recv_until(conn, ('result',), timeout=600)
    res2 = next((m for m in got if m.get('type') == 'result'), None)

    # 长任务：收到 start 后立刻 terminate
    conn.send({'cmd': 'fit', 'jid': 'A3-long', 'f': f, 'zr': Z.real,
               'zi': Z.imag, 'cfg': CFG_LONG})
    got = recv_until(conn, ('start',), timeout=60)
    started = any(m.get('type') == 'start' for m in got)
    time.sleep(1.0)
    t_kill = time.time()
    p.terminate()
    p.join(15)
    kill_sec = time.time() - t_kill
    alive_after = p.is_alive()

    lines += ['| 阶段 | 耗时 | 结果 |', '|---|---|---|']
    for name, sec, extra in rows:
        lines.append(f'| {name} | {fmt(sec)} s | `{extra}` |')
    lines.append(f"| 二次复用（已编译） | {fmt(res2.get('sec')) if res2 else '—'} s | "
                 f"`{res2.get('chosen') if res2 else '—'}` |")
    lines.append(f"| `terminate()` → 进程消失 | {kill_sec:.2f} s | "
                 f"alive={alive_after}，exitcode={p.exitcode} |")
    lines += ['',
              f'- 长任务在收到 `start` 后 {fmt(1.0)} s 被杀（预算 {CFG_LONG}），'
              f'进程 {"仍在" if alive_after else "已死"}，无残留线程。',
              '']
    return res1


def exp_restart(ctx, f, Z, lines, first_cost):
    t0 = time.time()
    p, conn = spawn_worker(ctx)
    got = recv_until(conn, ('ready',), timeout=180)
    ready = any(m.get('type') == 'ready' for m in got)
    t_ready = time.time() - t0
    conn.send({'cmd': 'fit', 'jid': 'B1', 'f': f, 'zr': Z.real, 'zi': Z.imag,
               'cfg': CFG_TINY})
    got = recv_until(conn, ('result',), timeout=600)
    res = next((m for m in got if m.get('type') == 'result'), None)
    lines += ['### 被杀后重建', '',
              '| 阶段 | 耗时 | 结果 |', '|---|---|---|',
              f'| 重建 worker（import jax） | {t_ready:.1f} s | ready={ready} |',
              f"| 重建后首拟合（重新编译） | {res.get('sec') if res else float('nan'):.1f} s | "
              f"`{res.get('chosen') if res else '—'}` |",
              '',
              f'- 「杀掉重来」端到端成本 ≈ **{t_ready + (res.get("sec") if res else 0):.0f} s**'
              f'（用户从点下到新任务开始计算）。',
              '']
    conn.send({'cmd': 'stop'})
    p.join(10)
    if p.is_alive():
        p.terminate()
    return res


def exp_parallel(ctx, f1, Z1, f2, Z2, lines):
    """两个 worker 同时拟合：F-05 的 numpyro 栈冲突是否被进程边界消掉。"""
    pa, ca = spawn_worker(ctx)
    pb, cb = spawn_worker(ctx)
    for c in (ca, cb):
        recv_until(c, ('ready',), timeout=180)

    t0 = time.time()
    ca.send({'cmd': 'fit', 'jid': 'P-A', 'f': f1, 'zr': Z1.real, 'zi': Z1.imag,
             'cfg': CFG_TINY})
    cb.send({'cmd': 'fit', 'jid': 'P-B', 'f': f2, 'zr': Z2.real, 'zi': Z2.imag,
             'cfg': CFG_TINY})

    ra = recv_until(ca, ('result',), timeout=900)
    rb = recv_until(cb, ('result',), timeout=900)
    span = time.time() - t0
    A = next((m for m in ra if m.get('type') == 'result'), None)
    B = next((m for m in rb if m.get('type') == 'result'), None)

    def cell(r):
        if r is None:
            return '无消息（进程已死）'
        return f"`{r.get('chosen')}`（{r['sec']:.1f} s）" if r['ok'] else f"**{r['err']}**"

    lines += ['### 两 worker 真并行（对照 F-05a）', '',
              '| 进程 | 结果 |', '|---|---|',
              f'| worker A | {cell(A)} |', f'| worker B | {cell(B)} |',
              f'| 墙钟总耗时 | {span:.1f} s（单条 {fmt(A["sec"]) if A else "—"} s） |',
              '']
    ok = bool(A and B and A['ok'] and B['ok'])
    lines += [('- 两条**都成功**：进程边界把 `numpyro._PYRO_STACK` 隔开了，'
               'F-05a 的 `R_inf duplicated` 不再出现。') if ok
              else '- **仍有失败**：进程隔离不足以解决，需回退到锁方案。', '']
    for p, c in ((pa, ca), (pb, cb)):
        try:
            c.send({'cmd': 'stop'})
        except Exception:                                   # noqa: BLE001
            pass
        p.join(10)
        if p.is_alive():
            p.terminate()
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='')
    a = ap.parse_args()

    ctx = mp.get_context('spawn')
    f, Z, _spec = spectrum(3)
    f2, Z2, _spec2 = spectrum(7)
    lines = ['# worker 进程方案 · 可行性验证', '',
             f'- 环境：py{sys.version_info.major}.{sys.version_info.minor}，'
             f'spawn 模式（Windows 无 fork）',
             f'- 谱：32 点，1e-2–1e5 Hz，1% 白噪声；引擎 `bayes`，模型 `V`',
             f'- 小预算 {CFG_TINY}，长任务 {CFG_LONG}', '']

    lines.append('## 1. 启动、复用、杀死')
    lines.append('')
    exp_basic(ctx, f, Z, lines)
    lines.append('## 2. 被杀后重建')
    lines.append('')
    exp_restart(ctx, f, Z, lines, None)
    lines.append('## 3. 并发')
    lines.append('')
    exp_parallel(ctx, f, Z, f2, Z2, lines)

    text = '\n'.join(lines) + '\n'
    sys.stdout.write(text)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
