# -*- coding: utf-8 -*-
"""核实 L1 感抗两种原型的拟合能力：书 Rt∥(R0+L) vs 面板串联 R+ARC+L。"""
import json
import sys

import numpy as np
from scipy.optimize import least_squares

sys.path.insert(0, 'panel')
sys.path.insert(0, 'tools')

d = json.load(open('panel/workspace/state.json', encoding='utf-8'))


def book_L(q, w):
    Rs, Rt, R0, L, Cdl = q
    YF = 1.0 / Rt + 1.0 / (R0 + 1j * w * L)
    return Rs + 1.0 / (YF + 1j * w * Cdl)


def book_L_cpe(q, w):
    Rs, Rt, R0, L, Q, n = q
    YF = 1.0 / Rt + 1.0 / (R0 + 1j * w * L)
    return Rs + 1.0 / (YF + (1j * w) ** n * Q)


def panel_L(q, w):
    Rs, R, Q, n, L = q
    return Rs + R / (1.0 + (1j * w * R * Q) ** n) + 1j * w * L


def no_L_cpe(q, w):
    Rs, R, Q, n = q
    return Rs + R / (1.0 + (1j * w * R * Q) ** n)


CASES = [
    ('书原型 Rt||(R0+L)+C', book_L,
     np.array([0, 1e-3, 1e-3, 1e-6, 1e-9]),
     np.array([1e3, 1e7, 1e7, 1e6, 1e2])),
    ('书原型 Rt||(R0+L)+Q', book_L_cpe,
     np.array([0, 1e-3, 1e-3, 1e-6, 1e-9, 0.3]),
     np.array([1e3, 1e7, 1e7, 1e6, 1e2, 1.0])),
    ('面板串联 R+ARC+L', panel_L,
     np.array([0, 1e-3, 1e-12, 0.3, -1e3]),
     np.array([1e3, 1e7, 1e2, 1.0, 1e6])),
    ('无 L 基线 R+ARC', no_L_cpe,
     np.array([0, 1e-3, 1e-12, 0.3]),
     np.array([1e3, 1e7, 1e2, 1.0])),
]

for key in ['MoO3-环氧化-1V', 'MoO3-OER-1.0V']:
    r = d['results'][key]
    f = np.asarray(r['f'], float)
    z = np.array(r['z'], float) + 1j * np.array(r['zi'], float)
    o = np.argsort(f)
    f, z = f[o], z[o]
    w = 2 * np.pi * f
    print('===', key, '===')
    for name, fn, lo, hi in CASES:
        best = None
        for s in range(12):
            rng = np.random.default_rng(s)
            p0 = lo + (hi - lo) * rng.random(len(lo))
            try:
                res = least_squares(
                    lambda p: np.concatenate([(fn(p, w) - z).real,
                                              (fn(p, w) - z).imag]),
                    p0, bounds=(lo, hi), max_nfev=4000)
            except Exception:
                continue
            zm = fn(res.x, w)
            rw = np.sqrt(np.mean(np.abs(zm - z) ** 2)) / np.sqrt(
                np.mean(np.abs(z) ** 2)) * 100
            if best is None or rw < best[0]:
                best = (rw, res.x)
        print(' %-22s Rwp=%7.3f%%  %s' % (
            name, best[0], np.array2string(best[1], precision=4)))
    print()
