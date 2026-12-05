# -*- coding: utf-8 -*-
"""在高斯 RBF 系统上重标定残差比 λ 选择器，与 cv1se / GCV 对比判 K。

背景
----
`drt.py` 非负路径用残差比（χ² ≤ (1+tol)·χ²_min 的最大 λ，tol=5%），
直接套到高斯会偏弱正则：实测 λ 小 1–2 个量级，峰数变多（高噪 K=1 由
1 峰变 5 峰，close K=3 由 2 峰变 7 峰）。原因是惩罚尺度（二阶差分 LᵀL
vs 精确导数内积 M）和 χ²(λ) 形状都不同，tol 与网格不可照搬。

本脚本做离线标定：扫 tol ∈ {0.1%,0.5%,1%,5%} × 网格平移 {0,+1,+2} 个
数量级，在同一批 42 条合成谱上与 cv1se-3 / cv1se-5 / GCV 比：
  1) 播种窗覆盖率（K_drt±1，含 LARGE_K_MIN=4 跳过）
  2) K 命中率、偏差方向、W 谱覆盖

用法：python tools/drt_lambda_bench.py
输出：reports/drt_lambda_bench.md / drt_lambda_bench.csv
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                              # noqa: E402

from ls_bench import build_cases, make_spectrum  # noqa: E402
from drt_gaussian import build_system, _solve_nn, analyze_peaks  # noqa: E402

GRID = np.logspace(-7, 2, 51)
TOLS = (0.05, 0.10, 0.20, 0.40)
SHIFTS = (0, 1, 2)


def chi2_curve(f, Z, shift=0):
    """固定高斯系统，在平移后的网格上重算 χ² 曲线（51 次 NNLS）。

    平移必须重算 χ²：χ²(λ×100) ≠ χ²(λ)，直接把选出的 λ 乘 100 会选出
    残差比阈值根本不满足的点。
    """
    s = build_system(f, Z, mode='pyDRTtools', derivative_order=1)
    A, M, b = s['A'], s['M'], s['b']
    AtA, Atb = A.T @ A, A.T @ b
    grid = GRID * 10.0 ** shift
    out = []
    for lam in grid:
        x = _solve_nn(AtA + lam * M, Atb)
        out.append(float(np.sum((A @ x - b) ** 2)))
    return grid, np.asarray(out, float)


def pick_rr(grid, c2, tol):
    """残差比：χ² ≤ (1+tol)·min 的最大 λ。"""
    ok = np.where(c2 <= c2.min() * (1.0 + tol))[0]
    j = int(ok.max()) if len(ok) else 0
    return float(grid[j])


def n_peaks(f, Z, lam=None, **kw):
    try:
        r = analyze_peaks(f, Z, lam=lam, **kw)
        return len(r['peaks']), int(r['n_supported']), float(r['lambda_'])
    except Exception:                            # noqa: BLE001
        return -1, -1, np.nan


def cover(kd, kt, skip=True):
    if kd < 1:
        return False
    lo, hi = max(1, kd - 1), min(5, kd + 1)
    if skip and hi >= 4 and hi == kd + 1:
        hi = kd
    return lo <= kt <= hi


def main():
    cases = build_cases(quick=False)
    rows = []
    t0 = time.perf_counter()
    for i, (layout, K, diff, noise, seed) in enumerate(cases, 1):
        f, Z, truth = make_spectrum(K, layout, seed, diff=diff, noise=noise)
        curves = {sh: chi2_curve(f, Z, sh) for sh in SHIFTS}
        row = dict(K_true=K, diff=diff or 'none', layout=layout,
                   noise=noise, seed=seed)
        for tag, kw in (('cv1se3', dict(lambda_method='cv1se', cv_k=3)),
                        ('cv1se5', dict(lambda_method='cv1se', cv_k=5)),
                        ('gcv', dict(lambda_method='gcv'))):
            n, ns, lam = n_peaks(f, Z, **kw)
            row[f'{tag}_n'], row[f'{tag}_sup'], row[f'{tag}_lam'] = n, ns, lam
        for tol in TOLS:
            for sh in SHIFTS:
                grid, c2 = curves[sh]
                lam = pick_rr(grid, c2, tol)
                n, ns, _ = n_peaks(f, Z, lam=lam, lambda_method='manual')
                row[f'rr_t{tol}_s{sh}_n'] = n
                row[f'rr_t{tol}_s{sh}_sup'] = ns
                row[f'rr_t{tol}_s{sh}_lam'] = lam
        rows.append(row)
        if i % 8 == 0:
            print(f'  {i}/{len(cases)}  ({time.perf_counter()-t0:.0f}s)',
                  flush=True)

    import pandas as pd
    df = pd.DataFrame(rows)
    plain = df[df['diff'] == 'none']
    wspec = df[df['diff'] == 'W']

    def stats(col):
        n = plain[col]
        kd = n.astype(int)
        cov = np.mean([cover(a, b) for a, b in zip(kd, plain.K_true)])
        hit = float(np.mean(kd == plain.K_true))
        d = kd - plain.K_true
        w = wspec[col].astype(int)
        wcov = np.mean([cover(a, b) for a, b in zip(w, wspec.K_true)]) \
            if len(wspec) else np.nan
        win = np.mean([min(5, max(1, a) + 1) - max(1, max(1, a) - 1) + 1
                       for a in kd]) if len(kd) else np.nan
        return dict(cover=cov, hit=hit, low=int((d < 0).sum()),
                    same=int((d == 0).sum()), high=int((d > 0).sum()),
                    w_cov=wcov, win=win)

    names = [('cv1se3', '高斯 cv1se-3'), ('cv1se5', '高斯 cv1se-5'),
             ('gcv', '高斯 GCV')]
    for tol in TOLS:
        for sh in SHIFTS:
            names.append((f'rr_t{tol}_s{sh}', f'残差比 tol={tol:.1%} 网格×10^{sh}'))

    lines = []
    for key, label in names:
        s = stats(f'{key}_n')
        lines.append((label, s['cover'], s['hit'], s['low'], s['same'],
                      s['high'], s['w_cov'], s['win']))
    res = pd.DataFrame(lines, columns=['方法', '窗口覆盖', 'K命中', '低估',
                                       '命中', '高估', 'W谱覆盖', '平均窗宽'])
    res = res.sort_values('窗口覆盖', ascending=False)

    print('\n=== 无扩散 38 条：窗口覆盖率（±1 含跳过） ===')
    print(res.round(3).to_string(index=False))
    print('\n参考：PWL prescreen 现状 76.3%（同口径）')

    out_md = ROOT / 'reports' / 'drt_lambda_bench.md'
    out_csv = ROOT / 'reports' / 'drt_lambda_bench.csv'
    df.to_csv(out_csv, index=False, encoding='utf-8-sig')
    with open(out_md, 'w', encoding='utf-8') as fh:
        fh.write('# 高斯 DRT 的 λ 选择器标定（残差比 vs cv1se/GCV）\n\n')
        fh.write(f'- 用例：42 条合成谱（与 ls_bench 同批）；'
                 f'无扩散 38 条用于窗口覆盖统计\n')
        fh.write('- 窗口覆盖 = 真值 K ∈ [K_drt−1, K_drt+1]，含 '
                 'LARGE_K_MIN=4 跳过规则\n')
        fh.write(f'- 用时 {time.perf_counter()-t0:.0f}s；'
                 f'残差比网格 {GRID[0]:.0e}..{GRID[-1]:.0e} × 10^shift\n\n')
        fh.write(res.round(3).to_markdown(index=False))
        fh.write('\n\n参考：PWL prescreen 同口径 76.3%。\n')
    print(f'\n明细：{out_csv}\n报告：{out_md}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
