# -*- coding: utf-8 -*-
"""深挖：K3 自身健康（无硬门、BIC 更优）时为何仍判 K2+W？"""
import sys
import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path[:0] = [ROOT, ROOT + '/panel', ROOT + '/ls_diagnostics']
import fit_engine as FE

F = np.logspace(-2, 5, 61)
MODELS = ['V-K1-ZARC', 'V-K1-ZARC-W', 'V-K1-ZARC-Ws', 'V-K1-ZARC-Wo',
          'V-K2-ZARC', 'V-K2-ZARC-W', 'V-K2-ZARC-Ws', 'V-K2-ZARC-Wo',
          'V-K3-ZARC', 'V-K3-ZARC-W', 'V-K3-ZARC-Ws', 'V-K3-ZARC-Wo']


def make(K, spacing, seed, noise=0.003):
    rng = np.random.default_rng(seed)
    w = 2 * np.pi * F
    lo = -0.5 - (K - 1) * spacing / 2
    taus = np.array([10 ** (lo + i * spacing + rng.uniform(-0.08, 0.08))
                     for i in range(K)])
    Rs = float(rng.uniform(8.0, 12.0))
    Rv = np.linspace(rng.uniform(25.0, 35.0), rng.uniform(6.0, 10.0), K)
    ns = rng.uniform(0.75, 0.95, K)
    Z = np.full(len(F), Rs, complex)
    for R, tau, n in zip(Rv, taus, ns):
        Q = tau ** n / R
        Z = Z + R / (1 + (1j * w * R * Q) ** n)
    Z = Z * (1 + noise * rng.standard_normal(len(F))) \
        + 1j * noise * np.abs(Z) * rng.standard_normal(len(F))
    return F, Z, taus


K, sp, seed = 3, 1.50, 101
f, z, taus = make(K, sp, seed)
print('K_true=3 sp=1.50 seed=101  taus=%s  f=[%.3g, %.3g]'
      % (np.round(taus, 4), F[0], F[-1]))
FE.PRUNE_CORR = 1.01
r = FE.fit_spectrum(f, z.real, z.imag, models=MODELS, n_starts=12, auto=True)
FE.PRUNE_CORR = 0.995

print('%-18s %-9s %-9s %-9s %-6s %s'
      % ('model', 'rwp_w', 'bic', 'corr', 'hard', 'warn'))
for m in MODELS:
    g = r['fits'][m]
    gate = r['dec']['gates'].get(m, {})
    hard = gate.get('hard') or []
    warn = gate.get('warn') or []
    print('%-18s %-9s %-9s %-9s %-6s %s'
          % (m,
             '-' if not np.isfinite(g.get('rwp_w', np.nan)) else '%.3f' % g['rwp_w'],
             '-' if not np.isfinite(g.get('bic', np.nan)) else '%.1f' % g['bic'],
             '-' if not np.isfinite(g.get('max_corr', np.nan)) else '%.4f' % g['max_corr'],
             'Y' if hard else 'N',
             ('|'.join(str(h)[:40] for h in (hard + warn)) or '-')))
print('\nchosen =', r['chosen'])
print('reason =', r['dec'].get('reason', ''))
for key in ('adopt', 'low_f_reliability', 'f_peak', 'arc_closed'):
    print('%s = %s' % (key, r['dec'].get(key)))
print('gates keys =', list(r['dec']['gates'].keys()))
