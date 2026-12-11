# -*- coding: utf-8 -*-
"""Verify Ln can fit mixed capacitive/inductive branches (book p.41 general form)."""
import sys

import numpy as np

sys.path.insert(0, 'D:/bmdrt_fit/state_admittance')
from fit import fit

F = np.logspace(-3, 5, 81)
W0 = 2 * np.pi * np.exp(np.mean(np.log(F)))


def synth(Rs, Rt, Cdl_d, branches):
    w = 2 * np.pi * F
    x = w / W0
    YF = 1.0 / Rt
    for a, B in branches:
        YF = YF + B / (a + 1j * x)
    return Rs + 1.0 / (YF + 1j * x * Cdl_d)


CASES = {
    'two capacitive': [(1.0, -0.5), (0.01, -2.0)],
    'two inductive':  [(1.0, 0.5), (0.01, 2.0)],
    'mixed cap+ind':  [(1.0, -0.5), (0.01, 2.0)],
}

for name, branches in CASES.items():
    z = synth(10, 10, 1e-4, branches)
    r = fit(F, z, 'Ln2', n_starts=24, seed=13)
    if r is None:
        print('%-16s FIT FAILED' % name)
        continue
    ds = r['derived']['branches']
    kinds = [d['kind'] for d in ds]
    ok = sum(k == 'inductive' for k in kinds) == sum(b[1] > 0 for b in branches)
    print('%-16s rwp=%7.4f%%  branches=%s  sign_ok=%s' % (
        name, r['rwp_w'],
        [(round(d['a'], 3), round(d['B'], 3), d['kind']) for d in ds], ok))
