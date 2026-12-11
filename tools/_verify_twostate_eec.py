# -*- coding: utf-8 -*-
"""临时核实：TwoState 参数 -> 传统 EEC 闭式映射是否正确。
关键：derived() 返回的 A/B/D/T 是无量纲量，书里闭式要的是有量纲量。
验证方法：用闭式算出的 R/C/L 重建阻抗，看能否还原 TwoState 曲线。"""
import json
import sys
sys.path.insert(0, 'panel')
sys.path.insert(0, 'tools')
import numpy as np
from two_state_probe import TwoState, fit_two_state


def load(path, key):
    d = json.load(open(path, encoding='utf-8'))
    r = d['results'][key]
    f = np.asarray(r['f'], float)
    z = np.array(r['z'], float) + 1j * np.array(r['zi'], float)
    o = np.argsort(f)
    return f[o], z[o]


for path, key in [(r'panel/workspace/state.json', 'MoO3-环氧化-1V'),
                  (r'D:/LS拟合绿色版/data/workspace/state.json', 'AZ31-4Li_100')]:
    try:
        f, z = load(path, key)
    except Exception as e:
        print('SKIP', key, e)
        continue
    res = fit_two_state(f, z, n_starts=16, seed=7)
    m = TwoState(f, z)
    Rs, Rt, Cp, Ap, Bp, Dp, Tp = m.unpack(res['q'])
    w0 = m.w0
    # 无量纲 -> 有量纲（two_state_probe.py line 16-18）
    A = Ap * w0**2 / Rt
    B = Bp * w0 / Rt
    D = Dp * w0**2
    T = Tp * w0
    Cdl = Cp / (Rt * w0)
    w = 2 * np.pi * f
    print('===', key, '===')
    print('f_ref=%.3f Hz  w0=%.3f  Rs=%.4f  Rt=%.4f  Cdl=%.4g F'
          % (m.f_ref, w0, Rs, Rt, Cdl))
    print('有量纲 A=%.4g B=%.4g D=%.4g T=%.4g' % (A, B, D, T))
    print('|A|T=%.4g  |B|D=%.4g  -> %s'
          % (abs(A)*T, abs(B)*D,
             'IVa(|A|T>|B|D)' if abs(A)*T > abs(B)*D else 'IVb(|B|D>|A|T)'))
    print('ratio T^2/4D=%.4g' % (T*T/(4*D)))

    den = abs(B)*D - abs(A)*T
    if den > 0 and T - Rt*abs(B) > 0:
        print('--- 书的闭式 (p.72) ---')
        Cc = 1.0/(Rt*Rt*abs(B))
        Rc = Rt*Rt*abs(B)/(T - Rt*abs(B))
        L = Rt*Rt*B*B/den
        RL = Rt*Rt*A*B/den
        wc = np.sqrt(den/abs(B))
        print('C=%.4g F  Rc=%.4g ohm  L=%.4g H  RL=%.4g ohm  fc=%.4g Hz'
              % (Cc, Rc, L, RL, wc/(2*np.pi)))
        Zpar = 1.0/(1j*w*Cc + 1.0/Rc)
        Zbranch = RL + 1j*w*L + Zpar
        Y = 1.0/Rt + 1.0/Zbranch + 1j*w*Cdl
        Z_recon = Rs + 1.0/Y
        rel = np.abs(Z_recon - res['zmodel'])/np.maximum(np.abs(z), 1e-9)
        print('  重建相对误差: 中位=%.4g 最大=%.4g' % (np.median(rel), np.max(rel)))

        print('--- 严格系数匹配（自行推导，L 为自由尺度）---')
        print('  匹配条件 Rc*C = B/A = %.6g s' % (B/A))
        print('  书闭式给  Rc*C = %.6g s  <-- 与匹配条件差 %.1f 倍'
              % (Rc*Cc, (B/A)/(Rc*Cc)))
        print('  匹配要求 RL/L = T - A/B = %.6g' % (T - A/B))
        print('  书闭式给  RL/L = A/B = %.6g  <-- 符号/数值均不符'
              % (A/B))
        # 自行匹配: x=RcC=B/A; RL=L(T-A/B); Rc=L[D*B/A - T + A/B]
        x = B/A
        for Ltest in (1.0, 10.0, 100.0):
            RL2 = Ltest*(T - A/B)
            Rc2 = Ltest*(D*B/A - T + A/B)
            C2 = x/Rc2
            if min(RL2, Rc2, C2) <= 0:
                print('  L=%.1f: 非正元件 RL=%.4g Rc=%.4g C=%.4g'
                      % (Ltest, RL2, Rc2, C2))
                continue
            Zp2 = 1.0/(1j*w*C2 + 1.0/Rc2)
            Zb2 = RL2 + 1j*w*Ltest + Zp2
            Y2 = 1.0/Rt + 1.0/Zb2 + 1j*w*Cdl
            Zr2 = Rs + 1.0/Y2
            rel2 = np.abs(Zr2 - res['zmodel'])/np.maximum(np.abs(z), 1e-9)
            print('  L=%.1f: RL=%.4g Rc=%.4g C=%.4g  重建误差中位=%.3g 最大=%.3g'
                  % (Ltest, RL2, Rc2, C2, np.median(rel2), np.max(rel2)))
    else:
        print('IVb 闭式不适用（den<=0 或 T-Rt|B|<=0）')
    print()
