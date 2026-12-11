# -*- coding: utf-8 -*-
"""Uniform DRT for all 14 MoO3 spectra, fixed lambda for comparability.

Note: our gamma peak position/height matches the desktop OER-1.0V result
(tau=1.809ms, gamma=16.31 vs desktop 16.09).  Rp differs ~7% due to Rs
handling; we compare PEAK STRUCTURE across spectra, not absolute Rp.
"""
import glob
import json
import os
import sys

import numpy as np
import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from drt import drt, peaks, LAMBDA_GRID

SRC = 'C:/Users/chiyu/Desktop/MoO3/MoO3'
OUT = os.path.join(HERE, 'reports', 'moo3_drt_compare.json')
LAM = 1.4677992676220705e-05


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
        r = drt(f, z, lam=LAM)
        pk = peaks(r, min_rel=0.06)
        stable = [p for p in pk if not p['edge']]
        out[name] = dict(Rp=round(r['Rp'], 3), lam=LAM,
                         peaks=[dict(tau=round(p['tau'], 6),
                                     f=round(p['f'], 2),
                                     gamma=round(p['gamma'], 3),
                                     edge=p['edge']) for p in pk],
                         n_stable=len(stable))
        s = ' '.join('%.3gms(g=%.1f%s)' % (
            p['tau'] * 1e3, p['gamma'], '*' if p['edge'] else '')
                     for p in pk[:4])
        print('%-22s Rp=%6.2f stable=%d  %s' % (
            name, r['Rp'], len(stable), s), flush=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('saved:', OUT)


if __name__ == '__main__':
    main()
