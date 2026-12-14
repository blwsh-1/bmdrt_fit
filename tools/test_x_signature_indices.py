# -*- coding: utf-8 -*-
"""X 多起点规范化索引回归：特殊弧编号与扩散编号必须分离。

只做索引/向量级断言，不跑拟合、不跑 101/14 条基准。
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

OUT = Path(__file__).resolve().parent / 'x_signature_test_results.json'


def make_p(md):
    pn = list(md['param_names'])
    sp = int(md['special_arc'])
    ds = xf.diffusion_param_suffix(pn)
    vals = {}
    for nm in pn:
        if nm == 'Rs':
            vals[nm] = 8.0
        elif nm.startswith('R') and nm[1:].isdigit():
            vals[nm] = 10.0 + int(nm[1:])
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            tau = 0.01 * 10 ** i
            nn = vals.get(f'n{i}', 0.8)
            vals[nm] = tau ** nn / vals.get(f'R{i}', 10.0)
        elif nm.startswith('n') and nm[1:].isdigit():
            vals[nm] = min(0.95, 0.75 + 0.02 * int(nm[1:]))
        elif nm in (f'sigma{ds}', f'Rws{ds}', f'Rw{ds}',
                    f'taus{ds}', f'taud{ds}'):
            vals[nm] = 5.0
    return np.array([vals[nm] for nm in pn], float), pn, ds


def main():
    rows = []
    n_fail = 0
    for nm in fe.X_MODELS:
        md = fe.MODELS[nm]
        special, normal = fe._x_signature_indices(nm)
        pn = list(md['param_names'])
        covered = special + [i for g in normal for i in g]
        ok_cover = (len(covered) == len(pn) and len(set(covered)) == len(pn)
                    and sorted(covered) == list(range(len(pn))))

        p, _, ds = make_p(md)
        c0 = fe._x_canon(p, nm)
        ok_len = len(c0) == len(p)

        diff_names = [x for x in ('sigma', 'Rws', 'Rwo', 'taus', 'taud', 'Rw', 'Aw')
                      if f'{x}{ds}' in pn]
        ok_diff = False
        diff_pos = None
        if diff_names:
            dn = f'{diff_names[0]}{ds}'
            idx = pn.index(dn)
            p2 = p.copy()
            p2[idx] *= 2.0
            c2 = fe._x_canon(p2, nm)
            changed = np.flatnonzero(c2 != c0)
            diff_pos = special.index(idx) if idx in special else None
            ok_diff = (len(changed) == 1 and diff_pos is not None
                       and int(changed[0]) == int(diff_pos))

        ok_swap = True
        swapped = False
        if len(normal) >= 2:
            swapped = True
            p3 = p.copy()
            for col in range(3):
                a, b = normal[0][col], normal[1][col]
                p3[a], p3[b] = p3[b], p3[a]
            c3 = fe._x_canon(p3, nm)
            ok_swap = bool(np.allclose(c3, c0, rtol=1e-12, atol=0.0))

        ok = bool(ok_cover and ok_len and ok_diff and ok_swap)
        n_fail += (not ok)
        rows.append(dict(model=nm, K=md['K'], topology=md['topology'],
                         diffusion=md['diffusion'], special_arc=md['special_arc'],
                         diffusion_suffix=ds, n_param=len(pn),
                         n_canon=len(c0), covered_once=ok_cover,
                         diffusion_changes_only_one=ok_diff,
                         diffusion_canon_pos=diff_pos,
                         normal_swap_invariant=ok_swap,
                         swap_tested=swapped,
                         pass_=ok))
        print(('PASS' if ok else 'FAIL'), nm,
              f'K={md["K"]} {md["topology"]} {md["diffusion"]} '
              f'sp={md["special_arc"]} ds={ds} n={len(pn)} '
              f'cover={ok_cover} diff={ok_diff} swap={ok_swap}')

    OUT.write_text(json.dumps(dict(n_cases=len(rows), n_fail=n_fail,
                                   rows=rows), ensure_ascii=False, indent=1),
                   encoding='utf-8')
    print('TOTAL', len(rows), 'FAIL', n_fail, 'OUT', OUT)
    if n_fail:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
