# -*- coding: utf-8 -*-
"""Diffusion process admittances W / O / T (book chapter 6, p.84-96).

    W (semi-infinite):  Z = Z0 (jw)^(-1/2)                 tan(phi)=1
    O (finite, permeable): Z = Z0 (jw)^(-1/2) tanh(B sqrt(jw))  -> R||C at low w
    T (finite, blocking):  Z = Z0 (jw)^(-1/2) coth(B sqrt(jw))  -> pure C at low w

Numerically stable forms:
    tanh(s)/s  -> 1 - s^2/3 + ... as s->0
    coth(s)/s  -> 1/s^2 + 1/3 - s^2/45 ... as s->0
Z_O = Z0 * B * tanh(s)/s,  Z_T = Z0 * B * coth(s)/s with s = B sqrt(jw).
"""
import numpy as np


def z_diffusion(w, Z0, B, kind):
    """Complex diffusion impedance.  w in rad/s, Z0>0, B>0, kind in W/O/T."""
    w = np.asarray(w, float)
    jw = 1j * w
    k = kind.upper()
    if k == 'W':
        return Z0 / np.sqrt(np.where(w > 0, jw, 1e-30 + 1j * 1e-30))
    s = B * np.sqrt(np.where(w > 0, jw, 1e-30 + 1j * 1e-30))
    tiny = np.abs(s) < 1e-3
    # large |Re(s)|: tanh -> 1, coth -> 1; clip to avoid exp overflow warnings
    big = np.real(s) > 300.0
    ss = np.where(tiny | big, 1.0 + 0j, s)
    if k == 'O':
        tanh_s = np.where(big, 1.0 + 0j, np.tanh(ss))
        ratio = np.where(tiny, 1.0 - ss ** 2 / 3.0, tanh_s / ss)
        ratio = np.where(big, 1.0 / ss, ratio)
    elif k == 'T':
        coth_s = np.where(big, 1.0 + 0j, 1.0 / np.tanh(ss))
        ratio = np.where(tiny, 1.0 / ss ** 2 + 1.0 / 3.0, coth_s / ss)
        ratio = np.where(big, 1.0 / ss, ratio)
    else:
        raise ValueError('kind must be W/O/T, got %r' % kind)
    return Z0 * B * ratio


def low_freq_limit(Z0, B, kind, Rt=1.0):
    """Diagnostic: omega->0 behaviour (book p.264 table)."""
    k = kind.upper()
    if k == 'W':
        return dict(Z0_inf=True, Rp='inf', note='Z -> inf, 45 deg')
    if k == 'T':
        return dict(Z0_inf=True, Rp='inf', note='pure capacitive, Z_d -> inf')
    # O: finite R||C, R = Z0*B/3 (series expansion of tanh(s)/s at s->0)
    R = Z0 * B / 3.0
    return dict(Z0_inf=False, Rp=Rt + R, R_low=R,
                note='finite R||C at low w')
