# -*- coding: utf-8 -*-
"""Generate synthetic spectra from the book's four L2 classes and verify L2 can fit them."""
import sys

import numpy as np

sys.path.insert(0, 'D:/bmdrt_fit/state_admittance')
from fit import fit
from models import L2Coupled, L2CoupledIV

F = np.logspace(-3, 5, 81)
W0 = 2 * np.pi * np.exp(np.mean(np.log(F)))


def synth(Rs, Rt, Cdl_d, A, B, D, T):
    """Y_F = 1/Rt + (A+jwB)/(D-w^2+jwT); Z = Rs + 1/(YF + jw Cdl)."""
    w = 2 * np.pi * F
    x = w / W0
    YF = 1.0 / Rt + (A + 1j * x * B) / (D - x ** 2 + 1j * x * T)
    return Rs + 1.0 / (YF + 1j * x * Cdl_d)


# Book examples (dimensionless in the same normalisation as our model).
CASES = {
    'I  (A>0,B>0)':   dict(Rs=10, Rt=8, Cdl_d=1e-4, A=0.5,  B=0.8,  D=4.0,  T=6.0),
    'II (A<0,B>0)':   dict(Rs=10, Rt=10, Cdl_d=1e-4, A=-0.1, B=1.0,  D=4.0,  T=20.0),
    'III(A>0,B<0)':   dict(Rs=10, Rt=10, Cdl_d=1e-4, A=0.3,  B=-0.5, D=3.0,  T=8.0),
    'IVa(A<0,B<0)':   dict(Rs=10, Rt=10, Cdl_d=1e-4, A=-1.0, B=-0.1, D=2.0,  T=12.0),
    'IVb(A<0,B<0)':   dict(Rs=10, Rt=10, Cdl_d=1e-4, A=-0.1, B=-1.0, D=2.0,  T=12.0),
}

for name, p in CASES.items():
    z = synth(p['Rs'], p['Rt'], p['Cdl_d'], p['A'], p['B'], p['D'], p['T'])
    r = fit(F, z, 'L2', n_starts=24, seed=11)
    if r is None:
        print('%-14s FIT FAILED' % name)
        continue
    d = r['derived']
    ok = (np.sign(d['A']) == np.sign(p['A']) and
          np.sign(d['B']) == np.sign(p['B']))
    print('%-14s rwp=%7.3f%%  A=%+.3g(exp %+.3g)  B=%+.3g(exp %+.3g)  class=%s  sign_ok=%s' % (
        name, r['rwp_w'], d['A'], p['A'], d['B'], p['B'], d['book_class'], ok))
