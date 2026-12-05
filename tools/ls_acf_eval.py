# -*- coding: utf-8 -*-
"""acf 选模规则离线评测：直接吃 ls_rescore_rows.csv，不再拟合。

测三类：
  A. acf 白噪声门前置过滤 → 池内跑现行 R0（BIC+ΔBIC<6 简约优先），多档阈值
  B. acf 缺项探针正向用：过门候选里取"满足 acf≤thr 的最小 K"
  C. 诊断：失败案例里 真值候选 vs 被选候选 的 acf 是否分得开
"""
from __future__ import annotations
import re
import sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
df = pd.read_csv(ROOT / 'reports' / 'ls_rescore_rows.csv')
NAME = re.compile(r'^V-K(\d)-ZARC(?:-(W|Ws|Wo))?(?:-L)?$')


def parse(m):
    g = NAME.match(str(m))
    if not g:
        return None, None, False
    return int(g.group(1)), g.group(2) or 'none', '-L' in str(m)


df[['Kp', 'dp', 'Lp']] = df['model'].apply(lambda s: pd.Series(parse(s)))
cases = []
for ci, sub in df.groupby('case'):
    elig = sub[sub['eligible'].astype(bool) & sub['Kp'].notna()].copy()
    t = sub.iloc[0]
    cases.append(dict(case=int(ci), Kt=int(t.K_true), dt=str(t.diff_true),
                      elig=elig))


def R0(elig):
    """现行：BIC 最小 + ΔBIC<6 简约优先（K→无扩散→无L→BIC）。"""
    if elig.empty:
        return None
    bw = elig['bic'].min()
    close = elig[elig['bic'] - bw < 6]
    close = close.assign(key=list(zip(close.Kp.astype(int),
                                      (close.dp != 'none').astype(int),
                                      close.Lp.astype(int), close['bic'])))
    return close.sort_values('key').iloc[0]


def score(pick_fn, label):
    k_ok = d_ok = 0
    for c in cases:
        r = pick_fn(c['elig'])
        if r is None:
            continue
        k_ok += int(int(r.Kp) == c['Kt'])
        d_ok += int(r.dp == c['dt'])
    n = len(cases)
    print(f'{label:28s} K_hit={k_ok/n:.1%}  diff_hit={d_ok/n:.1%}')
    return k_ok / n


print(f'用例 {len(cases)} 条；基线可对照：R0=54.8%/71.4%，'
      'R5(acf≤0.4+PRESS)=64.3%/57.1%\n')

for thr in (0.85, 0.5, 0.3, 0.2):
    def pick(e, _t=thr):
        w = e[e['acf'] <= _t]
        return R0(w if not w.empty else e)
    score(pick, f'A acf≤{thr} 门前置+R0')

print()
for thr in (0.85, 0.5, 0.3, 0.2):
    def pick(e, _t=thr):
        w = e[e['acf'] <= _t]
        if w.empty:
            return R0(e)
        kmin = w['Kp'].min()
        return R0(w[w['Kp'] == kmin])
    score(pick, f'B 满足acf≤{thr}的最小K')

# ---- C. 失败案例诊断：acf 能否区分"被选的错候选"与"真值候选" ----
print('\n失败案例 acf 对比（现行 R0 选错的 19 条里，真值候选过门的）：')
print(f'{"case":>4s} {"真值":>6s} {"选中":>14s} {"acf选中":>8s} '
      f'{"acf真值":>8s} {"acf(真K对档)":>10s}')
n_sep = 0
for c in cases:
    r = R0(c['elig'])
    if r is None or int(r.Kp) == c['Kt'] and r.dp == c['dt']:
        continue
    a_sel = float(r['acf'])
    want = c['elig'][(c['elig'].Kp == c['Kt']) & (c['elig'].dp == c['dt'])]
    if want.empty:
        want_k = c['elig'][c['elig'].Kp == c['Kt']]
        tag = '真档未过门'
        a_true = np.nan
        a_any = (float(want_k['acf'].min()) if not want_k.empty else np.nan)
    else:
        tag = ''
        a_true = float(want.iloc[0]['acf'])
        a_any = a_true
    sep = (np.isfinite(a_true) and a_sel - a_true > 0.1) or \
          (not np.isfinite(a_true) and np.isfinite(a_any) and a_sel - a_any > 0.1)
    n_sep += int(sep)
    print(f'{c["case"]:>4d} {("K%d-%s" % (c["Kt"], c["dt"])):>6s} '
          f'{r["model"]:>14s} {a_sel:>8.3f} {a_true:>8.3f} '
          f'{a_any:>10.3f} {tag}')
print(f'\n其中真值(K,档)过门的案例里，acf 错−对 差>0.1（acf 单独就能报警）：'
      f'{n_sep} 条')

# ---- 天花板复核：acf 门会不会把真值候选也滤掉 ----
for thr in (0.85, 0.5, 0.3, 0.2):
    hit = 0
    tot = 0
    for c in cases:
        want = c['elig'][(c['elig'].Kp == c['Kt']) & (c['elig'].dp == c['dt'])]
        if want.empty:
            continue
        tot += 1
        hit += int(float(want.iloc[0]['acf']) <= thr)
    print(f'acf≤{thr}: 真值过门候选同时满足白噪声的 {hit}/{tot}'
          f'（K-only 天花板不变则应≈61.9%×此比例）')
