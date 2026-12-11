# -*- coding: utf-8 -*-
"""bmdrt（NUTS + PSIS-LOO）合成谱命中基准：与 ls_bench 同一批谱对照。

回答的问题
----------
LS 基准定罪了 LS（K 命中 54.8%，判据救不回，见 ls_rescore/ls_acf_eval）。
面板主链路 bmdrt 在**同一批合成谱**（同 make_spectrum 同 seed，逐位相同）上
命中率是多少？

口径（与面板 bmdrt_auto 一致）
------------------------------
bm_real.run(krange='1,3', auto_mechanism=True, include_L=None,
kk_mode='warn', flip_im=False, quick=False, likelihood='free', seed=0)。
预算用 bm_real.KW 默认（3000 warmup + 1000 samples × 3 链），不降档。
判定：K = best['K']；扩散档 = best['auto_mechanism']['choice'] 经
_from_bmd_diff 翻译成面板口径（Winf→W）。状态 = k_selection_status。

并行方式（重要教训）
--------------------
numpyro 全局栈线程并发必崩 → 必须分进程；ProcessPoolExecutor 的 worker 在
Windows 上跑完 run() 落盘后仍可能卡退出（jax 线程池不让 atexit 收尾，主进程
收不到返回值）→ 本脚本用**子进程 + 落盘行文件**：--case N 单条模式把结果
写 reports/bmdrt_bench_rows/caseN.json，调度模式 Popen 轮询该文件，超时
直接 kill，整批不受单条挂死牵连。

用法
----
    python tools/ls_bench_bayes.py --smoke                 # 前2条
    python tools/ls_bench_bayes.py --workers 4             # 全矩阵42条
    python tools/ls_bench_bayes.py --case 7                # 单条（内部用）
输出：reports/ls_bench_bayes_rows.csv + 汇总打印。
"""
from __future__ import annotations

import argparse
import contextlib
import os
import json
import io
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROWS = ROOT / 'reports' / 'bmdrt_bench_rows'
PY = sys.executable


# ---------------------------------------------------------------------------
# 单条 worker：跑一条谱，行结果落盘 JSON，进程干净退出
# ---------------------------------------------------------------------------
def run_case(idx, layout, K, diff, noise, seed, budget='full'):
    from ls_bench import make_spectrum
    import pandas as pd
    f, Z, truth = make_spectrum(K, layout, seed, diff=diff, noise=noise)
    import bm_real
    if BUDGETS.get(budget):
        bm_real.KW.update(BUDGETS[budget])
    outdir = ROOT / 'workspace' / 'results' / 'bmdrt_bench' / f'c{idx:02d}'
    outdir.mkdir(parents=True, exist_ok=True)
    bm_real.OUT = outdir
    tmp = outdir / f'bench_in_{idx}.csv'
    pd.DataFrame({'freq_Hz': f, 'Zre_ohm': Z.real,
                  'Zim_ohm': Z.imag}).to_csv(tmp, index=False)
    row = dict(case=idx, K_true=truth['K'], diff_true=truth['diff'] or 'none',
               layout=truth['layout'], noise=truth['noise'], seed=truth['seed'],
               secs=None, status=None, K_got=None, diff_got=None,
               grade=None, elpd=None, err=None, budget=budget,
               retry_on=RETRY_ON)
    t0 = time.perf_counter()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            best = bm_real.run(str(tmp), krange='1,3', auto_mechanism=True,
                               include_L=None, kk_mode='warn', flip_im=False,
                               quick=False, seed=0, likelihood='free',
                               ref_rwp=False)
        from fit_engine import _from_bmd_diff
        mech = best.get('auto_mechanism') or {}
        row.update(
            K_got=int(best.get('K') or 0) or None,
            diff_got=(_from_bmd_diff(mech.get('choice')) or 'none'),
            status=str(best.get('selection_status')
                       or best.get('k_selection_status') or ''),
            mech_status=str(mech.get('status') or ''),
            grade=best.get('grade', best.get('sample_grade')),
            elpd=best.get('elpd', best.get('elpd_loo')))
    except SystemExit as e:
        row['err'] = f'SystemExit: {str(e)[:120]}'
    except Exception as e:                          # noqa: BLE001
        row['err'] = f'{type(e).__name__}: {str(e)[:120]}'
    row['secs'] = round(time.perf_counter() - t0, 1)
    row['K_ok'] = row['K_got'] == truth['K']
    row['diff_ok'] = str(row['diff_got']) == str(truth['diff'] or 'none')
    ROWS.mkdir(parents=True, exist_ok=True)
    (ROWS / f'case{idx:03d}.json').write_text(
        json.dumps(row, ensure_ascii=False, default=str), encoding='utf-8')
    return row


# ---------------------------------------------------------------------------
# 调度：子进程 + 轮询落盘文件
# ---------------------------------------------------------------------------
PER_CASE_CAP = 7200        # 单条上限 120min（krange1,3 三模型采样，K≥2 串行即近 60min）

#: 预算档位。full = bm_real.KW 默认（3000/1000×3 链），与已入库的行同口径；
#: screen = 1500/600×2 链，约 2.5–3× 快，但 R̂/ESS 会变差、分级会漂，
#: **只能拿来做「改判据前后」的 A/B 对照，不能与历史行直接比**。
BUDGETS = {
    'full': None,
    'screen': dict(n_warmup=1500, n_samples=600, num_chains=2),
}
#: F1+F2 重试路径默认关（bm_real.RETRY_ENABLED）。跑基准时必须记进行里，
#: 否则开了重试的行与没开的行混在同一张命中率表里，数字没有解释。
RETRY_ON = str(os.environ.get('BMDRT_RETRY', '')).strip().lower() in (
    '1', 'true', 'yes', 'on')


def schedule(jobs, workers, budget='full'):
    jobs = list(jobs)
    ROWS.mkdir(parents=True, exist_ok=True)
    running, results = [], []
    qi = 0
    t_start = time.perf_counter()
    while qi < len(jobs) or running:
        while qi < len(jobs) and len(running) < workers:
            idx = jobs[qi][0]
            rowf = ROWS / f'case{idx:03d}.json'
            if rowf.exists():
                r = None
                try:                    # 已完成的直接收录（中断续跑）
                    r = json.loads(rowf.read_text(encoding='utf-8'))
                except Exception:
                    r = None
                # 预算档不同的旧行不能复用——full 与 screen 的 ESS/分级
                # 不是同一个口径，混进同一批会让命中率看着变了、其实只是档位变了
                if r is not None and str(r.get('budget') or 'full') == budget:
                    results.append(r)
                    _print_done(r, len(results), len(jobs))
                    qi += 1
                    continue
                rowf.unlink(missing_ok=True)
            p = subprocess.Popen(
                [PY, str(Path(__file__)), '--case', str(idx),
                 '--budget', budget],
                cwd=str(ROOT), stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT)
            # t0 必须是**这条**的启动时刻。旧版这里写的是整批的 t_start，
            # 于是 cap 判定变成「开跑以来经过的时间 > 7200s」——串行跑到第 25 条
            # （累计 1.93h）时，后面每一条一启动就立刻被判超时 kill，18 条
            # K≥3 全部记成 timeout，看着像"K≥3 跑不动"，其实是计时器错。
            running.append([p, jobs[qi], time.perf_counter(), rowf])
            qi += 1
        time.sleep(5)
        for item in list(running):
            p, job, t0, rowf = item
            if rowf.exists():
                results.append(json.loads(rowf.read_text(encoding='utf-8')))
                running.remove(item)
                _print_done(results[-1], len(results), len(jobs))
            elif time.perf_counter() - t0 > PER_CASE_CAP:
                p.kill()
                r = dict(case=job[0], K_true=job[2],
                         diff_true=job[3] or 'none', layout=job[1],
                         noise=job[4], seed=job[5],
                         secs=round(time.perf_counter() - t0, 1),
                         status='timeout', K_got=None, diff_got=None,
                         grade=None, elpd=None, err='killed at cap',
                         budget=budget, K_ok=False, diff_ok=False)
                results.append(r)
                running.remove(item)
                _print_done(r, len(results), len(jobs))
            elif p.poll() is not None:      # 进程死了但没落盘
                r = dict(case=job[0], K_true=job[2],
                         diff_true=job[3] or 'none', layout=job[1],
                         noise=job[4], seed=job[5],
                         secs=round(time.perf_counter() - t0, 1),
                         status='crash', K_got=None, diff_got=None,
                         grade=None, elpd=None,
                         err=f'exitcode {p.returncode} 无行文件',
                         budget=budget, K_ok=False, diff_ok=False)
                results.append(r)
                running.remove(item)
                _print_done(r, len(results), len(jobs))
    return results


def _print_done(r, done, total):
    flag = '✓' if r.get('K_ok') and r.get('diff_ok') else '✗'
    print(f'  [{done}/{total}] {flag} 真值K={r["K_true"]}'
          f'{"" if r["diff_true"] == "none" else "+" + r["diff_true"]} '
          f'{r["layout"]} n={r["noise"]*100:.1f}% → K={r.get("K_got")} '
          f'档={r.get("diff_got")} [{r.get("status")}] g={r.get("grade")} '
          f'{r.get("secs")}s', flush=True)


def report(results):
    import numpy as np
    import pandas as pd
    df = pd.DataFrame(results).sort_values('case')
    if df.get('retry_on', pd.Series(dtype=bool)).nunique(dropna=False) > 1:
        print('⚠ 本批混有开/关 F1+F2 重试的行，命中率不可直接解读')
    if df.get('budget', pd.Series(dtype=str)).nunique(dropna=False) > 1:
        print('⚠ 本批混有 full/screen 预算的行，命中率不可直接解读')
    csv = ROOT / 'reports' / 'ls_bench_bayes_rows.csv'
    df.to_csv(csv, index=False, encoding='utf-8-sig')
    n = len(df)
    print(f'\n=== bmdrt 汇总（N={n}）===')
    print(f'K 命中：{df.K_ok.mean():.1%}（{int(df.K_ok.sum())}/{n}）')
    print(f'扩散档命中：{df.diff_ok.mean():.1%}')
    print(f'双命中：{(df.K_ok & df.diff_ok).mean():.1%}')
    print(f'状态分布：{df.status.value_counts(dropna=False).to_dict()}')
    print(f'单条中位耗时：{df.secs.median():.0f}s；K 偏差中位：'
          f'{float(np.median(df.K_got - df.K_true)):+.1f}；低估条数：'
          f'{int(((df.K_got - df.K_true) < 0).sum())}；'
          f'高估条数：{int(((df.K_got - df.K_true) > 0).sum())}')
    g = df.groupby(df.K_true.astype(int)).agg(
        n=('K_ok', 'size'), K_ok=('K_ok', 'mean'), diff_ok=('diff_ok', 'mean'),
        med_s=('secs', 'median'))
    print('\n按真值 K 分组：')
    print(g.round(3).to_string())
    print(f'\n明细：{csv}')
    return 0


def main():
    from ls_bench import build_cases
    ap = argparse.ArgumentParser()
    ap.add_argument('--smoke', action='store_true')
    ap.add_argument('--workers', type=int,
                    default=max(2, min(6, (os.cpu_count() or 4) - 2)),
                    help='并行子进程数，默认取 min(6, 核数-2)')
    ap.add_argument('--budget', choices=sorted(BUDGETS), default='full',
                    help='full=与历史行同口径；screen≈2.5-3x快，'
                         '只能做 A/B 对照，不能与 full 行混比')
    ap.add_argument('--case', type=int, default=None)
    ap.add_argument('--only-k', type=int, nargs='*', default=None,
                    help='只跑指定真值 K 的用例（按全局编号）')
    ap.add_argument('--cap', type=int, default=None,
                    help='单条超时上限秒数，默认 PER_CASE_CAP')
    args = ap.parse_args()
    global PER_CASE_CAP
    if args.cap:
        PER_CASE_CAP = int(args.cap)

    sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]
    if args.case is not None:                # 单条 worker 模式
        cases = build_cases(quick=False)
        job = next(c for i, c in enumerate(cases) if i + 1 == args.case)
        run_case(args.case, *job, budget=args.budget)
        return 0
    cases = build_cases(quick=False)
    if args.smoke:
        cases = cases[:2]
    jobs = [(i + 1, *c) for i, c in enumerate(cases)]
    if args.only_k:
        jobs = [j for j in jobs if j[2] in set(args.only_k)]
    _b = BUDGETS[args.budget]
    _btxt = ('3000/1000×3 链（full，与历史行同口径）' if _b is None else
             f"{_b['n_warmup']}/{_b['n_samples']}×{_b['num_chains']} 链"
             '（screen：不可与 full 行混比）')
    print(f'bmdrt 命中基准：{len(jobs)} 条 × {args.workers} 子进程，'
          f'预算 {_btxt}，krange=1,3，cap={PER_CASE_CAP}s', flush=True)
    results = schedule(jobs, args.workers, budget=args.budget)
    return report(results)


if __name__ == '__main__':
    main()
