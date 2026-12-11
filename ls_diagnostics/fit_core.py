# -*- coding: utf-8 -*-
"""Self-contained V-K* (Rs + K x R||CPE) fitter for diagnostics only.

Does NOT import panel/.  Mirrors fit_engine.fit_one's weighted complex LS and
multi-start protocol, but records EVERY converged solution so we can cluster
near-optimal solutions (the multi-signature diagnostic).

Model: Z(w) = Rs + sum_{i=1..K} Ri / (1 + (j*w*Ri*Qi)^ni)
Param vector: [Rs, R1,Q1,n1, R2,Q2,n2, ...]
"""
import numpy as np
from scipy.optimize import least_squares

W0 = 2.0 * np.pi


def canonical(p, K):
    """Sort arcs by tau so permutation-symmetric solutions map to one point.

    K arcs are unordered: swapping (R_i,Q_i,n_i) with (R_j,...) gives the
    same impedance.  Without canonicalisation, 'multi-signature' would fire
    on every K2 fit simply because multistart found both orderings.
    """
    p = np.asarray(p, float).copy()
    taus = []
    for i in range(K):
        R, Q, n = p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]
        taus.append((max(R, 1e-9) * max(Q, 1e-15)) ** (1.0 / max(n, 0.3)))
    order = sorted(range(K), key=lambda i: -taus[i])  # slow arc first
    out = [p[0]]
    for i in order:
        out += [p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]]
    return np.array(out)


def z_model(w, p, K):
    Rs = p[0]
    z = np.full_like(np.asarray(w, dtype=complex), Rs, dtype=complex)
    for i in range(K):
        R, Q, n = p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]
        z = z + R / (1.0 + (1j * w * R * Q) ** n)
    return z


def bounds_for(f, z, K):
    rs_lo = max(0.0, float(np.min(z.real)) * 0.2)
    rs_hi = max(rs_lo * 1.01, float(np.min(z.real)) * 3.0)
    zspan = float(np.ptp(z.real))
    r_lo = max(1e-6, zspan * 0.02)
    r_hi = max(r_lo * 10, zspan * 20)
    # tau window: 1/(w_max*10) <= (R*Q)^(1/n) <= 10/w_min
    w = W0 * np.asarray(f, float)
    tau_lo, tau_hi = 1.0 / (w.max() * 10), 10.0 / w.min()
    q_lo = max(1e-12, tau_lo / r_hi)
    q_hi = min(1e2, tau_hi / r_lo)
    lo, hi = [rs_lo], [rs_hi]
    for _ in range(K):
        lo += [r_lo, q_lo, 0.3]
        hi += [r_hi, q_hi, 1.0]
    return np.array(lo), np.array(hi)


def init_for(f, z, K):
    Rs0 = max(0.0, float(np.min(z.real)))
    Rp0 = max(float(np.ptp(z.real)), 1e-3)
    w = W0 * np.asarray(f, float)
    tau0 = 1.0 / w[len(w) // 2]
    q = [Rs0]
    for i in range(K):
        R = Rp0 / (K * (i + 1))
        q += [R, tau0 / max(R, 1e-6), 0.85]
    return np.array(q, float)


def fit_all_starts(f, z, K, n_starts=24, seed=0):
    """Return dict with best solution AND all converged (cost, params) pairs."""
    f = np.asarray(f, float)
    z = np.asarray(z, complex)
    w = W0 * f
    wt = 1.0 / np.maximum(np.abs(z), 1e-3)

    def resid(p):
        r = (z_model(w, p, K) - z) * wt
        return np.concatenate([r.real, r.imag])

    lo, hi = bounds_for(f, z, K)
    base = init_for(f, z, K)
    rng = np.random.default_rng(seed)
    sols = []
    for k in range(n_starts):
        if k == 0:
            p0 = base.copy()
        else:
            p0 = base * np.exp(rng.normal(0, 0.7, len(base)))
            p0[0] = base[0] * np.exp(rng.normal(0, 0.1))
        p0 = np.clip(p0, lo + 1e-10 * (hi - lo), hi - 1e-10 * (hi - lo))
        try:
            sol = least_squares(resid, p0, bounds=(lo, hi), max_nfev=2500,
                                xtol=1e-9, ftol=1e-9, gtol=1e-9)
        except Exception:
            continue
        rwp = float(np.sqrt(np.mean(np.abs(z_model(w, sol.x, K) - z) ** 2))
                    / np.sqrt(np.mean(np.abs(z) ** 2)) * 100)
        sols.append(dict(cost=float(sol.cost), rwp=rwp, p=sol.x.copy(),
                         success=bool(sol.success)))
    if not sols:
        return None
    best = min(sols, key=lambda s: s['cost'])
    return dict(best=best, sols=sols, K=K, n_starts=n_starts)


def rel_se(f, z, K, p, cost):
    """Linearised relative standard errors of each parameter."""
    w = W0 * np.asarray(f, float)
    z = np.asarray(z, complex)
    wt = 1.0 / np.maximum(np.abs(z), 1e-3)
    eps = 1e-6
    J = np.zeros((2 * len(z), len(p)))
    for j in range(len(p)):
        pp, pm = p.copy(), p.copy()
        pp[j] += eps * max(abs(p[j]), 1e-6)
        pm[j] -= eps * max(abs(p[j]), 1e-6)
        rp = (z_model(w, pp, K) - z) * wt
        rm = (z_model(w, pm, K) - z) * wt
        dh = (pp[j] - pm[j])
        J[:, j] = np.concatenate([(rp.real - rm.real) / dh,
                                  (rp.imag - rm.imag) / dh])
    try:
        C = np.linalg.inv(J.T @ J)
        n = 2 * len(z)
        s2 = 2.0 * cost / max(n - len(p), 1)
        return np.sqrt(np.abs(np.diag(C)) * s2) / np.maximum(np.abs(p), 1e-30)
    except Exception:
        return np.full(len(p), np.nan)
