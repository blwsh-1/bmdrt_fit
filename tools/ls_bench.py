# -*- coding: utf-8 -*-
"""LS 合成谱基准：面板最小二乘（fit_spectrum engine='ls'）选 K/档的正确率。

为什么做
--------
fit_engine 的 LS 是贝叶斯链路的初值层 + fast_k 预判层（fit_engine.py:2057），
但两条用途**都没在合成谱上标定过**：
  · fast_k 默认关闭，注释原话"需在目标数据上确认一致率后再开"；
  · 单独 LS 引擎值不值得作为面板常驻选项，取决于它选对结构的概率。
本脚本造"真值已知"的合成谱跑完整 LS 流程，直接量出：
  1) K 正确率（dec.chosen 的 K vs 真值 K）
  2) 扩散档正确率（none/W vs 真值）
  3) 参数回收（Rs / 各弧 R / log10τ 的相对误差）
  4) 耗时与未收敛条目

合成口径与拟合口径严格同式（面板 ARC = R/(1+(jωRQ)^n)，τ=(RQ)^(1/n)；
W = σ/√(jω)），所以"选错"只可能是判据/初值/优化器的问题，不会混入模型差异。

用法
----
    python tools/ls_bench.py --smoke        # 4 条冒烟 + 单条计时
    python tools/ls_bench.py                # 全矩阵 ~46 条
    python tools/ls_bench.py --out reports/ls_bench.md

退出码 0；结果表 reports/ls_bench_rows.csv，摘要表打印到 stdout。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel')]

import numpy as np                        # noqa: E402

F = np.logspace(-2, 5, 61)               # 面板惯例频窗，61 点


# ---------------------------------------------------------------------------
# 合成谱
# ---------------------------------------------------------------------------
def make_spectrum(K, layout, seed, diff=None, noise=3e-3):
    """返回 (f, Z, truth)。layout: 'sep' 相邻 τ 间隔 ≈2.2 dec / 'close' ≈0.9 dec。"""
    rng = np.random.default_rng(seed)
    w = 2 * np.pi * F
    step = 2.2 if layout == 'sep' else 0.9
    # K 条弧铺满窗口中部：中心 -0.5+ (K-1)*step/2
    lo = -0.5 - (K - 1) * step / 2
    taus = np.array([10 ** (lo + i * step + rng.uniform(-0.15, 0.15))
                     for i in range(K)])
    Rs = float(rng.uniform(5.0, 15.0))
    Rs_ = np.linspace(rng.uniform(30.0, 45.0), rng.uniform(5.0, 9.0), K)
    ns = rng.uniform(0.72, 0.95, K)
    Z = np.full(len(F), Rs, complex)
    for R, tau, n in zip(Rs_, taus, ns):
        Q = tau ** n / R
        Z = Z + R / (1 + (1j * w * R * Q) ** n)
    sigma = None
    if diff == 'W':
        sigma = float(rng.uniform(3.0, 8.0))
        Z = Z + sigma / np.sqrt(1j * w)
    Z = Z * (1 + noise * rng.standard_normal(len(F))) \
        + 1j * noise * np.abs(Z) * rng.standard_normal(len(F))
    truth = dict(K=int(K), layout=layout, seed=int(seed), diff=diff,
                 noise=noise, Rs=Rs, arcs=[(float(R), float(t)) for R, t in
                                           zip(Rs_, taus)],
                 ns=[float(x) for x in ns], sigma=sigma)
    return F.copy(), Z, truth


# ---------------------------------------------------------------------------
# 结果解析
# ---------------------------------------------------------------------------
def parse_chosen(name):
    """'V-K2-ZARC-W' → (2, 'W')；解析失败 → (None, None)。"""
    import fit_engine as FE
    k = FE._k_of(name)
    d = FE.MODELS.get(name, {}).get('diffusion')
    return k, d


def recover(fit_params):
    """从 LS params 拿 Rs、各弧 (R, τ)。ARC 参数名：R1..RK / Q1..QK / n1..nK。"""
    Rs = None
    for key in ('Rs', 'R1', 'R0'):
        if key in fit_params:
            Rs = float(fit_params[key])
            break
    arcs = []
    i = 1
    while f'R{i}' in fit_params:
        R = float(fit_params[f'R{i}'])
        Q = float(fit_params[f'Q{i}'])
        n = float(fit_params[f'n{i}'])
        arcs.append((R, (R * Q) ** (1.0 / n)))
        i += 1
    return Rs, arcs


def row_metrics(truth, out):
    """单条谱的评价行：K/档是否选对 + 按 τ 最近邻匹配后的参数误差。"""
    dec = out['dec']
    chosen = dec.get('chosen') or ''
    k_got, d_got = parse_chosen(chosen)
    fits = out['fits']
    r = fits.get(chosen) or {}
    row = dict(K_true=truth['K'], K_got=k_got, K_ok=(k_got == truth['K']),
               diff_true=truth['diff'] or 'none', diff_got=d_got or 'none',
               chosen=chosen, layout=truth['layout'], seed=truth['seed'],
               noise=truth['noise'],
               rwp=float(r.get('rwp', np.nan)),
               n_unconv=sum(1 for v in fits.values()
                            if v.get('opt', {}).get('converged') is False))
    p = r.get('params') or {}
    Rs_fit, arcs_fit = recover(p)
    row['dRs'] = (abs(Rs_fit / truth['Rs'] - 1.0)
                  if Rs_fit is not None and truth['Rs'] > 0 else np.nan)
    # 真值弧按 R 降序去拟合弧里贪心最近 τ 的匹配
    dR, dtau = [], []
    used = set()
    for R_t, tau_t in sorted(truth['arcs'], key=lambda a: -a[0]):
        best, bj = np.inf, None
        for j, (R_f, tau_f) in enumerate(arcs_fit):
            if j in used:
                continue
            d = abs(np.log10(tau_f / tau_t))
            if d < best:
                best, bj = d, j
        if bj is not None:
            used.add(bj)
            dR.append(abs(arcs_fit[bj][0] / R_t - 1.0))
            dtau.append(best)
    row['dR_med'] = float(np.median(dR)) if dR else np.nan
    row['dlogtau_med'] = float(np.median(dtau)) if dtau else np.nan
    if truth['diff'] == 'W':
        row['dsigma'] = (abs(float(p.get('sigma1', np.nan)) / truth['sigma'] - 1)
                         if 'sigma1' in p else np.nan)
    return row


# ---------------------------------------------------------------------------
# 用例矩阵
# ---------------------------------------------------------------------------
def build_cases(quick=False):
    if quick:
        return ([('sep', 1, None, 3e-3, 101), ('sep', 2, None, 3e-3, 102),
                 ('close', 2, None, 1e-2, 103), ('sep', 2, 'W', 3e-3, 104)]
                + [('sep', 3, None, 3e-3, 105)])
    cases = []
    s = 200
    for K in (1, 2, 3):
        for layout in ('sep', 'close'):
            for noise in (3e-3, 1e-2):
                for rep in range(3):
                    cases.append((layout, K, None, noise, s + rep))
                s += 10
    for K in (1, 2):
        for layout in ('sep', 'close'):
            cases.append((layout, K, 'W', 3e-3, s))
            s += 1
    for rep in range(2):                    # K=4 探界
        cases.append(('sep', 4, None, 3e-3, s + rep))
    return cases


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def summarize(rows):
    import pandas as pd
    df = pd.DataFrame(rows)
    df['cfg'] = ('K' + df.K_true.astype(int).astype(str) + df.layout
                 + np.where(df.diff_true == 'W', '+W', '')
                 + ' n=' + (df.noise * 100).round(1).astype(str) + '%')
    g = df.groupby('cfg').agg(
        n=('K_ok', 'size'),
        K_ok=('K_ok', 'mean'),
        diff_ok=('diff_true', lambda s: np.nan),
        dR=('dR_med', 'median'),
        dtau=('dlogtau_med', 'median'),
        rwp=('rwp', 'median'))
    diff_ok = df.groupby('cfg').apply(
        lambda x: (x.diff_got == x.diff_true).mean(), include_groups=False)
    g['diff_ok'] = diff_ok
    return df, g


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--smoke', action='store_true')
    ap.add_argument('--out', default=str(ROOT / 'reports' / 'ls_bench.md'))
    args = ap.parse_args()

    import fit_engine as FE
    cases = build_cases(quick=args.smoke)
    print(f'LS 合成谱基准：{len(cases)} 条。引擎=fit_spectrum(engine=ls, '
          f'auto_L=False, DRT 初值默认路径)')
    rows = []
    for i, (layout, K, diff, noise, seed) in enumerate(cases, 1):
        f, Z, truth = make_spectrum(K, layout, seed, diff=diff, noise=noise)
        t0 = time.perf_counter()
        out = FE.fit_spectrum(f, Z.real, Z.imag, models=['V'], auto=True,
                              auto_L=False)
        dt = time.perf_counter() - t0
        r = row_metrics(truth, out)
        r['secs'] = round(dt, 1)
        rows.append(r)
        flag = '✓' if r['K_ok'] and r['diff_got'] == r['diff_true'] else '✗'
        print(f'  [{i:2d}/{len(cases)}] {flag} 真值K={K}{"" if diff is None else "+"+diff} '
              f'{layout} n={noise*100:.1f}% → chosen={r["chosen"] or "—"} '
              f'rwp={r["rwp"]:.2f}% τ误差={r["dlogtau_med"]:.2f}dec {dt:.1f}s')

    df, g = summarize(rows)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    csv = str(Path(args.out).with_name('ls_bench_rows.csv'))
    df.to_csv(csv, index=False, encoding='utf-8-sig')
    with open(args.out, 'w', encoding='utf-8') as fh:
        fh.write('# LS 合成谱基准（fit_spectrum engine=ls）\n\n')
        fh.write(f'- 用例：{len(rows)} 条合成谱，频窗 1e-2..1e5 Hz ×61 点，'
                 f'真值口径与面板 ARC/W 同式\n')
        fh.write(f'- K 选对率：{(df.K_ok).mean():.1%}；'
                 f'扩散档选对率：{(df.diff_got == df.diff_true).mean():.1%}；'
                 f'单条中位耗时：{df.secs.median():.1f}s\n')
        fh.write('\n## 分配置汇总\n\n')
        fh.write(g.round(3).to_markdown())
        fh.write('\n\n## 明细\n\n')
        fh.write(df.round(4).to_markdown(index=False))
    print('\n=== 汇总 ===')
    print(g.round(3).to_string())
    print(f'\n总体：K 选对率 {(df.K_ok).mean():.1%}，'
          f'扩散档选对率 {(df.diff_got == df.diff_true).mean():.1%}，'
          f'未收敛条目 {int((df.n_unconv > 0).sum())} 条')
    print(f'明细 CSV：{csv}\n报告：{args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
