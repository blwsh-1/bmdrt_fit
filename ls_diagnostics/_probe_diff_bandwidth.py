# -*- coding: utf-8 -*-
"""决定性验证：扩散/慢弧的分辨是否只取决于低频带宽？

tau=100s（fc=0.0016Hz）时 Ws/Wo/K3 全被判成 W（窗内只看到幂律尾）。
若把 f_min 从 0.01 降到 1e-4（覆盖转折频率），应恢复正确判别。
"""
import sys
import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path[:0] = [ROOT, ROOT + '/panel', ROOT + '/ls_diagnostics']
import fit_engine as FE
from _probe_diff_vs_arc import z_ws, z_wo

MODELS = ['V-K1-ZARC', 'V-K1-ZARC-W', 'V-K1-ZARC-Ws', 'V-K1-ZARC-Wo',
          'V-K2-ZARC', 'V-K2-ZARC-W', 'V-K2-ZARC-Ws', 'V-K2-ZARC-Wo',
          'V-K3-ZARC', 'V-K3-ZARC-W', 'V-K3-ZARC-Ws', 'V-K3-ZARC-Wo']


def make(kind, tau, fmin, seed=101, noise=0.003):
    rng = np.random.default_rng(seed)
    f = np.logspace(np.log10(fmin), 5, 61)
    w = 2*np.pi*f
    Rs = 10.0
    Z = np.full(len(f), Rs, complex)
    for R, tau_a, n in [(20.0, 0.02, 0.85), (8.0, 0.5, 0.85)]:
        Q = tau_a**n / R
        Z = Z + R/(1+(1j*w*R*Q)**n)
    Rw = 6.0
    if kind == 'Ws':
        Z = Z + z_ws(w, Rw, tau)
    elif kind == 'Wo':
        Z = Z + z_wo(w, Rw, tau)
    elif kind == 'K3':
        n = 0.85
        Z = Z + Rw/(1+(1j*w*Rw*(tau**n/Rw))**n)
    Z = Z*(1+noise*rng.standard_normal(len(f))) \
        + 1j*noise*np.abs(Z)*rng.standard_normal(len(f))
    return f, Z


print('%-5s %-6s %-9s %-8s %-22s' % ('truth', 'tau', 'f_min', 'fc', 'chosen'))
for kind in ('Ws', 'Wo', 'K3'):
    for tau in (10.0, 100.0):
        fc = 1/(2*np.pi*tau)
        for fmin in (0.01, 0.001, 1e-4):
            f, z = make(kind, tau, fmin)
            r = FE.fit_spectrum(f, z.real, z.imag, models=MODELS,
                                n_starts=12, auto=True)
            ok = (r['chosen'] == 'V-K2-ZARC-' + kind if kind != 'K3'
                  else r['chosen'] == 'V-K3-ZARC')
            print('%-5s %-6g %-9.0e %-8.1e %-22s %s'
                  % (kind, tau, fmin, fc, r['chosen'] or 'None',
                     'OK' if ok else ''))
