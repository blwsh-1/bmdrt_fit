# -*- coding: utf-8 -*-
"""Batch-fit all 14 MoO3 spectra (7 potentials x OER/epoxidation) with the
independent state-admittance toolkit.  Writes reports/moo3_full_compare.json.

Source: C:/Users/chiyu/Desktop/MoO3/MoO3/*.xlsx
Columns: Frequency (Hz), Z' (ohm), -Z'' (ohm)  =>  Z = Zre - 1j*Zim_mag
"""
import glob
import json
import os
import sys

import numpy as np
import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fit import fit_all
from models import MODEL_REGISTRY

SRC = 'C:/Users/chiyu/Desktop/MoO3/MoO3'
OUT = os.path.join(HERE, 'reports', 'moo3_full_compare.json')
CORE = ['L0', 'L1c', 'L1i', 'L2', 'L2IV', 'Ln2', 'Ln3']
DIFF = ['L0_W', 'L0_O', 'L0_T', 'L1c_W', 'L1c_O', 'L1c_T',
        'Ln2_W', 'Ln2_O', 'Ln2_T']
MODELS = CORE + DIFF
STARTS = 12
SEED = 7


def read_xlsx(path):
    ws = openpyxl.load_workbook(path, data_only=True).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    f = np.array([r[1] for r in rows], float)
    zre = np.array([r[2] for r in rows], float)
    zim_mag = np.array([r[3] for r in rows], float)
    z = zre - 1j * zim_mag
    o = np.argsort(f)
    return f[o], z[o]


def main():
    files = sorted(glob.glob(os.path.join(SRC, 'MoO3-*.xlsx')))
    print('found %d spectra' % len(files))
    all_out = {}
    for path in files:
        name = os.path.splitext(os.path.basename(path))[0]
        f, z = read_xlsx(path)
        print(' fitting:', name, flush=True)
        res = fit_all(f, z, models=CORE, n_starts=STARTS, seed=SEED)
        # diffusion models are much slower (tanh/coth); fewer starts
        for dm in DIFF:
            from fit import fit as _fit
            r = _fit(f, z, dm, n_starts=6, seed=SEED)
            if r is not None:
                res[dm] = r
        table = {}
        for k, r in res.items():
            d = r['derived']
            table[k] = dict(
                rwp=round(r['rwp_w'], 4), nparam=r['model'].nparam,
                Rp=float(d.get('Rp', np.nan)) if d.get('Rp') is not None else None,
                Rt=float(d.get('Rt', np.nan)) if d.get('Rt') is not None else None,
                tau1=float(d.get('tau1', np.nan)) if d.get('tau1') is not None else None,
                tau2=float(d.get('tau2', np.nan)) if d.get('tau2') is not None else None,
                T2_over_4D=float(d.get('T2_over_4D', np.nan)) if d.get('T2_over_4D') is not None else None,
                book_class=d.get('book_class'),
                diff_kind=d.get('diff_kind'),
            )
        all_out[name] = dict(freq_N=len(f), f_min=float(f.min()), f_max=float(f.max()),
                             table=table)
        best = min(table, key=lambda k: table[k]['rwp'])
        print('%-22s best=%-5s %6.3f%%  L2=%6.3f%%  Ln3=%6.3f%%' % (
            name, best, table[best]['rwp'],
            table['L2']['rwp'], table['Ln3']['rwp']))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(all_out, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2, allow_nan=True)
    print('saved:', OUT)


if __name__ == '__main__':
    main()
