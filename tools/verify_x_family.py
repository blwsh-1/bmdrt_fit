# -*- coding: utf-8 -*-
"""X 族轻量验证：36 个模型的解析阻抗一致性 + 干净合成谱参数恢复。

不跑 101/14 条全量，也不替代 `tools/x_family/x_synth.py` 的 144 场景报告；
这里只给 LS-EIS 便携版一个可重复、分钟级的自检。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _cand in (ROOT / 'panel', ROOT / 'app' / 'panel'):
    if (_cand / 'fit_engine.py').is_file():
        sys.path.insert(0, str(_cand))
        break
sys.path.insert(0, str(ROOT))

import fit_engine as fe  # noqa: E402
import x_family as xf  # noqa: E402

F = np.geomspace(0.1, 1e5, 41)
W = 2 * np.pi * F
N_STARTS = 2
SEED = 20261214
OUT = Path(__file__).resolve().parent / 'x_family_verify_results.json'


def z_diff(diff, w, p):
    if diff == 'W':
        return p['sigma1'] / np.sqrt(1j * w)
    if diff == 'Ws':
        s = np.sqrt(1j * w * p['taus1'])
        with np.errstate(over='ignore', invalid='ignore'):
            return p['Rws1'] * np.tanh(s) / s
    if diff == 'Wo':
        s = np.sqrt(1j * w * p['taud1'])
        with np.errstate(over='ignore', invalid='ignore'):
            return p['Rw1'] / np.tanh(s) / s
    raise ValueError(diff)


def z_analytic(topology, K, diff, w, p):
    """独立于电路解析器的三拓扑弧内扩散阻抗（用于逐项核对）。"""
    jw = 1j * w
    q1 = p['Q1'] * jw ** p['n1']
    zd = z_diff(diff, w, p)
    if topology == 'PALL':
        special = 1.0 / (1.0 / p['R1'] + q1 + 1.0 / zd)
    elif topology == 'QSER':
        zq = 1.0 / q1
        special = 1.0 / (1.0 / p['R1'] + 1.0 / (zq + zd))
    elif topology == 'RSER':
        special = 1.0 / (1.0 / (p['R1'] + zd) + q1)
    else:
        raise ValueError(topology)
    out = np.full_like(w, p['Rs'], dtype=complex) + special
    for i in range(2, int(K) + 1):
        out = out + 1.0 / (1.0 / p[f'R{i}'] + p[f'Q{i}'] * jw ** p[f'n{i}'])
    return out


def true_params(md, K, diff):
    p = {}
    for nm in md['param_names']:
        if nm == 'Rs':
            p[nm] = 8.0
        elif nm.startswith('R') and nm[1:].isdigit():
            i = int(nm[1:])
            p[nm] = 10.0 / (1.0 + 0.35 * (i - 1))
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            tau = 0.05 * 10 ** (0.8 * (i - 1))
            nn = 0.80 if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1))
            p[nm] = tau ** nn / max(p.get(f'R{i}', 10.0), 0.02)
        elif nm.startswith('n') and nm[1:].isdigit():
            i = int(nm[1:])
            p[nm] = 0.80 if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1))
        elif nm == 'sigma1':
            p[nm] = 20.0
        elif nm in ('Rws1', 'Rw1'):
            p[nm] = 5.0
        elif nm in ('taus1', 'taud1'):
            p[nm] = 0.1
    return np.array([p[nm] for nm in md['param_names']], float), p


def recovery(p_hat, p_true, md, w, z):
    lo, hi = md['bounds'](w, z)
    scale = np.maximum(np.abs(p_true), 0.05 * (np.asarray(hi) - np.asarray(lo)))
    err = np.abs(np.asarray(p_hat) - p_true) / scale
    return {nm: float(e) for nm, e in zip(md['param_names'], err)}


def main():
    rows = []
    n_formula_fail = n_fit_fail = 0
    for topo in xf.TOPOLOGIES:
        for K in range(1, 5):
            for diff in xf.DIFFS:
                nm = xf.x_name(topo, K, diff)
                md = fe.MODELS[nm]
                p_true, pmap = true_params(md, K, diff)
                z_ref = z_analytic(topo, K, diff, W, pmap)
                z_lib = np.asarray(md['z'](W, p_true), complex)
                rel = float(np.max(np.abs(z_lib - z_ref) /
                                   np.maximum(np.abs(z_ref), 1e-12)))
                formula_ok = rel < 1e-9
                n_formula_fail += (not formula_ok)

                r = fe.fit_one(W, z_lib, nm, n_starts=N_STARTS,
                               seed=SEED + len(rows), diag=True)
                p_hat = np.asarray(r['p'], float)
                rec = recovery(p_hat, p_true, md, W, z_lib)
                rwp = float(fe._resid_quality(r['zmodel'], z_lib)[1])
                med = float(np.median(list(rec.values())))
                fit_ok = bool(np.isfinite(p_hat).all() and np.isfinite(rwp)
                              and rwp < 5.0 and med < 0.35)
                n_fit_fail += (not fit_ok)
                rows.append(dict(model=nm, topology=topo, K=K, diffusion=diff,
                                 formula_rel=rel, formula_ok=formula_ok,
                                 rwp_w=rwp, median_recovery=med,
                                 max_recovery=max(rec.values()),
                                 recovery=rec, fit_ok=fit_ok,
                                 n_starts_actual=int(r['opt'].get('n_starts', 0))))
                print(f'[{len(rows)}/36] {nm} formula={rel:.2e} '
                      f'rwp={rwp:.3g} med_rec={med:.3g} fit_ok={fit_ok}', flush=True)

    # K=2 的 9 组 VX 同观测对照：同 K、同扩散、同起点预算、同 seed。
    comp = []
    for row in [r for r in rows if r['K'] == 2]:
        nm_x = row['model']
        diff = row['diffusion']
        nm_v = f'V-K2-ZARC-{diff}'
        if nm_v not in fe.MODELS:
            continue
        md_x = fe.MODELS[nm_x]
        p_true, _ = true_params(md_x, 2, diff)
        zx = np.asarray(md_x['z'](W, p_true), complex)
        seed = SEED + 5000 + len(comp)
        rx = fe.fit_one(W, zx, nm_x, n_starts=N_STARTS, seed=seed, diag=True)
        rv = fe.fit_one(W, zx, nm_v, n_starts=N_STARTS, seed=seed, diag=True)
        comp.append(dict(x_model=nm_x, v_model=nm_v, seed=seed,
                         x_rwp_w=float(fe._resid_quality(rx['zmodel'], zx)[1]),
                         v_rwp_w=float(fe._resid_quality(rv['zmodel'], zx)[1]),
                         x_n_starts=int(rx['opt'].get('n_starts', 0)),
                         v_n_starts=int(rv['opt'].get('n_starts', 0)),
                         note='同一观测 / 同起点预算 / 同 seed；仅公平性自检，不作机理结论'))

    report = dict(meta=dict(seed=SEED, n_freq=len(F), f_range=[float(F[0]), float(F[-1])],
                            n_starts=N_STARTS,
                            note='36 模型解析公式一致性 + 干净合成谱恢复；K=2 做 VX 同观测对照'),
                  n_formula_fail=n_formula_fail, n_fit_fail=n_fit_fail,
                  rows=rows, competition=comp)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    print('formula_fail', n_formula_fail, 'fit_fail', n_fit_fail,
          'competition', len(comp), 'out', OUT)
    if n_formula_fail or n_fit_fail:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
