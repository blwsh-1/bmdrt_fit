# -*- coding: utf-8 -*-
"""LS 重评分实验：合成谱上换选模判据，能不能救 K 命中率。

思路
----
ls_bench 已量出现行口径（BIC 近优集合 ΔBIC<6 内简约优先）K 选对率 54.8%，
失败全是"低估一档 + 假扩散顶替"。本脚本把每条谱**全部候选**的指标
（BIC/AICc/PRESS/acf/硬门）落成一张长表，离线对比多种判据：

    R0 现行        BIC + ΔBIC<6 简约优先（应复现 ls_bench）
    R1 bic_min     过门池内 BIC 最小（去掉简约优先）
    R2 aicc_min    AICc 最小（弱惩罚对照）
    R3 press_min   线性化留一预测误差最小
    R4 press1se    PRESS ≤ min×1.05 内取最简（K→扩散→BIC）
    R5 acf+press   残差白噪声门(acf≤0.4) 内 PRESS 最小
    ORACLE         真 (K,档) 候选过门的比例 —— 判据救不回来的天花板

同一批拟合、同一个硬门池，只换最后一步"从池里挑谁"，公平对比。
C4 剪枝全程关闭（PRUNE_CORR=1.01），否则高 K 候选连分都没有。

用法
----
    python tools/ls_rescore.py --smoke
    python tools/ls_rescore.py            # 42 条全矩阵
输出：reports/ls_rescore_rows.csv（长表）+ reports/ls_rescore.md（判据对比）。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                        # noqa: E402
from ls_bench import F, make_spectrum, build_cases, parse_chosen, recover  # noqa: E402


def candidate_metrics(FE, m, fit, w, z):
    """单候选的判据指标。bic 已含惩罚，反推 n·log(sse/n) 公共项。"""
    out = dict(model=m)
    if fit.get('skipped') or fit.get('p') is None or not np.isfinite(fit['bic']):
        out.update(eligible=False, hard=fit.get('skip_reason', '拟合失败')[:60])
        return out
    md = FE.MODELS[m]
    n = 2 * len(z)
    k = int(md['nparam'])
    logsse = fit['bic'] - k * np.log(n)          # = n·log(sse/n)
    out['kpar'] = k
    out['aicc'] = logsse + 2 * k + (2 * k * (k + 1) / max(n - k - 1, 1))
    # PRESS：数值 Jacobian → 杠杆值 → 标准化留一残差
    p = np.asarray(fit['p'], float)
    wt = 1.0 / np.maximum(np.abs(z), 1e-3)
    b = md['bounds'](w, z) if callable(md['bounds']) else md['bounds']
    lo = np.asarray(b[0], float)

    def rvec(q):
        rr = (md['z'](w, q) - z) * wt
        return np.concatenate([rr.real, rr.imag])

    J = np.empty((len(rvec(p)), len(p)))
    for i in range(len(p)):
        h = max(abs(p[i]) * 1e-5, 1e-12)
        if p[i] - h < lo[i]:
            d = (rvec(np.r_[p[:i], p[i] + h, p[i + 1:]]) - rvec(p)) / h
        else:
            d = (rvec(np.r_[p[:i], p[i] + h, p[i + 1:]])
                 - rvec(np.r_[p[:i], p[i] - h, p[i + 1:]])) / (2 * h)
        J[:, i] = d
    try:
        JtJ_inv = np.linalg.pinv(J.T @ J)
        hdiag = np.einsum('ij,jk,ik->i', J, JtJ_inv, J)
        r = rvec(p)
        q = np.clip(hdiag, 0.0, 0.98)
        out['press'] = float(np.mean((r / (1 - q)) ** 2))
    except Exception:
        out['press'] = np.nan
    out['acf'] = float(fit.get('acf', np.nan))
    out['rwp_w'] = float(fit.get('rwp_w', np.nan))
    return out


def simplicity_key(m, md, metrics_row):
    """现行 _simp 的排序键：K → 有无扩散 → 有无 L → BIC。"""
    k = FE._k_of(m)
    return (k if k is not None else 99,
            0 if not md.get('diffusion') else 1,
            1 if md.get('with_L') else 0,
            metrics_row['bic'])


def main():
    global FE
    ap = argparse.ArgumentParser()
    ap.add_argument('--smoke', action='store_true')
    ap.add_argument('--out', default=str(ROOT / 'reports' / 'ls_rescore.md'))
    args = ap.parse_args()

    import fit_engine as FE_mod
    FE = FE_mod
    FE.PRUNE_CORR = 1.01            # 关剪枝：让全部 K 都有分

    cases = build_cases(quick=args.smoke)
    rows, per_case = [], []
    for ci, (layout, K, diff, noise, seed) in enumerate(cases, 1):
        f, Z, truth = make_spectrum(K, layout, seed, diff=diff, noise=noise)
        w = 2 * np.pi * np.sort(f)
        t0 = time.perf_counter()
        out = FE.fit_spectrum(f, Z.real, Z.imag, models=['V'], auto=True,
                              auto_L=False)
        dt = time.perf_counter() - t0
        fits, gates = out['fits'], out['dec']['gates']
        pool = {}
        for m, fit in fits.items():
            row = candidate_metrics(FE, m, fit, w, np.asarray(out['z'], complex))
            row.update(bic=float(fit.get('bic', np.inf)) if not fit.get('skipped')
                       else np.inf, case=ci)
            hard = (gates.get(m) or {}).get('hard') or []
            row['eligible'] = bool(row.get('eligible', True)) and not hard \
                and not fit.get('skipped')
            if hard and 'hard' not in row:
                row['hard'] = '；'.join(hard)[:80]
            pool[m] = row
            rows.append(dict(K_true=K, diff_true=diff or 'none', **row))
        elig = {m: r for m, r in pool.items() if r['eligible']}
        per_case.append((truth, pool, elig, dt))
        print(f'  [{ci:2d}/{len(cases)}] 真值K={K}{"" if diff is None else "+"+diff} '
              f'{layout} → 候选 {len(elig)}/{len(pool)} 过门, {dt:.1f}s')

    import pandas as pd
    df = pd.DataFrame(rows)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(Path(args.out).with_name('ls_rescore_rows.csv'),
              index=False, encoding='utf-8-sig')

    # ---- 判据 ----
    def pick_bic_simp(elig):                       # R0 现行
        if not elig:
            return None
        bic_w = min(r['bic'] for r in elig.values())
        close = [m for m, r in elig.items() if r['bic'] - bic_w < 6]
        return min(close, key=lambda m: simplicity_key(m, FE.MODELS[m], elig[m]))

    def pick_argmin(elig, key):                    # R1/R2/R3
        cands = [(m, r.get(key, np.inf)) for m, r in elig.items()
                 if np.isfinite(r.get(key, np.inf))]
        return min(cands, key=lambda t: t[1])[0] if cands else None

    def pick_press_simp(elig):                     # R4
        pm = pick_argmin(elig, 'press')
        if pm is None:
            return None
        base = elig[pm]['press']
        close = [m for m, r in elig.items()
                 if np.isfinite(r.get('press', np.nan)) and r['press'] <= base * 1.05]
        return min(close, key=lambda m: simplicity_key(m, FE.MODELS[m], elig[m]))

    def pick_acf_press(elig):                      # R5
        white = {m: r for m, r in elig.items()
                 if np.isfinite(r.get('acf', np.nan)) and r['acf'] <= 0.4}
        return pick_argmin(white or elig, 'press')

    RULES = dict(R0_current=pick_bic_simp, R1_bic_min=lambda e: pick_argmin(e, 'bic'),
                 R2_aicc_min=lambda e: pick_argmin(e, 'aicc'),
                 R3_press_min=lambda e: pick_argmin(e, 'press'),
                 R4_press_1se=pick_press_simp, R5_acf_press=pick_acf_press)

    res = {rn: dict(K_ok=0, diff_ok=0, bias=[], oracle_hit=None) for rn in RULES}
    oracle = 0
    for truth, pool, elig, _dt in per_case:
        want = f'V-K{truth["K"]}-ZARC' + (f'-{truth["diff"]}' if truth['diff'] else '')
        if want in elig:
            oracle += 1
        for rn, fn in RULES.items():
            ch = fn(elig) or ''
            kg, dg = parse_chosen(ch)
            res[rn]['K_ok'] += int(kg == truth['K'])
            res[rn]['diff_ok'] += int((dg or 'none') == (truth['diff'] or 'none'))
            res[rn]['bias'].append((kg or 0) - truth['K'])
    ncase = len(per_case)
    lines = []
    for rn in RULES:
        r = res[rn]
        bias = float(np.median(r['bias'])) if r['bias'] else np.nan
        lines.append((rn, r['K_ok'] / ncase, r['diff_ok'] / ncase, bias))
    tab = pd.DataFrame(lines, columns=['rule', 'K_hit', 'diff_hit', 'K_bias(med)'])
    tab['K_oracle'] = oracle / ncase
    print('\n=== 判据对比（N=%d 条）===' % ncase)
    print(tab.round(3).to_string(index=False))
    print(f'\nORACLE（真(K,档)候选过门率）= {oracle}/{ncase} = {oracle/ncase:.1%}'
          ' —— 这是任何判据的命中率天花板')
    with open(args.out, 'w', encoding='utf-8') as fh:
        fh.write('# LS 重评分实验：判据对比\n\n')
        fh.write(f'- N={ncase} 条合成谱（同 ls_bench 矩阵），C4 剪枝关闭，'
                 '同一硬门池内只换最终选模规则\n')
        fh.write(f'- ORACLE（真候选过门率，命中率天花板）：{oracle}/{ncase}'
                 f' = {oracle/ncase:.1%}\n\n')
        fh.write(tab.round(3).to_markdown(index=False))
        fh.write('\n\n判据定义：R0 现行(BIC+ΔBIC<6简约优先) | R1 BIC最小 | '
                 'R2 AICc最小 | R3 PRESS最小 | R4 PRESS×1.05内简约优先 | '
                 'R5 acf≤0.4 白噪声门内 PRESS 最小\n')
        fh.write('\n候选长表：ls_rescore_rows.csv\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
