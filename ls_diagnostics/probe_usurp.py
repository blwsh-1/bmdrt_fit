# -*- coding: utf-8 -*-
"""Probe: does LS misjudge a marginally-resolvable K-arc spectrum as (K-1)+diffusion?

Design (same synthesis as tools/ls_bench.py):
  K in {2,3}, tau spacing in {0.55, 0.7, 0.85, 1.0, 1.2, 1.5} dec,
  diff_true = none, noise 0.3%, 3 seeds each.  If tau arcs are too close to
  resolve, a lower-K model + a diffusion tail may fit comparably and win on
  BIC -- the 'diffusion usurping an arc' failure mode (_usurp_diagnose).

Reports for each case: chosen (K,diff), true (K, none), and the usurp gate.
"""
import collections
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
    """Same form as ls_bench.make_spectrum, but tau spacing is explicit."""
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
    return F, Z, dict(K=K, spacing=spacing, taus=taus, Rs=Rs, Rv=Rv, ns=ns)


def kd(name):
    if not name:
        return None, None
    K = FE._k_of(name)
    d = FE.MODELS.get(name, {}).get('diffusion')
    return K, d


rows = []
for K in (2, 3):
    for sp in (0.55, 0.7, 0.85, 1.0, 1.2, 1.5):
        for seed in (101, 202, 303):
            f, z, truth = make(K, sp, seed)
            r = FE.fit_spectrum(f, z.real, z.imag, models=MODELS,
                                n_starts=12, auto=True)
            chosen = r['chosen']
            kc, dc = kd(chosen)
            dec = r['dec']
            usurp = None
            for m, g in dec['gates'].items():
                if g.get('hard') and any('扩散' in h for h in g['hard']):
                    usurp = m
            rows.append(dict(K=K, sp=sp, seed=seed, chosen=chosen,
                             kc=kc, dc=dc, usurp=usurp,
                             reason=dec.get('reason', '')[:90]))

# summary by (K, spacing)
print('%-3s %-6s %-9s %-9s %s' % ('K', 'spacing', 'exact', 'usurped', 'chosen分布'))
for K in (2, 3):
    for sp in (0.55, 0.7, 0.85, 1.0, 1.2, 1.5):
        sub = [r for r in rows if r['K'] == K and r['sp'] == sp]
        exact = sum(1 for r in sub if r['kc'] == K and r['dc'] is None)
        usurped = sum(1 for r in sub if r['kc'] == K - 1 and r['dc'] is not None)
        cnt = collections.Counter('%s%s' % (r['kc'], r['dc'] or '-') for r in sub)
        print('%-3d %-6.2f %-9s %-9s %s' % (
            K, sp, '%d/%d' % (exact, len(sub)), '%d/%d' % (usurped, len(sub)),
            dict(cnt)))

np.save(ROOT + '/ls_diagnostics/reports/usurp_probe.npy',
        np.array(rows, dtype=object))
print('saved rows:', len(rows))
