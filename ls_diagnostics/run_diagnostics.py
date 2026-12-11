# -*- coding: utf-8 -*-
"""Run identifiability diagnostics on all 14 MoO3 spectra (independent of panel)."""
import glob
import json
import os
import sys

import numpy as np
import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fit_core import fit_all_starts
from diagnostics import freq_window_scan, classify_window, cluster_solutions

SRC = 'C:/Users/chiyu/Desktop/MoO3/MoO3'
OUT = os.path.join(HERE, 'reports', 'mo_diagnostics.json')


def read_xlsx(path):
    ws = openpyxl.load_workbook(path, data_only=True).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    f = np.array([r[1] for r in rows], float)
    z = np.array([r[2] for r in rows], float) - 1j * np.array([r[3] for r in rows], float)
    o = np.argsort(f)
    return f[o], z[o]


def main():
    files = sorted(glob.glob(os.path.join(SRC, 'MoO3-*.xlsx')))
    out = {}
    for path in files:
        name = os.path.splitext(os.path.basename(path))[0]
        f, z = read_xlsx(path)
        entry = {}
        for K in (1, 2):
            fitres = fit_all_starts(f, z, K, n_starts=24, seed=7)
            if fitres is None:
                continue
            cl = cluster_solutions(fitres, rwp_tol=1.5, dist_tol=0.45)
            scan = freq_window_scan(f, z, K=K, steps=8, n_starts=10, seed=7)
            verdict, sug = classify_window(scan)
            entry['K%d' % K] = dict(
                best_rwp=round(fitres['best']['rwp'], 3),
                cluster=cl, window_verdict=verdict,
                suggested_f_min=sug,
                scan=[dict(frac=r['frac'], f_min=round(r['f_min'], 4),
                           rwp=r['rwp'],
                           se_med=round(r['se_R_median'], 3),
                           se_max=round(r['se_R_max'], 3)) for r in scan])
        out[name] = entry
        k2 = entry.get('K2', {})
        print('%-22s K2 rwp=%6s  cluster=%-15s window=%-28s' % (
            name, k2.get('best_rwp', 'n/a'),
            k2.get('cluster', {}).get('verdict', 'n/a'),
            k2.get('window_verdict', 'n/a')), flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2, allow_nan=True)
    print('saved:', OUT)


if __name__ == '__main__':
    main()
