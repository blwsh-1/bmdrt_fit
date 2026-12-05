# -*- coding: utf-8 -*-
"""DRT 判 K 基准：同一批合成谱（ls_bench 同款），纯 DRT 峰数 vs 真值 K。

三种口径：
  G-cv1se  —— 面板默认 λ（select_lambda_cv1se），analyze_peaks 全峰数
  G-manual —— λ=1e-3 固定（fit_engine._drt_peaks 给 LS 初值的同款），全峰数
  P-PWL    —— drt.py prescreen（三角帽基 + 峰过滤：带内 + 面积≥2%）

真值 Warburg 谱的尾巴可能被数成峰，分组时单列。
用法：python tools/drt_kbench.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                       # noqa: E402
from ls_bench import build_cases, make_spectrum   # noqa: E402
from drt_gaussian import analyze_peaks   # noqa: E402
import drt                               # noqa: E402


def main():
    cases = build_cases(quick=False)
    rows = []
    t0 = time.perf_counter()
    for i, (layout, K, diff, noise, seed) in enumerate(cases, 1):
        f, Z, truth = make_spectrum(K, layout, seed, diff=diff, noise=noise)
        try:
            rg = analyze_peaks(f, Z, lambda_method='cv1se')
            n_g = len(rg['peaks'])
            n_gs = int(rg['n_supported'])
            lam3 = rg['lambda_']
        except Exception as e:            # noqa: BLE001
            n_g = n_gs = -1
            lam3 = np.nan
            print(f'  cv1se 失败 case{i}: {e}')
        try:
            r5 = analyze_peaks(f, Z, lambda_method='cv1se', cv_k=5)
            n_5 = len(r5['peaks'])
            n_5s = int(r5['n_supported'])
            lam5 = r5['lambda_']
        except Exception as e:            # noqa: BLE001
            n_5 = n_5s = -1
            lam5 = np.nan
            print(f'  cv5 失败 case{i}: {e}')
        try:
            rm = analyze_peaks(f, Z, lambda_method='manual', lam=1e-3)
            n_m = len(rm['peaks'])
        except Exception:                 # noqa: BLE001
            n_m = -1
        try:
            _res, pk, _all = drt.prescreen(f, Z)
            n_p = len(pk)
        except Exception:                 # noqa: BLE001
            n_p = -1
        rows.append(dict(case=i, K_true=K, diff_true=diff or 'none',
                         layout=layout, noise=noise,
                         G_cv1se=n_g, G_supported=n_gs, G_manual=n_m,
                         P_pwl=n_p, G5_cv1se=n_5, G5_supported=n_5s,
                         lam_k3=lam3, lam_k5=lam5))
        if i % 8 == 0:
            print(f'  {i}/{len(cases)} ({time.perf_counter()-t0:.0f}s)', flush=True)

    import pandas as pd
    df = pd.DataFrame(rows)
    out = ROOT / 'reports' / 'drt_kbench.csv'
    df.to_csv(out, index=False, encoding='utf-8-sig')
    plain = df[df.diff_true == 'none']
    print(f'\n=== DRT 判 K 命中（N={len(df)}，全部；'
          f'其中无扩散 {len(plain)} 条）===  用时 {time.perf_counter()-t0:.0f}s\n')
    for col, label in [('G_cv1se', '高斯 cv1se-3折 全峰'),
                       ('G5_cv1se', '高斯 cv1se-5折 全峰'),
                       ('G_supported', '高斯 cv1se-3折 supported'),
                       ('G5_supported', '高斯 cv1se-5折 supported'),
                       ('G_manual', '高斯 manual 1e-3'),
                       ('P_pwl', 'PWL prescreen')]:
        hit_all = (df[col] == df.K_true).mean()
        hit_plain = (plain[col] == plain.K_true).mean()
        print(f'{label:26s} 全量 {hit_all:6.1%} | 无扩散 {hit_plain:6.1%}')
    both = df[df.lam_k3.notna() & df.lam_k5.notna()]
    ratio = both.lam_k5 / both.lam_k3
    print(f'\nλ(5折)/λ(3折)：中位 {ratio.median():.2f}；λ_5<λ_3（5折更敢用弱正则）'
          f'：{int((ratio < 0.8).sum())}/{len(both)} 条；'
          f'λ_5>λ_3：{int((ratio > 1.25).sum())}/{len(both)} 条')
    dd = df.G5_cv1se - df.G_cv1se
    print(f'峰数变化（5折−3折）：更少 {int((dd < 0).sum())} / 相同 '
          f'{int((dd == 0).sum())} / 更多 {int((dd > 0).sum())}')
    print('\n按真值 K 分组（无扩散谱）：')
    lines = []
    for kt in sorted(plain.K_true.unique()):
        x = plain[plain.K_true == kt]
        lines.append((kt, len(x),
                      (x.G_cv1se == kt).mean(), (x.G5_cv1se == kt).mean(),
                      (x.G_supported == kt).mean(), (x.G5_supported == kt).mean(),
                      (x.G_manual == kt).mean(), (x.P_pwl == kt).mean()))
    gk = pd.DataFrame(lines, columns=['K', 'n', 'cv3峰', 'cv5峰', 'cv3sup',
                                      'cv5sup', 'G_manual', 'P_pwl'])
    print(gk.round(2).to_string(index=False))
    print('\n按布局分组（无扩散谱，K≥2）：')
    pl = plain[plain.K_true >= 2]
    lines = []
    for lay in sorted(pl.layout.unique()):
        x = pl[pl.layout == lay]
        lines.append((lay, len(x), (x.G_cv1se == x.K_true).mean(),
                      (x.G_manual == x.K_true).mean(),
                      (x.P_pwl == x.K_true).mean()))
    g2 = pd.DataFrame(lines, columns=['layout', 'n', 'G_cv1se', 'G_manual',
                                      'P_pwl'])
    print(g2.round(2).to_string())
    print(f'\n明细：{out}')
    # 偏差方向
    for col in ('G_cv1se', 'G5_cv1se', 'G_manual', 'P_pwl'):
        d = plain[col] - plain.K_true
        print(f'{col:9s} 偏差：低估 {int((d < 0).sum())} / 命中 '
              f'{int((d == 0).sum())} / 高估 {int((d > 0).sum())}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
