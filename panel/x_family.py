# -*- coding: utf-8 -*-
"""X 族：沿用 V 族 K=1..4 ZARC 弧骨架，只把一个扩散元件嵌入其中。

规范顺序（2026-12-14 P1）：普通 ZARC 弧在前，特殊弧在最后。
  X-PALL  Rs + (R1|Q1) + ... + (R(K-1)|Q(K-1)) + [(RK|QK)|Wx]
  X-QSER  Rs + (R1|Q1) + ... + (R(K-1)|Q(K-1)) + [RK|(QK+Wx)]
  X-RSER  Rs + (R1|Q1) + ... + (R(K-1)|Q(K-1)) + [(RK+Wx)|QK]

移动的是**整个特殊弧块**，PALL/QSER/RSER 内部连接与阻抗公式均不变；
串联顺序交换只改变绘图与参数编号，不改变复阻抗。

每个 X 模型只有一个扩散耦合弧（编号 K），其余 K-1 个弧是普通 ZARC。
K 的定义与 V 一致（弧的总数），扩散类型 W/Ws/Wo 与生产元件同式。

口径红线：
  * 特殊弧的 τ_form=(RK·QK)^(1/nK) **不是**标准 ZARC 时间常数，只能作形式
    对照；因此 X 的特殊弧不套 V 族的 τ 先验窗口，也不进弧间 τ 间距硬门。
  * 普通弧（编号 1..K-1）仍用 V 同款 τ=(RQ)^(1/n) 窗口与诊断。
  * 历史结果按旧编号（特殊弧=1）保存，不得直接套新编号；旧 spec 与参数映射
    留在模型元数据 `legacy` 里供兼容读取。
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


def _special_arc_block(topology, diff):
    """只返回特殊弧块（无前置 Rs），内部连接即三种拓扑定义。"""
    return {
        'PALL': f'((R|Q)|{diff})',
        'QSER': f'(R|(Q+{diff}))',
        'RSER': f'((R+{diff})|Q)',
    }[topology]


def x_spec(topology, K, diff):
    """生成规范电路串：普通弧在前，特殊弧在最后。"""
    if topology not in TOPOLOGIES:
        raise ValueError(f'未知 X 拓扑：{topology}')
    if diff not in DIFFS:
        raise ValueError(f'未知扩散类型：{diff}')
    K = int(K)
    if not (K_MIN <= K <= K_MAX):
        raise ValueError(f'K 超出 X 族范围 {K_MIN}..{K_MAX}: {K}')
    ordinary = ' + (R|Q)' * (K - 1)
    return 'R' + ordinary + ' + ' + _special_arc_block(topology, diff)


def legacy_x_spec(topology, K, diff):
    """旧电路串：特殊弧在第一位。仅用于历史结果兼容，不作生产注册。"""
    if topology not in TOPOLOGIES or diff not in DIFFS:
        raise ValueError(f'未知 X 拓扑/扩散：{topology}/{diff}')
    K = int(K)
    return ('R + ' + _special_arc_block(topology, diff)
            + ' + (R|Q)' * (K - 1))


def legacy_param_map(legacy_names, new_names, K):
    """旧编号 → 新编号的参数名映射（旧结果规范化时用）。

    方向约定：键是旧记录的参数名，值是规范（新）参数名。消费端
    （fit_engine.legacy_result_meta、export_data._canonical_params）按
    `mapped[mapping.get(k, k)] = v` 使用，即「旧名 → 规范名」。
    旧特殊弧 1 → 新 K；旧普通弧 i → 新 i-1。

    build_circuit 对扩散元件**独立编号**（始终 sigma1/Rws1/…），不跟随弧号，
    所以扩散参数不参与弧号重映射，只保持原名。
    """
    K = int(K)
    new_set = set(str(x) for x in (new_names or ()))
    diff_bases = ('sigma', 'Rws', 'Rwo', 'taus', 'taud', 'Rw', 'Aw')
    out = {}
    for nm in legacy_names:
        nm = str(nm)
        m = re.fullmatch(r'(.*?)(\d+)$', nm)
        if not m:                       # Rs 等无编号参数原样保留
            out[nm] = nm
            continue
        base, i = m.group(1), int(m.group(2))
        if base in diff_bases:
            out[nm] = nm                # 扩散参数独立编号，不跟弧号走
            continue
        j = K if i == 1 else i - 1      # 旧 1（特殊弧）→ 新 K；旧 i → 新 i-1
        out[nm] = f'{base}{j}'
    return {k: v for k, v in out.items() if v in new_set}


def diffusion_param_suffix(names):
    """从 param_names 找扩散元件的编号（build_circuit 通常给 1）。"""
    for nm in names or ():
        m = re.fullmatch(r'(?:sigma|Rws|Rwo|taus|taud|Rw|Aw)(\d+)', str(nm))
        if m:
            return int(m.group(1))
    return 1


def normal_arc_numbers(md, special_arc=None):
    """普通弧编号 1..K-1；按 param_names 判定，不猜位置。"""
    pn = list((md or {}).get('param_names') or [])
    sp = int(special_arc or (md or {}).get('special_arc') or 0)
    nums = []
    for nm in pn:
        m = re.fullmatch(r'R(\d+)', str(nm))
        if m:
            i = int(m.group(1))
            if i != sp and f'Q{i}' in pn and f'n{i}' in pn:
                nums.append(i)
    return sorted(set(nums))


def _x_bounds(static_lo, static_hi, param_names, special_arc):
    """数据相关边界：普通弧套 V 同款 τ 窗口，特殊弧只收 R / Rs 的动态范围。

    特殊弧的 QK 不按 (RK·QK)^(1/nK) 收窄——那不是本拓扑的物理时间常数；
    仍保留 ls_topo 的静态边界 + 后面的贴边 / 标准误 / 相关诊断。
    """
    lo0, hi0 = list(static_lo), list(static_hi)
    pn = list(param_names)
    sp = int(special_arc)
    q_idx = [i for i, nm in enumerate(pn)
             if re.fullmatch(r'Q\d+', str(nm)) and int(str(nm)[1:]) != sp]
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
                old_spec = legacy_x_spec(topology, K, diff)
                desc = (f'X {topology} · K={K} · {DIFF_DESC[diff]}；'
                        f'{TOPO_DESC[topology]}；仅第 {K} 弧含扩散，'
                        f'其余 {K-1} 弧普通 ZARC')
                md = build_circuit(spec, desc)
                md['circuit'] = spec
                md['spec'] = spec
                md['family'] = 'X'
                md['K'] = int(K)
                md['topology'] = topology
                md['diffusion'] = diff
                md['with_L'] = False
                md['special_arc'] = int(K)
                md['normal_arcs'] = normal_arc_numbers(md, K)
                md['tau_note'] = (f'X 特殊弧 τ_form=(R{K}·Q{K})^(1/n{K}) 仅形式对照，'
                                  '不是标准 ZARC 时间常数；不进 τ 间距硬门')
                old_names = list(build_circuit(old_spec).get('param_names') or [])
                md['legacy'] = dict(circuit=old_spec,
                                    param_names=old_names,
                                    param_map=legacy_param_map(
                                        old_names, md['param_names'], K))
                md['bounds'] = _x_bounds(md['bounds'][0], md['bounds'][1],
                                         md['param_names'], K)
                models[nm] = md
                made.append(nm)
    return made


def x_feature_diag(model, p, w, md=None):
    """X 特殊弧的拓扑专属特征频率诊断（只告警，不硬剔）。

    τ_form 是形式量；扩散特征频率按类型取：
      W  → |σ/√(jω)| = R_sp 的交越频率 (σ/R_sp)²/(2π)
      Ws/Wo → 1/(2π τ)
    两者相差 <1 dec 时标「频率重叠」——此时无法把特殊弧与扩散的
    贡献分开，属于可辨识性告警，不是机理结论。
    """
    md = md or {}
    topo = str(md.get('topology') or '')
    diff = str(md.get('diffusion') or '')
    sp = int(md.get('special_arc') or md.get('K') or 1)
    out = dict(topology=topo, diffusion=diff, special_arc=sp,
               formal_tau=None, f_formal=None, f_diff=None,
               overlap_dec=None, note='')
    p = p or {}
    try:
        R = float(p.get(f'R{sp}'))
        Q = float(p.get(f'Q{sp}'))
        n = float(p.get(f'n{sp}'))
        if R > 0 and Q > 0 and 0 < n <= 1:
            tau = (R * Q) ** (1.0 / n)
            if np.isfinite(tau) and tau > 0:
                out['formal_tau'] = float(tau)
                out['f_formal'] = float(1.0 / (2.0 * np.pi * tau))
    except (TypeError, ValueError, OverflowError):
        pass
    f_x = None
    try:
        ds = diffusion_param_suffix(list((md.get('param_names') or []) or p.keys()))
        if diff == 'W':
            sig = float(p.get(f'sigma{ds}'))
            R = float(p.get(f'R{sp}'))
            if sig > 0 and R > 0:
                f_x = (sig / R) ** 2 / (2.0 * np.pi)
        else:
            key = f'taus{ds}' if diff == 'Ws' else f'taud{ds}'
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
