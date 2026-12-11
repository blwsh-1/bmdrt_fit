# -*- coding: utf-8 -*-
"""决定性验证：把 DRT 峰位作为 tau 外部约束，K3 能否过 rel_se 硬门？

做法（内存 monkey-patch，不改文件）：把 V-K3-ZARC 的 Q_i bounds 收窄到
DRT 主峰 (tau_i, R_i) 推算的 Q_i = tau_i^0.85 / R_i 附近 ±width dec，
并用 DRT 峰表生成初值。对比无约束与有约束时 K3 的 rwp_w / max_corr /
rel_se 硬门。若约束后 K3 能过门并胜出 → 值得接；否则 ROI 低。
"""
import sys
import numpy as np

ROOT = 'D:/bmdrt_fit'
sys.path[:0] = [ROOT, ROOT + '/panel', ROOT + '/ls_diagnostics']
import fit_engine as FE

F = np.logspace(-2, 5, 61)
MODEL = 'V-K3-ZARC'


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


def patch_bounds(width_dec):
    """把 Q_i 的上下界收窄到 DRT 峰位推算值附近，返回 restore 函数。"""
    orig = FE.MODELS[MODEL]['bounds']

    def wrapped(w, z, _orig=orig, _wd=width_dec):
        lo, hi = _orig(w, z)
        # 用 DRT 峰表重算（每次调用都重算代价高，但 fit_one 只调一次）
        pk = FE._drt_peaks(w / (2 * np.pi), z)
        if pk:
            sel = sorted(pk, key=lambda p: -p[1])[:3]
            sel.sort(key=lambda p: p[0])
            for i, (tau, R) in enumerate(sel):
                q_idx = 2 + 3 * i          # Rs,R1,Q1,n1,R2,Q2,n2,...
                qc = tau ** 0.85 / max(R, 1e-9)
                lo[q_idx] = max(lo[q_idx], qc / 10 ** _wd)
                hi[q_idx] = min(hi[q_idx], qc * 10 ** _wd)
        return lo, hi

    FE.MODELS[MODEL]['bounds'] = wrapped

    def restore():
        FE.MODELS[MODEL]['bounds'] = orig
    return restore


def fit_k3(f, z, constrained=None):
    restore = patch_bounds(constrained) if constrained is not None else None
    try:
        pk = FE._drt_peaks(f, z)
        p0 = FE._drt_p0(MODEL, f, z, pk) if pk else None
        return FE.fit_one(2 * np.pi * f, z, MODEL, n_starts=12, seed=7,
                          p0_extra=[p0] if p0 is not None else None)
    finally:
        if restore:
            restore()


CASES = [(3, 0.70, 303), (3, 0.85, 202), (3, 1.00, 303), (3, 1.50, 101)]

for K, sp, seed in CASES:
    f, z, taus = make(K, sp, seed)
    print('\n=== K3 sp=%.2f seed=%d true=%s ===' % (sp, seed, np.round(taus, 4)))
    for wd in (None, 0.6, 0.3):
        r = fit_k3(f, z, wd)
        tag = 'no constraint' if wd is None else 'tau constrained +/-%.1f dec' % wd
        # 从 hard gate 里摘 rel_se 信息
        pn = FE.MODELS[MODEL]['param_names']
        se = r.get('rel_se') or {}
        bad = [(k, round(float(v), 2)) for k, v in se.items()
               if np.isfinite(float(v)) and float(v) > 0.5]
        # 硬门：电阻 rel_se>0.5
        rbad = [(k, v) for k, v in bad if k.startswith('R')]
        print('  %-30s rmse=%-8.5f max_corr=%-7.4f R_rel_se>0.5=%s  all_bad=%s'
              % (tag, r['rmse'], r['max_corr'], rbad[:6] if rbad else '-',
                 bad[:6] if bad else '-'))
