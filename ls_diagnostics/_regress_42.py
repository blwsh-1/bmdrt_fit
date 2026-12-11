# -*- coding: utf-8 -*-
"""Regression on 42 synthetic benchmark cases: chosen must not change."""
import importlib.util
import os
import sys

import csv
import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path.insert(0, os.path.join(ROOT, 'panel'))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


new = importlib.import_module('fit_engine')
old = load_module('fit_engine_old42',
                  os.path.join(ROOT, '_backup_judges_20261209', 'fit_engine.py'))

cases = {}
with open('D:/LS拟合绿色版/bench_42_cases.csv', encoding='utf-8-sig') as fh:
    for row in csv.DictReader(fh):
        cases.setdefault(row['case'], []).append(row)
models = ['V-K1-ZARC', 'V-K2-ZARC', 'V-K3-ZARC', 'V-K4-ZARC']
changed = 0
total = 0
for case in sorted(cases):
    g = cases[case]
    f = np.array([float(r['f_Hz']) for r in g])
    zre = np.array([float(r['Zre_ohm']) for r in g])
    zim = np.array([float(r['Zim_ohm']) for r in g])
    ro = old.fit_spectrum(f, zre, zim, models=models, n_starts=8, auto=True)
    rn = new.fit_spectrum(f, zre, zim, models=models, n_starts=8, auto=True)
    total += 1
    if ro['chosen'] != rn['chosen']:
        changed += 1
        print('%s CHANGED: %s -> %s' % (case, ro['chosen'], rn['chosen']),
              flush=True)
print('42-case regression: changed %d / %d' % (changed, total))
