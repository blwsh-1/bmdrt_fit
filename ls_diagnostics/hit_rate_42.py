# -*- coding: utf-8 -*-
"""42-case K-identification hit rate: current LS vs pre-judge-change backup.

'Pass' = chosen model's K == K_true.  Also report +/-1 tolerance and
per-K_true breakdown.  Both versions use identical settings.
"""
import csv
import importlib.util
import os
import sys
import collections

import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path.insert(0, os.path.join(ROOT, 'panel'))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


new = importlib.import_module('fit_engine')
old = load_module('fit_engine_oldhit',
                  os.path.join(ROOT, '_backup_judges_20261209', 'fit_engine.py'))

cases = {}
for r in csv.DictReader(open('D:/LS拟合绿色版/bench_42_cases.csv',
                             encoding='utf-8-sig')):
    cases.setdefault(r['case'], []).append(r)

MODELS = ['V-K1-ZARC', 'V-K2-ZARC', 'V-K3-ZARC', 'V-K4-ZARC']


def k_of(chosen):
    if not chosen:
        return None
    for K in range(1, 5):
        if chosen.startswith('V-K%d-' % K):
            return K
    return None


def run(engine):
    hits = collections.defaultdict(lambda: dict(n=0, exact=0, pm1=0, none=0))
    detail = []
    for case in sorted(cases, key=int):
        rows = cases[case]
        k_true = int(rows[0]['K_true'])
        f = np.array([float(r['f_Hz']) for r in rows])
        zre = np.array([float(r['Zre_ohm']) for r in rows])
        zim = np.array([float(r['Zim_ohm']) for r in rows])
        res = engine.fit_spectrum(f, zre, zim, models=MODELS,
                                  n_starts=12, auto=True)
        k_ch = k_of(res['chosen'])
        b = hits[k_true]
        b['n'] += 1
        if k_ch is None:
            b['none'] += 1
        elif k_ch == k_true:
            b['exact'] += 1
            b['pm1'] += 1
        elif abs(k_ch - k_true) == 1:
            b['pm1'] += 1
        detail.append((case, k_true, k_ch, res['chosen']))
    return hits, detail


for label, eng in [('OLD (backup)', old), ('NEW (current)', new)]:
    hits, detail = run(eng)
    tot = sum(v['n'] for v in hits.values())
    ex = sum(v['exact'] for v in hits.values())
    pm = sum(v['pm1'] for v in hits.values())
    nn = sum(v['none'] for v in hits.values())
    print('=== %s ===' % label)
    print('exact %d/%d (%.1f%%)  +/-1 %d/%d (%.1f%%)  no-model %d'
          % (ex, tot, 100 * ex / tot, pm, tot, 100 * pm / tot, nn))
    for k in sorted(hits):
        v = hits[k]
        print('  K_true=%d n=%2d exact=%2d pm1=%2d none=%d'
              % (k, v['n'], v['exact'], v['pm1'], v['none']))
    if label.startswith('NEW'):
        print('  misses (case, true, chosen):')
        print('   ', [(c, t, k) for c, t, k, _ in detail if k != t])
    print()
