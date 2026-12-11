# -*- coding: utf-8 -*-
"""Independent fitter for the state-admittance model family.

Self-contained: no import from panel/ or tools/.  Mirrors the fitting protocol
of two_state_probe.py (multi-start, 1/|Z| weights, Jacobian-based relative SE).
"""
import numpy as np
from scipy.optimize import least_squares

try:
    from .models import MODEL_REGISTRY
except ImportError:
    from models import MODEL_REGISTRY


def fit(f, z, model, n_starts=16, seed=7, w=None):
    """Fit one model to one spectrum.

    Parameters
    ----------
    f, z : arrays, frequency (Hz) and complex impedance
    model : str (registry key) or a model instance
    n_starts, seed : multi-start control
    w : optional weights; default 1/|Z|

    Returns
    -------
    dict with q, zmodel, rwp_w, rel_se, derived, nfev, converged
    """
    if isinstance(model, str):
        if model not in MODEL_REGISTRY:
            raise KeyError('unknown model %r; available: %s' % (
                model, sorted(MODEL_REGISTRY)))
        m = MODEL_REGISTRY[model](f, z)
    else:
        m = model

    z = np.asarray(z, complex)
    if w is None:
        w = 1.0 / np.maximum(np.abs(z), 1e-3)

    def resid(q):
        r = (m.z(f, q) - z) * w
        return np.concatenate([r.real, r.imag])

    lo, hi = m.bounds()
    base = m.init()
    anchors = m.anchor_starts() if hasattr(m, 'anchor_starts') else []
    starts = anchors + [base]
    rng = np.random.default_rng(seed)
    best = None
    for k in range(n_starts):
        if k < len(starts):
            q0 = starts[k].copy()
        else:
            q0 = base * np.exp(rng.normal(0, 0.7, size=len(base)))
            q0[0] = base[0] * np.exp(rng.normal(0, 0.15))
        q0 = np.clip(q0, lo + 1e-9, hi - 1e-9)
        try:
            sol = least_squares(resid, q0, bounds=(lo, hi), max_nfev=4000,
                                xtol=1e-10, ftol=1e-10, gtol=1e-10)
        except Exception:
            continue
        if best is None or sol.cost < best.cost:
            best = sol
    if best is None:
        return None

    q = best.x
    zm = m.z(f, q)
    rwp = float(np.sqrt(np.mean((np.abs(zm - z) * w) ** 2)) * 100)
    n = 2 * len(z)
    k = len(q)
    se = {}
    try:
        J = best.jac
        C = np.linalg.inv(J.T @ J)
        s2 = 2.0 * float(best.cost) / max(n - k, 1)
        for i, nm in enumerate(m.names):
            se[nm] = float(np.sqrt(abs(C[i, i]) * s2) / max(abs(q[i]), 1e-30))
    except Exception:
        pass
    return dict(q=q, zmodel=zm, rwp_w=rwp, cost=float(best.cost),
                rel_se=se, derived=m.derived(q), nfev=int(best.nfev),
                n_starts=n_starts, model=m, converged=bool(best.success))


def fit_all(f, z, models=None, n_starts=16, seed=7):
    """Fit every model in the registry and return a comparable table."""
    models = models or list(MODEL_REGISTRY)
    out = {}
    for name in models:
        r = fit(f, z, name, n_starts=n_starts, seed=seed)
        if r is None:
            continue
        out[name] = r
    return out
