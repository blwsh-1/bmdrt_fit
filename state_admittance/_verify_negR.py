# -*- coding: utf-8 -*-
"""Verify L1c can reach the negative-Rp branch (a - Rt|B| < 0)."""
import sys

import numpy as np

sys.path.insert(0, 'D:/bmdrt_fit/state_admittance')
from fit import fit
from models import L1Capacitive

F = np.logspace(-3, 5, 81)
W0 = 2 * np.pi * np.exp(np.mean(np.log(F)))


def synth(Rs, Rt, a, B, Cdl_d):
    w = 2 * np.pi * F
    x = w / W0
    YF = 1.0 / Rt + B / (a + 1j * x)
    return Rs + 1.0 / (YF + 1j * x * Cdl_d)


# Negative-Rp branch: a - Rt|B| < 0.  Book says Re(Z) can enter negative half-plane.
# Rs=10, Rt=1, |B|=20 -> Rt|B|=20 > a=2 -> Ra = Rt^2|B|/(a-Rt|B|) = -1.11
cases = [
    ('Rp>Rt', 10.0, -2.0),   # Rt|B|=2 < a=10 -> Ra>0 -> Rp>Rt
    ('Rp<0 ', 2.0, -20.0),   # Rt|B|=20 > a=2 -> Ra<0 -> Rp<0
]
for name, a, B in cases:
    z = synth(10.0, 1.0, a, B, 1e-4)
    r = fit(F, z, 'L1c', n_starts=16, seed=17)
    if r is None:
        print(name, 'FIT FAILED')
        continue
    d = r['derived']
    print('%s: rwp=%7.4f%% Ra=%s branch=%s  Re(Z)min=%.3g' % (
        name, r['rwp_w'], round(d['Ra'], 3), d['branch'], z.real.min()))
