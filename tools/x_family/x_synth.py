# -*- coding: utf-8 -*-
"""X 族正演 / 合成谱参数恢复 / V-X 同观测竞争。

保存完整 all_starts_p 与 all_starts_cost；记录计划/实际/成功起点数与早停。
不重新运行 MoO3 真实谱；这里只用合成观测。
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(r'D:\bmdrt_fit')
sys.path.insert(0, str(ROOT / 'panel'))
sys.path.insert(0, str(ROOT))
import fit_engine as fe                    # noqa: E402
import x_family as xf                      # noqa: E402

OUT = ROOT / 'results' / 'x_family_validation'
OUT.mkdir(parents=True, exist_ok=True)
F = np.geomspace(0.1, 1e5, 61)
W = 2 * np.pi * F
N_STARTS = 8
SEED = 20261214


def true_params(md, K, diff, scenario='normal', tau_gap=0.8, rng=None):
    """按参数名造一组已知真值（不按位置猜）。"""
    d = {}
    tau1 = 0.05
    for nm in md['param_names']:
        if nm == 'Rs':
            d[nm] = 8.0
        elif nm.startswith('R') and nm[1:].isdigit():
            i = int(nm[1:])
            base = 10.0 / (1.0 + 0.35 * (i - 1))
            d[nm] = max(base, 0.02)
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            tau = tau1 * 10 ** (tau_gap * (i - 1))
            R = d.get(f'R{i}', 10.0)
            nn = d.get(f'n{i}', 0.8)
            d[nm] = tau ** nn / R
        elif nm.startswith('n') and nm[1:].isdigit():
            i = int(nm[1:])
            nn = 0.80 if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1))
            if scenario == 'boundary' and i == 1:
                nn = 0.305                     # 贴 n 下界
            d[nm] = nn
        elif nm == 'sigma1':
            d[nm] = 45.0 if scenario == 'overlap' else 20.0
        elif nm in ('Rws1', 'Rw1'):
            d[nm] = 5.0
        elif nm in ('taus1', 'taud1'):
            d[nm] = tau1 if scenario == 'overlap' else 0.1
    return np.array([d[nm] for nm in md['param_names']], float), d


def noisy(z, rng, level=0.01):
    e = (rng.normal(size=z.shape) + 1j * rng.normal(size=z.shape)) / math.sqrt(2)
    return z * (1.0 + level * e)


def noise_for(seed, z, level=0.01):
    """同一 seed 一定生成同一条噪声观测，供 V/X 同观测比较。"""
    return noisy(z, np.random.default_rng(seed), level)


def fit_stats(r, md, w, z):
    lo, hi = md['bounds'](w, z)
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    P = np.asarray(r.get('all_starts_p'), float) if r.get('all_starts_p') is not None else None
    C = np.asarray(r.get('all_starts_cost'), float) if r.get('all_starts_cost') is not None else None
    pn = list(md['param_names'])
    p = np.asarray(r['p'], float)
    span = np.maximum(hi - lo, 1e-30)
    frac = (p - lo) / span
    hits = [pn[i] for i, v in enumerate(frac) if v < 0.01 or v > 0.99]
    n_clusters, sizes = 0, []
    if P is not None and C is not None and len(P) >= 2:
        near = C <= float(np.min(C)) * (1.5 ** 2)
        Q = np.clip((P[near] - lo) / span, 0, 1)
        groups = []
        for row in Q:
            best, bd = None, np.inf
            for gi, g in enumerate(groups):
                dd = float(np.sqrt(np.mean((row - np.mean(g, axis=0)) ** 2)))
                if dd < bd:
                    best, bd = gi, dd
            if best is None or bd > 0.3:
                groups.append([row])
            else:
                groups[best].append(row)
        sizes = sorted((len(g) for g in groups), reverse=True)
        n_clusters = sum(1 for s in sizes if s >= 2)
    return dict(
        n_bound=len(hits), at_bound=hits,
        max_corr=float(r.get('max_corr')) if r.get('max_corr') is not None else None,
        cond_number=float(r.get('cond_number')) if r.get('cond_number') is not None else None,
        rel_se=r.get('rel_se') or {},
        n_clusters=n_clusters, cluster_sizes=sizes,
        n_starts_planned=int(r['opt'].get('n_starts_planned', N_STARTS)),
        n_starts_actual=int(r['opt'].get('n_starts', 0)),
        n_success=(len(P) if P is not None else 0),
        early_stop=(int(r['opt'].get('n_starts', 0)) < int(r['opt'].get('n_starts_planned', N_STARTS))),
        all_starts_p=([[round(float(v), 8) for v in row] for row in P] if P is not None else None),
        all_starts_cost=([round(float(v), 8) for v in C] if C is not None else None),
    )


def recovery(p_hat, p_true, md, w, z):
    lo, hi = md['bounds'](w, z)
    scale = np.maximum(np.abs(p_true), 0.05 * (np.asarray(hi) - np.asarray(lo)))
    return {nm: float(abs(h - t) / s)
            for nm, h, t, s in zip(md['param_names'], p_hat, p_true, scale)}


def main():
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    rows = []
    for topo in xf.TOPOLOGIES:
        for K in range(1, 5):
            for diff in xf.DIFFS:
                nm = xf.x_name(topo, K, diff)
                md = fe.MODELS[nm]
                for scenario, tag in (('normal', 'clean'), ('normal', 'noise1pct'),
                                      ('overlap', 'overlap'), ('boundary', 'boundary')):
                    gap = 0.35 if (scenario == 'overlap' and K > 1) else 0.8
                    p_true, _ = true_params(md, K, diff, scenario, tau_gap=gap)
                    zc = md['z'](W, p_true)
                    obs_seed = SEED + len(rows)
                    z = zc if tag == 'clean' else noise_for(obs_seed, zc, 0.01)
                    r = fe.fit_one(W, z, nm, n_starts=N_STARTS,
                                   seed=obs_seed, diag=True)
                    st = fit_stats(r, md, W, z)
                    _, rwp_w, _ = fe._resid_quality(r['zmodel'], z)
                    rec = recovery(np.asarray(r['p'], float), p_true, md, W, z)
                    rows.append(dict(
                        model=nm, topology=topo, K=K, diffusion=diff,
                        scenario=tag, obs_seed=obs_seed,
                        rwp_w=float(rwp_w), bic=float(r.get('bic')),
                        recovery_rel=rec,
                        median_recovery_rel=float(np.median(list(rec.values()))),
                        x_features=xf.x_feature_diag(nm, r['params'], W, md),
                        **{k: v for k, v in st.items()}))
                    print(f'[{len(rows)}/144] {nm} {tag} rwp={rwp_w:.4g} '
                          f'bound={st["n_bound"]} clusters={st["n_clusters"]} '
                          f't={time.time()-t0:.0f}s', flush=True)

    # V/X 同观测竞争：复用 clean/noise1pct 的合成谱，用相同起点数/seed 再跑对应 V
    comp = []
    for base in [r for r in rows if r['scenario'] in ('clean', 'noise1pct')]:
        nm = base['model']
        _, K, diff = nm.split('-')[1], int(nm.split('-')[2][1:]), nm.split('-')[-1]
        v_name = f'V-K{K}-ZARC-{diff}'
        if v_name not in fe.MODELS:
            continue
        md_x = fe.MODELS[nm]
        p_true, _ = true_params(md_x, K, diff, 'normal')
        zc = md_x['z'](W, p_true)
        # 与 X 那一行完全相同的观测：同 obs_seed 重放同一条噪声
        z = zc if base['scenario'] == 'clean' else noise_for(base['obs_seed'], zc, 0.01)
        rv = fe.fit_one(W, z, v_name, n_starts=N_STARTS,
                        seed=SEED + len(comp) + 5000, diag=True)
        _, vrwp, _ = fe._resid_quality(rv['zmodel'], z)
        stv = fit_stats(rv, fe.MODELS[v_name], W, z)
        comp.append(dict(
            x_model=nm, v_model=v_name, scenario=base['scenario'],
            x_rwp_w=base['rwp_w'], v_rwp_w=float(vrwp),
            x_bic=base['bic'], v_bic=float(rv.get('bic')),
            x_median_recovery=base['median_recovery_rel'],
            x_clusters=base['n_clusters'], v_clusters=stv['n_clusters'],
            x_bound=base['n_bound'], v_bound=stv['n_bound'],
            x_maxcorr=base['max_corr'], v_maxcorr=stv['max_corr'],
            x_all_starts_p=base['all_starts_p'], x_all_starts_cost=base['all_starts_cost'],
            v_all_starts_p=stv['all_starts_p'], v_all_starts_cost=stv['all_starts_cost'],
            note='同 K、同扩散类型、同起点预算；X 特殊弧与 V 弧的 τ 口径不同，不可当同一物理参数比较',
        ))
        print(f'[comp {len(comp)}/72] {nm} vs {v_name}', flush=True)

    meta = dict(seed=SEED, n_starts_planned=N_STARTS, freq=[float(F[0]), float(F[-1])],
                n_freq=len(F), generated='2026-12-14',
                note='X 族合成谱验证；all_starts_p/cost 完整保存，起点数/早停逐行记录')
    (OUT / 'x_synthetic_results.json').write_text(
        json.dumps(dict(meta=meta, rows=rows, competition=comp),
                   ensure_ascii=False, indent=1), encoding='utf-8')
    (OUT / 'x_synthetic_summary.json').write_text(
        json.dumps(dict(meta=meta,
                        n_rows=len(rows), n_comp=len(comp),
                        by_scenario={s: sum(1 for r in rows if r['scenario'] == s)
                                     for s in ('clean', 'noise1pct', 'overlap', 'boundary')},
                        x_wins=sum(1 for c in comp if c['x_rwp_w'] < c['v_rwp_w']),
                        x_bic_wins=sum(1 for c in comp if c['x_bic'] < c['v_bic']),
                        elapsed_sec=round(time.time() - t0, 1)),
                   ensure_ascii=False, indent=2), encoding='utf-8')
    print('done', len(rows), len(comp), time.time() - t0)


if __name__ == '__main__':
    main()
