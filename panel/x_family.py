# -*- coding: utf-8 -*-
"""X 族：沿用 V 族 K=1..4 ZARC 弧骨架，只把一个扩散元件嵌入其中。

与 V 的区别**只有连接拓扑**：
  X-PALL  Rs + [(R1|Q1)|Wx] + (R2|Q2) + ... + (RK|QK)
  X-QSER  Rs + [R1|(Q1+Wx)] + (R2|Q2) + ... + (RK|QK)
  X-RSER  Rs + [(R1+Wx)|Q1] + (R2|Q2) + ... + (RK|QK)

每个 X 模型只有一个扩散耦合弧（内部固定为第 1 弧），其余 K-1 个弧是普通
ZARC。K 的定义与 V 一致（弧的总数），扩散类型 W/Ws/Wo 与生产元件同式。

口径红线：
  * 特殊弧的 τ_form=(R1·Q1)^(1/n1) **不是**标准 ZARC 时间常数，只能作形式
    对照；因此 X 的特殊弧不套 V 族的 τ 先验窗口，也不进弧间 τ 间距硬门。
  * 普通弧（编号 >=2）仍用 V 同款 τ=(RQ)^(1/n) 窗口与诊断。
  * 本模块只负责电路串、注册元数据和边界；决策/诊断的 X 分支在 fit_engine。
"""
from __future__ import annotations

import re

import numpy as np

K_MIN, K_MAX = 1, 4
TOPOLOGIES = ('PALL', 'QSER', 'RSER')
DIFFS = ('W', 'Ws', 'Wo')

TOPO_DESC = {
    'PALL': '扩散并联跨接整个弧：R + ((R|Q)|Wx)',
    'QSER': 'Q 与扩散串联后并入弧：R + (R|(Q+Wx))',
    'RSER': '扩散与电阻串联后并入弧：R + ((R+Wx)|Q)',
}
DIFF_DESC = {
    'W': '半无限 W（σ/√(jω)，无特征频率）',
    'Ws': '有限长透射 Ws（tanh，有 τ）',
    'Wo': '有限长阻挡 Wo（coth，有 τ）',
}


def x_name(topology, K, diff):
    """X-PALL-K2-ZARC-Ws 这类规范名。"""
    return f'X-{topology}-K{int(K)}-ZARC-{diff}'


def x_spec(topology, K, diff):
    """生成电路串；特殊弧固定在第一弧，后面串 K-1 个普通 ZARC。"""
    if topology not in TOPOLOGIES:
        raise ValueError(f'未知 X 拓扑：{topology}')
    if diff not in DIFFS:
        raise ValueError(f'未知扩散类型：{diff}')
    K = int(K)
    if not (K_MIN <= K <= K_MAX):
        raise ValueError(f'K 超出 X 族范围 {K_MIN}..{K_MAX}: {K}')
    special = {
        'PALL': f'R + ((R|Q)|{diff})',
        'QSER': f'R + (R|(Q+{diff}))',
        'RSER': f'R + ((R+{diff})|Q)',
    }[topology]
    return special + ' + (R|Q)' * (K - 1)


def normal_arc_numbers(md):
    """特殊弧固定 1 号；普通弧返回 [2..K]。按 param_names 判定，不猜编号。"""
    pn = list((md or {}).get('param_names') or [])
    nums = []
    for nm in pn:
        m = re.fullmatch(r'R(\d+)', str(nm))
        if m:
            i = int(m.group(1))
            if i >= 2 and f'Q{i}' in pn and f'n{i}' in pn:
                nums.append(i)
    return sorted(set(nums))


def _x_bounds(static_lo, static_hi, param_names):
    """数据相关边界：普通弧套 V 同款 τ 窗口，特殊弧只收 R / Rs 的动态范围。

    特殊弧的 Q1 不按 (R1·Q1)^(1/n1) 收窄——那不是本拓扑的物理时间常数；
    仍保留 ls_topo 的静态边界 + 后面的贴边 / 标准误 / 相关诊断。
    """
    lo0, hi0 = list(static_lo), list(static_hi)
    pn = list(param_names)
    q_idx = [i for i, nm in enumerate(pn)
             if re.fullmatch(r'Q([2-9]|\d{2,})', str(nm))]
    r_idx = [i for i, nm in enumerate(pn) if re.fullmatch(r'R\d+', str(nm))]
    rs_idx = pn.index('Rs') if 'Rs' in pn else None

    def _bounds(w, z, _lo=lo0, _hi=hi0, _qi=q_idx, _ri=r_idx, _rs=rs_idx):
        lo, hi = list(_lo), list(_hi)
        w = np.asarray(w, float)
        w_min = max(float(np.min(w)), 1e-12)
        w_max = float(np.max(w))
        zmax = max(float(np.max(np.abs(z))), 1e-9)
        r_max = 10.0 * zmax
        r_min = 0.01 * zmax          # 与 V 族同口径（0.1%·max|Z|）
        tau_lo, tau_hi = 1.0 / w_max / 10.0, 10.0 / w_min
        for i in _qi:                # 只约束普通弧的 Q
            lo[i] = max(lo[i], tau_lo ** 0.3 / r_max)
            hi[i] = min(hi[i], tau_hi / r_min)
        for i in _ri:                # R1..RK 都别退化成短路/开路
            lo[i] = max(lo[i], r_min)
            hi[i] = min(hi[i], r_max)
        if _rs is not None:
            lo[_rs] = max(lo[_rs], 0.3 * float(np.min(np.real(z))))
            hi[_rs] = min(hi[_rs], r_max)
        return (lo, hi)

    return _bounds


def register_x(models, build_circuit):
    """把 36 个 X 模型写进 MODELS；返回模型名列表（顺序固定）。"""
    made = []
    for topology in TOPOLOGIES:
        for K in range(K_MIN, K_MAX + 1):
            for diff in DIFFS:
                nm = x_name(topology, K, diff)
                spec = x_spec(topology, K, diff)
                desc = (f'X {topology} · K={K} · {DIFF_DESC[diff]}；'
                        f'{TOPO_DESC[topology]}；仅第 1 弧含扩散，其余 {K-1} 弧普通 ZARC')
                md = build_circuit(spec, desc)
                md['circuit'] = spec
                md['spec'] = spec
                md['family'] = 'X'
                md['K'] = int(K)
                md['topology'] = topology
                md['diffusion'] = diff
                md['with_L'] = False
                md['special_arc'] = 1
                md['normal_arcs'] = normal_arc_numbers(md)
                md['tau_note'] = ('X 特殊弧 τ_form=(R1·Q1)^(1/n1) 仅形式对照，'
                                  '不是标准 ZARC 时间常数；不进 τ 间距硬门')
                md['bounds'] = _x_bounds(md['bounds'][0], md['bounds'][1],
                                         md['param_names'])
                models[nm] = md
                made.append(nm)
    return made


def x_feature_diag(model, p, w, md=None):
    """X 特殊弧的拓扑专属特征频率诊断（只告警，不硬剔）。

    τ_form 是形式量；扩散特征频率按类型取：
      W  → |σ/√(jω)| = R1 的交越频率 (σ/R1)²/(2π)
      Ws/Wo → 1/(2π τ)
    两者相差 <1 dec 时标「频率重叠」——此时无法把特殊弧与扩散的
    贡献分开，属于可辨识性告警，不是机理结论。
    """
    md = md or {}
    topo = str(md.get('topology') or '')
    diff = str(md.get('diffusion') or '')
    out = dict(topology=topo, diffusion=diff, formal_tau=None,
               f_formal=None, f_diff=None, overlap_dec=None, note='')
    p = p or {}
    try:
        R = float(p.get('R1'))
        Q = float(p.get('Q1'))
        n = float(p.get('n1'))
        if R > 0 and Q > 0 and 0 < n <= 1:
            tau = (R * Q) ** (1.0 / n)
            if np.isfinite(tau) and tau > 0:
                out['formal_tau'] = float(tau)
                out['f_formal'] = float(1.0 / (2.0 * np.pi * tau))
    except (TypeError, ValueError, OverflowError):
        pass
    f_x = None
    try:
        if diff == 'W':
            sig = float(p.get('sigma1'))
            R = float(p.get('R1'))
            if sig > 0 and R > 0:
                f_x = (sig / R) ** 2 / (2.0 * np.pi)
        else:
            key = 'taus1' if diff == 'Ws' else 'taud1'
            tau_d = float(p.get(key))
            if tau_d > 0:
                f_x = 1.0 / (2.0 * np.pi * tau_d)
    except (TypeError, ValueError, OverflowError):
        f_x = None
    if f_x is not None and np.isfinite(f_x) and f_x > 0:
        out['f_diff'] = float(f_x)
    if out['f_formal'] and out['f_diff']:
        dec = abs(float(np.log10(out['f_formal'] / out['f_diff'])))
        out['overlap_dec'] = float(dec)
        if dec < 1.0:
            out['note'] = ('X 特殊弧形式峰与扩散特征频率相差 %.2f dec（<1，重叠）；'
                           '形式 τ 非物理 ZARC 时间常数，仅作可辨识性告警' % dec)
        else:
            out['note'] = ('X 特殊弧形式峰与扩散特征频率相差 %.2f dec；'
                           '形式 τ 非物理 ZARC 时间常数' % dec)
    else:
        out['note'] = 'X 特殊弧：τ_form 非物理 ZARC 时间常数；扩散特征频率不可用'
    if topo:
        out['note'] = TOPO_DESC.get(topo, topo) + '；' + out['note']
    return out
