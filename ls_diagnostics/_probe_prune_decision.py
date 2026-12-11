# -*- coding: utf-8 -*-
"""诊断：被 C4 剪掉的 K3 到底可不可辨识？临时关剪枝对比，不改面板文件。

对 probe_usurp.py 中被判成 K2+W 的几条，比较：
  默认 PRUNE_CORR=0.995  vs  关闭剪枝 PRUNE_CORR=1.01
看 K3 无扩散档自身的 max_corr / rwp_w / hard gate / BIC。
若 K3 自身也破 0.995 → 剪枝没杀错；若 K3 健康 → 剪枝前提有误。
"""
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


def run(f, z, prune):
    old = FE.PRUNE_CORR
    FE.PRUNE_CORR = 0.995 if prune else 1.01
    try:
        return FE.fit_spectrum(f, z.real, z.imag, models=MODELS,
                               n_starts=12, auto=True)
    finally:
        FE.PRUNE_CORR = old


CASES = [(3, 0.70, 303), (3, 0.85, 202), (3, 1.00, 303), (3, 1.50, 101),
         (2, 0.85, 101)]
WATCH = ['V-K2-ZARC', 'V-K2-ZARC-W', 'V-K3-ZARC']

for K, sp, seed in CASES:
    f, z, taus = make(K, sp, seed)
    print('\n=== K_true=%d sp=%.2f seed=%d  true taus=%s ==='
          % (K, sp, seed, np.round(taus, 4)))
    for prune in (True, False):
        r = run(f, z, prune)
        tag = 'PRUNE=0.995' if prune else 'PRUNE=OFF '
        print('  %s chosen=%-18s' % (tag, r['chosen']))
        for m in WATCH:
            g = r['fits'][m]
            gate = r['dec']['gates'].get(m, {})
            hard = gate.get('hard') or []
            warn = gate.get('warn') or []
            print('    %-14s corr=%s rwp_w=%s bic=%s skip=%s hard=%s warn=%s'
                  % (m,
                     '-' if not np.isfinite(g.get('max_corr', np.nan))
                     else '%.4f' % g['max_corr'],
                     '-' if not np.isfinite(g.get('rwp_w', np.nan))
                     else '%.3f' % g['rwp_w'],
                     '-' if not np.isfinite(g.get('bic', np.nan))
                     else '%.1f' % g['bic'],
                     'Y' if g.get('skipped') else 'N',
                     ('|'.join(str(h)[:26] for h in hard) or '-'),
                     ('|'.join(str(h)[:26] for h in warn) or '-')))
            if g.get('skip_reason'):
                print('      skip_reason: %s' % g['skip_reason'][:100])
