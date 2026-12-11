# -*- coding: utf-8 -*-
"""Wrap a base state-admittance model with a diffusion process in series.

Book (p.112, p.258-264): diffusion is part of the Faradaic impedance,
    Z_F = R_t + Z_diff,   Z = Rs + 1/(1/Z_F + jw Cdl)
so the diffusion branch sits in series with charge transfer, and that series
combination is in parallel with the double layer.  This module implements
that topology (NOT a naive Z_base + Z_diff at the very outside).

Models: W (semi-infinite), O (finite permeable), T (finite blocking).
"""
import numpy as np

from diffusion import z_diffusion, low_freq_limit
from models import L0OnlyE, L1Capacitive, L1Inductive, LnUncoupled

W0_FACTOR = 2.0 * np.pi


class WithDiffusion:
    """Base model + one diffusion element in the Faradaic branch.

    Parameters = base parameters + (Z0, B).  kind 'W' uses only Z0.
    """

    def __init__(self, base, kind='O'):
        self.base = base
        self.kind = kind.upper()
        self.names = tuple(base.names) + (('Z0',) if self.kind == 'W' else ('Z0', 'B'))
        self.nparam = len(self.names)
        self.f = base.f
        self.zdata = base.zdata
        self.w0 = base.w0

    def bounds(self):
        lo, hi = self.base.bounds()
        zmax = float(np.max(np.abs(self.zdata)))
        lo = list(lo) + [1e-6]
        hi = list(hi) + [zmax * 1e3]
        if self.kind != 'W':
            lo.append(1e-6)
            hi.append(1e4)
        return np.array(lo), np.array(hi)

    def init(self):
        q = list(self.base.init())
        zmax = float(np.max(np.abs(self.zdata)))
        q.append(zmax * 0.1)
        if self.kind != 'W':
            q.append(1.0)
        return np.array(q, float)

    def z(self, f, q):
        w = W0_FACTOR * np.asarray(f, float)
        nb = self.base.nparam
        qb = np.asarray(q[:nb], float)
        qd = np.asarray(q[nb:], float)
        Z0 = qd[0]
        B = qd[1] if self.kind != 'W' else 1.0
        # Reconstruct base YF (without Cdl) and Cdl, then insert Z_diff in series
        # with Rt:  Y_F = 1/(Rt + Z_diff) + extra_state_terms
        # For L0/L1/Ln we need the base's Faradaic admittance separate from Cdl.
        yf, ydl = self._split_base(w, qb)
        Zd = z_diffusion(w, Z0, B, self.kind)
        # Rt is the first charge-transfer resistance in every base model.
        Rt = qb[1]
        yf_new = 1.0 / (Rt + Zd)
        # Remove 1/Rt from yf and add the diffused version
        yf = yf - 1.0 / Rt + yf_new
        return qb[0] + 1.0 / (yf + ydl)

    def _split_base(self, w, qb):
        """Return (YF, Ydl) such that base.z = Rs + 1/(YF+Ydl)."""
        Rs = qb[0]
        Zbase = self.base.z(np.asarray(w, float) / W0_FACTOR, qb)
        ytot = 1.0 / (Zbase - Rs)
        # double-layer admittance from base model
        if getattr(self.base, 'with_cpe', False):
            ydl = (1j * w) ** qb[3] * qb[2]
        else:
            # L0/L2 store Cdl as raw param; L0 idx2, L2 idx2 scaled
            ydl = 1j * w * qb[2]
        return ytot - ydl, ydl

    def derived(self, q):
        nb = self.base.nparam
        d = dict(self.base.derived(np.asarray(q[:nb], float)))
        qd = np.asarray(q[nb:], float)
        d['diff_kind'] = self.kind
        d['Z0'] = qd[0]
        if self.kind != 'W':
            d['B'] = qd[1]
            d['diff_low_freq'] = low_freq_limit(qd[0], qd[1], self.kind,
                                                Rt=d.get('Rt', 1.0))
        return d

    def anchor_starts(self):
        return [np.concatenate([q, self.init()[self.base.nparam:]])
                for q in (self.base.anchor_starts()
                          if hasattr(self.base, 'anchor_starts') else [self.base.init()])]


def register_diffusion_models(registry):
    """Add wrapped variants for a few bases."""
    factories = {
        'L0_W':  lambda f, z: WithDiffusion(L0OnlyE(f, z), 'W'),
        'L0_O':  lambda f, z: WithDiffusion(L0OnlyE(f, z), 'O'),
        'L0_T':  lambda f, z: WithDiffusion(L0OnlyE(f, z), 'T'),
        'L1c_W': lambda f, z: WithDiffusion(L1Capacitive(f, z), 'W'),
        'L1c_O': lambda f, z: WithDiffusion(L1Capacitive(f, z), 'O'),
        'L1c_T': lambda f, z: WithDiffusion(L1Capacitive(f, z), 'T'),
        'Ln2_W': lambda f, z: WithDiffusion(LnUncoupled(f, z, n=2), 'W'),
        'Ln2_O': lambda f, z: WithDiffusion(LnUncoupled(f, z, n=2), 'O'),
        'Ln2_T': lambda f, z: WithDiffusion(LnUncoupled(f, z, n=2), 'T'),
    }
    registry.update(factories)
    return registry
