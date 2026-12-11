# -*- coding: utf-8 -*-
"""Verify diffusion-wrapped models fit synthetic spectra with W/O/T."""
import sys

import numpy as np

sys.path.insert(0, 'D:/bmdrt_fit/state_admittance')
from fit import fit
from diffusion import z_diffusion

F = np.logspace(-3, 5, 81)
W = 2 * np.pi * F


def synth_with_diff(Z0, B, kind, Rt=20.0, Rs=10.0, Cdl=1e-4):
    """Z = Rs + 1/(1/(Rt+Zdiff) + jw Cdl)."""
    Zd = z_diffusion(W, Z0, B, kind)
    return Rs + 1.0 / (1.0 / (Rt + Zd) + 1j * W * Cdl)


for kind in 'WOT':
    z = synth_with_diff(5.0, 0.5, kind)
    r = fit(F, z, 'L0_' + kind, n_starts=12, seed=5)
    if r is None:
        print(kind, 'FIT FAILED')
        continue
    d = r['derived']
    print('%s: rwp=%7.4f%%  Z0=%s  B=%s  low_freq=%s' % (
        kind, r['rwp_w'],
        round(d['Z0'], 3), round(d.get('B', 0), 3),
        d.get('diff_low_freq', {}).get('note', 'n/a')))
