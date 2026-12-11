# -*- coding: utf-8 -*-
"""DRT via non-negative Tikhonov regularisation (book-consistent).

Definition: gamma(log10 tau) in ohm/decade, Z_DRT(w) = Rs + sum gamma_i *
K(w,tau_i) * dlog10(tau), with the RC kernel K = 1/(1 + j*w*tau).

Numerically: build A (2m x n) with real/imag rows weighted by 1/|Z|,
solve min ||A g - b||^2 + lambda ||D2 g||^2 subject to g >= 0.
D2 = second-difference matrix.  lambda chosen by 3-fold CV on complex points
with the 1-SE rule (same as the desktop analysis).
"""
import numpy as np
from scipy.optimize import nnls

W0 = 2.0 * np.pi
N_TAU = 64
TAU_MIN, TAU_MAX = 5.0329212104487e-07, 5.033
LAMBDA_GRID = np.logspace(-9, 1, 13)


def make_grid():
    return np.logspace(np.log10(TAU_MIN), np.log10(TAU_MAX), N_TAU)


def build_A(f, z, tau, weight='modulus'):
    w = W0 * np.asarray(f, float)
    dlog = np.log10(tau[1]) - np.log10(tau[0])
    K = 1.0 / (1.0 + 1j * np.outer(w, tau))
    if weight == 'modulus':
        wgt = 1.0 / np.maximum(np.abs(z), 1e-3)
    else:
        wgt = np.ones_like(z, float)
    Ar = K.real * wgt[:, None] * dlog
    Ai = K.imag * wgt[:, None] * dlog
    A = np.vstack([Ar, Ai])
    b = np.concatenate([z.real * wgt, z.imag * wgt])
    return A, b, K, dlog


def d2_matrix(n):
    D = np.zeros((n - 2, n))
    for i in range(n - 2):
        D[i, i], D[i, i + 1], D[i, i + 2] = 1.0, -2.0, 1.0
    return D


def solve_nnls(A, b, lam, D):
    Aa = np.vstack([A, np.sqrt(lam) * D])
    ba = np.concatenate([b, np.zeros(D.shape[0])])
    g, _ = nnls(Aa, ba)
    return g


def cv_lambda(f, z, tau, folds=3, seed=0):
    A, b, K, dlog = build_A(f, z, tau)
    D = d2_matrix(len(tau))
    m = len(f)
    rng = np.random.default_rng(seed)
    idx = rng.permutation(m)
    parts = np.array_split(idx, folds)
    scores = []
    for lam in LAMBDA_GRID:
        errs = []
        for val in parts:
            mask = np.ones(m, bool)
            mask[val] = False
            # rebuild A for training subset only
            At, bt, _, _ = build_A(np.asarray(f)[mask], np.asarray(z)[mask], tau)
            g = solve_nnls(At, bt, lam, D)
            Av, bv, _, _ = build_A(np.asarray(f)[val], np.asarray(z)[val], tau)
            errs.append(np.mean((Av @ g - bv) ** 2))
        scores.append((float(lam), float(np.mean(errs))))
    scores = np.array(scores)
    # 1-SE rule: smallest lambda whose error <= min_error + SE(min)
    err_min = scores[:, 1].min()
    se = scores[scores[:, 1] == err_min, 1].std() / np.sqrt(folds)
    if not np.isfinite(se) or se == 0:
        se = err_min * 0.05
    cand = scores[scores[:, 1] <= err_min + se]
    return float(cand[0, 0]), scores


def drt(f, z, lam=None, tau=None, with_cv=True):
    f = np.asarray(f, float)
    z = np.asarray(z, complex)
    tau = tau if tau is not None else make_grid()
    if lam is None and with_cv:
        lam, scores = cv_lambda(f, z, tau)
    elif lam is None:
        lam = 1.4677992676220705e-05
    else:
        scores = None
    A, b, K, dlog = build_A(f, z, tau)
    D = d2_matrix(len(tau))
    g = solve_nnls(A, b, lam, D)
    Rs = float(np.min(z.real) * 0.95)
    # gamma is per-decade: reconstruct with dlog10(tau) factor
    zrec = Rs + (K @ g) * dlog
    rwp = float(np.sqrt(np.mean(np.abs(zrec - z) ** 2)) / np.sqrt(np.mean(np.abs(z) ** 2)) * 100)
    Rp = float(np.sum(g) * dlog)
    return dict(tau=tau, gamma=g, lam=lam, Rs=Rs, zrec=zrec,
                rwp=rwp, Rp=Rp, scores=scores, dlog=dlog)


def peaks(res, min_rel=0.08):
    tau, g = res['tau'], res['gamma']
    out = []
    for i in range(1, len(g) - 1):
        if g[i] > g[i - 1] and g[i] >= g[i + 1] and g[i] > g.max() * min_rel:
            edge = (i <= 2 or i >= len(g) - 3)
            out.append(dict(tau=float(tau[i]), f=float(1 / (W0 * tau[i])),
                            gamma=float(g[i]), edge=edge))
    return sorted(out, key=lambda p: -p['gamma'])
