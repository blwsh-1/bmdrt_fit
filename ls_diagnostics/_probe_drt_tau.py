# -*- coding: utf-8 -*-
"""DRT 峰位能否约束 tau？先测最前提：合成谱上 DRT 自己检出几个峰、准不准。

用 LS 现用的面板 Gaussian-RBF DRT（_drt_peaks, lam=1e-3），对比真值 tau。
若 DRT 连第三峰都检不出 → 约束无信息可加；若检出且位置准 → 再谈约束。
"""
import sys
import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path[:0] = [ROOT, ROOT + '/panel', ROOT + '/ls_diagnostics']
import fit_engine as FE

F = np.logspace(-2, 5, 61)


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


CASES = [(3, 0.70, 303), (3, 0.85, 202), (3, 1.00, 303),
         (3, 1.20, 303), (3, 1.50, 101), (2, 0.85, 101)]

print('%-20s %-28s %-28s' % ('case', 'true tau', 'DRT peaks (tau,R)'))
for K, sp, seed in CASES:
    f, z, taus = make(K, sp, seed)
    pk = FE._drt_peaks(f, z)
    print('%-20s %-28s' % (
        'K%d sp%.2f s%d' % (K, sp, seed),
        np.array2string(taus, precision=4)))
    if pk is None:
        print('  %-28s' % 'None')
    else:
        for tau, R in pk[:6]:
            print('  tau=%-9.5g R=%-8.3f  (log10tau=%.3f)' % (tau, R, np.log10(tau)))
        # 每个真值 tau 找最近的 DRT 峰，报偏差
        pt = np.array([p[0] for p in pk])
        print('  nearest-peak log10 offset per true tau: %s'
              % np.array2string(
                  np.array([np.min(np.abs(np.log10(pt) - np.log10(t))) for t in taus]),
                  precision=3))
