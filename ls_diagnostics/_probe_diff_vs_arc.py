# -*- coding: utf-8 -*-
"""扩散 vs 多一个慢弧：低频能否分辨？

理论（bm_diff.py 低频极限）：
  W  (半无限, A/sqrt(jw))    → 相位恒定 -45°，|Z| 发散
  Ws (透射, tanh(s)/s)       → 低频 → R_W 纯电阻平台（与慢弧同构！）
  Wo (阻挡, coth(s)/s)       → 低频 → 1/(jw C) 电容，虚部发散
  K 弧 (R||CPE)              → 低频 → R 纯电阻平台

所以 Ws vs 慢弧在低频极限形状相同，只有过渡段（指数 0.5 vs n）能区分，
需要转折频率落在窗内；W/Wo vs 弧形状不同，理论上好分。

实验：合成谱真值分别 Ws / W / Wo / K3慢弧，跑 LS 候选池看 chosen；
再做频率窗口扫描（截低频）看判别稳定性。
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


def z_ws(w, Rw, tau):
    s = np.sqrt(1j * w * tau)
    out = np.empty_like(s)
    sm = np.abs(s) < 1e-3
    lg = np.abs(s) > 30
    mid = ~(sm | lg)
    out[sm] = 1 - s[sm]**2/3 + 2*s[sm]**4/15
    e = np.exp(-2*s[mid])
    out[mid] = (1-e)/(1+e)/s[mid]
    out[lg] = 1/s[lg]
    return Rw * out


def z_wo(w, Rw, tau):
    s = np.sqrt(1j * w * tau)
    out = np.empty_like(s)
    sm = np.abs(s) < 1e-4
    ss = np.where(sm, 1.0, s)
    with np.errstate(over='ignore'):
        out = (1/np.tanh(ss))/ss
    if np.any(sm):
        out = np.where(sm, 1/np.where(sm, s, 1.0)**2 + 1/3, out)
    return Rw * out


def make(kind, tau, seed, noise=0.003):
    """基谱 K2（两弧），低频加一种额外过程，总电阻口径一致。"""
    rng = np.random.default_rng(seed)
    w = 2*np.pi*F
    Rs = 10.0
    Z = np.full(len(F), Rs, complex)
    for R, tau_a, n in [(20.0, 0.02, 0.85), (8.0, 0.5, 0.85)]:
        Q = tau_a**n / R
        Z = Z + R/(1+(1j*w*R*Q)**n)
    Rw = 6.0
    if kind == 'Ws':
        Z = Z + z_ws(w, Rw, tau)
    elif kind == 'Wo':
        Z = Z + z_wo(w, Rw, tau)
    elif kind == 'W':
        # 半无限：A 取使 f=1Hz 处 |Z|≈Rw 的量级
        A = Rw / np.sqrt(2*np.pi*1.0)
        Z = Z + A/np.sqrt(1j*w)
    elif kind == 'K3':
        n = 0.85
        Z = Z + Rw/(1+(1j*w*Rw*(tau**n/Rw))**n)
    Z = Z*(1+noise*rng.standard_normal(len(F))) \
        + 1j*noise*np.abs(Z)*rng.standard_normal(len(F))
    return F, Z


def low_phase(f, z, nlow=5):
    """扣 Rs 后最低频 n 点的 |Im/Re|（W→1, Ws/弧→0, Wo→大）。"""
    Rs = float(np.min(z.real))
    zz = z - Rs
    return np.abs(zz.imag[:nlow]/np.maximum(zz.real[:nlow], 1e-9))


print('%-6s %-7s %-9s %-22s %-14s %s'
      % ('truth', 'tau', 'fc(Hz)', 'chosen', 'low tan|phi|', 'note'))
for kind in ('Ws', 'W', 'Wo', 'K3'):
    for tau in (1.0, 10.0, 100.0):
        f, z = make(kind, tau, 101)
        r = FE.fit_spectrum(f, z.real, z.imag, models=MODELS,
                            n_starts=12, auto=True)
        ph = low_phase(f, z)
        print('%-6s %-7g %-9.4g %-22s %-14s %s'
              % (kind, tau, 1/(2*np.pi*tau), r['chosen'] or 'None',
                 np.array2string(ph[:3], precision=2),
                 r['dec'].get('reason', '')[:50]))
