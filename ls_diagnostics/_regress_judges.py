# -*- coding: utf-8 -*-
"""Regression: compare judge-modified fit_engine against the backup version.

Loads backup fit_engine.py as a separate module and compares chosen/Rwp/BIC
on all 14 MoO3 spectra.  Any change in chosen would mean the diagnostics
leaked into decisions (they must not).
"""
import glob
import importlib.util
import os
import sys

import numpy as np
import openpyxl

ROOT = 'D:/bmdrt_fit'
sys.path.insert(0, os.path.join(ROOT, 'panel'))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


new = importlib.import_module('fit_engine')
old = load_module('fit_engine_old',
                  os.path.join(ROOT, '_backup_judges_20261209', 'fit_engine.py'))


def read_xlsx(path):
    ws = openpyxl.load_workbook(path, data_only=True).active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    f = np.array([r[1] for r in rows], float)
    zre = np.array([r[2] for r in rows], float)
    zim = -np.array([r[3] for r in rows], float)
    o = np.argsort(f)
    return f[o], zre[o], zim[o]


files = sorted(glob.glob('C:/Users/chiyu/Desktop/MoO3/MoO3/MoO3-*.xlsx'))
models = ['V-K1-ZARC', 'V-K2-ZARC', 'V-K3-ZARC']
changed = 0
for path in files:
    name = os.path.splitext(os.path.basename(path))[0]
    f, zre, zim = read_xlsx(path)
    ro = old.fit_spectrum(f, zre, zim, models=models, n_starts=10, auto=True)
    rn = new.fit_spectrum(f, zre, zim, models=models, n_starts=10, auto=True)
    co, cn = ro['chosen'], rn['chosen']
    flags = '' if co == cn else '  <<< CHANGED'
    if co != cn:
        changed += 1
    print('%-22s old=%-12s new=%-12s%s' % (name, co, cn, flags), flush=True)
print('changed:', changed, '/', len(files))
