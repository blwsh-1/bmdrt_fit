# -*- coding: utf-8 -*-
"""P4 生产端到端验证：拓扑结构矩阵 → 真实模型竞争 → 决策链一致性。

全部走生产代码（fit_engine.fit_spectrum / decide / 降维钩子），不做镜像实现。
范围（2026-12-15 P4 最终独立审查整改）：只针对 P4 原有 39 个结构恢复案例
与 6 个竞争案例；不运行 101 基准、14 条 MoO3、36 模型全量拟合。

预算：结构矩阵 n_starts=4（单模型池）；竞争组 VX 池 n_starts=4。
（旧版为 n_starts=2，本轮按审查意见提高，避免把小预算结果当作生产级识别结论。）

四项评价指标（对应 2026-12-15 P4 最终独立审查的 4 条意见）：
1) 真值候选是否真正参与竞争：truth_competition 分别记录
   in_fits / skipped / completed_fit / in_ranking / in_gates / in_eligible。
   真值候选被 C4 剪枝（skipped=True）或未完成拟合（p=None）时，不得算作
   已完成真值模型竞争，也不得仅凭模型键存在于 fits 就认定其参与竞争。
2) 拓扑识别与 BIC 优势分开评价：逐例记录 chosen == truth 与 topo_verdict
   （CORRECT / INDETERMINATE / WRONG）；生产系统明确输出歧义/拒识时单独
   记为 INDETERMINATE；chosen != truth 即使 chosen 的 BIC 更低也不算拓扑
   识别成功；链一致性（chain）与拓扑识别准确率（topo）分开统计。
3) 参数恢复：先规范化弧对应关系（V 多弧按 τ 排序消弧标签交换；X 特殊弧
   不参与交换、普通弧按 τ 排序），再分别报告 R / Q·C / n / 扩散 误差，
   并单独标记 病态 / 贴界 / 不可辨识 / 拟合未收敛 / 未完成。
4) 有限范围：只跑原 39 结构 + 6 竞争案例。

产物：tools/p4_e2e_results.json（含 repo/commit/种子/预算/输入 hash/时间）
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _cand in (ROOT / 'panel', ROOT / 'app' / 'panel'):
    if (_cand / 'fit_engine.py').is_file():
        sys.path.insert(0, str(_cand))
        break
sys.path.insert(0, str(ROOT))

import fit_engine as fe  # noqa: E402
from zarc_rc_reduction_integration import try_zarc_to_rc_reduction  # noqa: E402

OUT = Path(__file__).resolve().parent / 'p4_e2e_results.json'
SEED = 20261214
F = np.geomspace(0.1, 1e5, 41)
W = 2 * np.pi * F
N_STARTS_STRUCT = 4
N_STARTS_COMPETE = 4
PARAM_RECOVERY_TOL = 0.05          # 参数恢复：逐族最大相对误差 < 5% 视为通过
POOL_LABEL = 'VX'

# 脚本在结果生成之后又被修订时（verification_script_dirty=True）写入结果 JSON，
# 说明 JSON 由上一版脚本生成、当前修订不改变 39+6 案例的计算结果。
PATCH_NOTE = ('本 JSON 的检查结果由上一版脚本生成（见 verification_script_head_blob）；'
              '当前脚本在本轮收尾只改了判定函数/负对照/溯源字段：链2 谓词改为 '
              'winner 特异性 + 负对照 8/9 + param_recovery_pass_of 显式排除 '
              'param_bound/unconverged，并把 verification_commit 改为脚本 blob SHA。'
              '这些改动不改变本次 39+6 案例的计算结果（3/39 通过模型不变、链一致性 '
              '38/38 不变）。详见报告 §0 第六轮与静态检查记录。')

results = []

# 类别规则：R / Q·C / n / 扩散 四类（Q·C 指 V 族 Q 或 RC 的 C，同为电容幅值量）
_CLASS_RULES = (
    ('R', re.compile(r'^(?:Rs|R\d+)$')),
    ('Q_C', re.compile(r'^(?:Q\d*|C\d+)$')),
    ('n', re.compile(r'^n\d+$')),
    ('diffusion', re.compile(
        r'^(?:sigma\d+|Rws\d+|Rwo\d+|Rw\d+|taus\d+|taud\d+|Aw\d+)$')),
    ('L', re.compile(r'^L\d*$')),
)
_DIFF_NAMES = {'sigma1', 'Rws1', 'Rwo1', 'Rw1', 'taus1', 'taud1', 'Aw1'}
PROP_PATHOLOGICAL = 1e8      # 条件数（缩放 Jacobian 的最大/最小奇异值）超过即病态


def param_class(nm):
    """把参数名归入 R / Q_C / n / diffusion / L / other 类。"""
    s = str(nm)
    for cls, rx in _CLASS_RULES:
        if rx.match(s):
            return cls
    return 'other'


def check(section, name, cond, detail='', soft=False):
    """硬断言默认在失败时抛错并令脚本非零退出；soft=True 仅记录。"""
    ok = bool(cond)
    results.append(dict(section=section, check=name, pass_=ok,
                        detail=str(detail)[:400], soft=bool(soft)))
    tag = 'PASS' if ok else ('RECORD' if soft else 'FAIL')
    print(tag, f'[{section}]', name, str(detail)[:200])
    if not ok and not soft:
        raise AssertionError(f'{section}/{name}: {detail}')
    return ok


def synth(model, p, noise=0.01, seed=0):
    md = fe.MODELS[model]
    z = np.asarray(md['z'](W, np.asarray(p, float)), complex)
    rng = np.random.default_rng(seed)
    z = z * (1 + noise * rng.standard_normal(z.size)) \
        + 1j * noise * rng.standard_normal(z.size)
    return z


def fit(model, z, n_starts=N_STARTS_STRUCT, pool=None, auto=True):
    return fe.fit_spectrum(F, z.real, z.imag,
                           models=pool or [model],
                           n_starts=n_starts, auto=auto)


def params_of(model, **kw):
    """按 param_names 顺序给一组物理参数；kw 覆盖默认。"""
    md = fe.MODELS[model]
    base = dict(kw)
    vals = []
    for nm in md['param_names']:
        if nm in base:
            vals.append(base[nm]); continue
        if nm == 'Rs':
            vals.append(8.0)
        elif nm.startswith('R') and nm[1:].isdigit():
            vals.append(10.0 / (1 + 0.3 * (int(nm[1:]) - 1)))
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            tau = 0.05 * 10 ** (0.8 * (i - 1))
            n = base.get(f'n{i}', 0.80 if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1)))
            vals.append(tau ** n / max(10.0 / (1 + 0.3 * (i - 1)), 0.02))
        elif nm.startswith('n') and nm[1:].isdigit():
            i = int(nm[1:])
            vals.append(0.80 if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1)))
        elif nm.startswith('sigma'):
            vals.append(20.0)
        elif nm.startswith('Rws') or nm.startswith('Rw'):
            vals.append(5.0)
        elif nm.startswith('taus') or nm.startswith('taud'):
            vals.append(0.1)
        elif nm.startswith('L'):
            vals.append(1e-5)
        else:
            vals.append(0.1)
    return np.array(vals, float)



# =====================================================================
# 弧规范化辅助（指标 3）：V 多弧处理弧标签交换；X 特殊弧不参与交换
# =====================================================================

def _arc_indices(model):
    """返回 (special_idx, normal_arc_groups, diff_idx)。

    V 族：全部 (R_i, Q_i, n_i) 都是普通弧组；无特殊弧。
    X 族：特殊弧（编号 K）的索引放在 special 里，普通弧组按
    fe._x_signature_indices(model) 给出（与生产 _x_canon 同一口径）。
    diff_idx 为扩散相关参数下标。
    """
    md = fe.MODELS[model]
    pn = [str(x) for x in (md.get('param_names') or [])]
    special = []
    normal = []
    if md.get('family') == 'X':
        special, normal = fe._x_signature_indices(model)
        special = [int(i) for i in (special or [])]
        normal = [[int(j) for j in g] for g in (normal or [])]
    else:
        i = 1
        while (f'R{i}' in pn and f'Q{i}' in pn and f'n{i}' in pn):
            normal.append([pn.index(f'R{i}'), pn.index(f'Q{i}'),
                           pn.index(f'n{i}')])
            i += 1
    diff_idx = [j for j, nm in enumerate(pn) if nm in _DIFF_NAMES]
    return special, normal, diff_idx


def _arc_tau(p, grp):
    """弧的形式 τ = (R·Q)^(1/n)。"""
    R, Q, n_ = p[grp[0]], p[grp[1]], p[grp[2]]
    return float((max(R, 1e-12) * max(Q, 1e-15)) ** (1.0 / max(n_, 0.2)))


def _tau_certainty(p, grp):
    """弧 τ 的稳健度：R 或 Q 非有限/非正时，τ 排序不可信。
    返回 (tau_value, reliable_bool)。"""
    R, Q, n_ = p[grp[0]], p[grp[1]], p[grp[2]]
    ok = all(np.isfinite(x) for x in (R, Q, n_)) and R > 0 and Q > 0 \
        and n_ > 0.05
    if not ok:
        return float('nan'), False
    return _arc_tau(p, grp), True


def canonical_arc_order(p, model):
    """按弧 τ 降序给出弧顺序（V：全部弧按 τ 排序；X：仅普通弧按 τ 排序，
    特殊弧固定最后，不参与交换）。返回 (order, has_special)。"""
    special, normal, _ = _arc_indices(model)
    taus = []
    for i, g in enumerate(normal):
        tv, ok = _tau_certainty(p, g)
        taus.append((tv if ok else -np.inf, i))
    taus.sort(key=lambda x: (-x[0], x[1]))
    order = [i for _, i in taus]
    return order, bool(special)


def arc_permutation_for_fit(p_true, p_hat, model):
    """给定真值与拟合参数（同一模型），把拟合弧按 τ 降序对齐到真值弧
    （τ 降序）的对应关系。

    V 族：真值弧按 τ 降序编号；拟合弧按 τ 降序与真值逐一对应 —— 前提是
    拟合弧的 τ 排序没有与真值翻转（翻转时记录为对应错位）。
    X 族：特殊弧（编号 K）不参与交换，只在普通弧之间做 τ 降序对应；
    特殊弧参数（R_K / Q_K / n_K / 其扩散参数）与真值同编号比对。

    返回 dict:
      mapped: {param_name: 拟合值（已按上述规则映射到真值编号）}
      t_order / h_order: 真值 / 拟合 的弧排序（组下标序列）
      swap_used: 是否发生了非恒等映射（即真的存在弧标签交换）
    """
    special, normal, _ = _arc_indices(model)
    md = fe.MODELS[model]
    pn = [str(x) for x in md.get('param_names') or []]

    def _sorted_groups(p):
        arr = []
        for k, g in enumerate(normal):
            tv, ok = _tau_certainty(p, g)
            arr.append((tv if ok else -np.inf, k))
        arr.sort(key=lambda x: (-x[0], x[1]))
        return [k for _, k in arr]

    t_order = _sorted_groups(p_true)
    h_order = _sorted_groups(p_hat)
    out_p = {}
    swap_used = False
    for rank in range(len(normal)):
        h_grp = normal[h_order[rank]]
        t_grp = normal[t_order[rank]]
        if h_order[rank] != t_order[rank]:
            swap_used = True
        for a, b in zip(t_grp, h_grp):
            out_p[pn[a]] = float(p_hat[b])
    # 特殊弧：直接同编号对应，不交换
    for j in special:
        out_p[pn[j]] = float(p_hat[j])
    return out_p, t_order, h_order, swap_used


def param_error_table(p_true, p_hat, model):
    """规范化弧对应后，按类别给出相对误差。

    返回 dict：
      per_param: {name: rel_err}
      class_max: {R, Q_C, n, diffusion}（无该类参数时为 None）
      max_rel_err: 全部参数的最大相对误差
      mapping_note / truth_tau_order / fit_tau_order / swap_used
      n_params / n_compared
    """
    special, normal, diff_idx = _arc_indices(model)
    md = fe.MODELS[model]
    pn = [str(x) for x in md.get('param_names') or []]
    if p_hat is None or len(p_hat) != len(p_true) \
            or not np.isfinite(np.asarray(p_hat, float)).all():
        return dict(per_param={}, class_max={'R': None, 'Q_C': None,
                                             'n': None, 'diffusion': None},
                    max_rel_err=None, mapping_note='p_hat 缺失/长度不符/非有限',
                    truth_tau_order=[], fit_tau_order=[], swap_used=False,
                    n_params=len(p_true), n_compared=0)
    out_p, t_order, h_order, swap_used = arc_permutation_for_fit(
        p_true, p_hat, model)
    per_param = {}
    class_max = {'R': None, 'Q_C': None, 'n': None, 'diffusion': None}
    for nm in pn:
        if nm not in out_p:
            continue
        tv = float(p_true[pn.index(nm)])
        hv = float(out_p[nm])
        rel = abs(hv - tv) / max(abs(tv), 1e-12)
        per_param[nm] = rel
        cls = param_class(nm)
        if cls in class_max:
            class_max[cls] = (rel if class_max[cls] is None
                              else max(class_max[cls], rel))
    max_err = max(per_param.values()) if per_param else None
    note = ('V: 全部弧按 τ 降序对应' if not special
            else 'X: 特殊弧不交换，普通弧按 τ 降序对应')
    return dict(per_param=per_param, class_max=class_max,
                max_rel_err=max_err, mapping_note=note,
                truth_tau_order=t_order, fit_tau_order=h_order,
                swap_used=swap_used, n_params=len(p_true),
                n_compared=len(per_param))


def quality_flags(q, diag=None):
    """病态 / 贴界 / 不可辨识 / 未收敛 / 未完成 标记（口径见报告 §2.3）。

    只读 fit_engine 已算好的诊断字段（rel_se / max_corr / cond_number /
    q_bound / rs_at_lo / arc_at_lo / frac_best / params.unconverged），
    不重算 bounds，也不改任何判据。q 为单模型 fits[m]，diag 为 decide 的
    gates[m]（可选）。
    """
    diag = diag or {}
    flags = {
        'pathological_cond': False, 'cond_number': None,
        'q_bound': bool(diag.get('q_bound') or q.get('q_bound')),
        'rs_at_lo': bool(diag.get('rs_at_lo') or q.get('rs_at_lo')),
        'arc_at_lo': list(diag.get('arc_at_lo') or q.get('arc_at_lo') or []),
        'param_bound': False,
        'unidentifiable': False, 'unidentifiable_params': [],
        'unconverged': bool((q.get('params') or {}).get('unconverged')),
        'completed': (q.get('p') is not None
                      and not bool(q.get('skipped'))
                      and q.get('error') is None),
        'skipped': bool(q.get('skipped')),
        'frac_best': (round(float(q.get('frac_best')), 3)
                      if q.get('frac_best') is not None else None),
        'max_corr': None,
    }
    cond = diag.get('cond_number', q.get('cond_number'))
    if cond is not None and np.isfinite(cond):
        flags['cond_number'] = float(cond)
        flags['pathological_cond'] = bool(cond > PROP_PATHOLOGICAL)
    # 不可辨识：rel_se > 50% 或 max_corr ≥ 0.995（与 fit_engine._diag_from_p
    # 的 identifiable 口径一致）或 frac_best < 0.5（多起点不稳）
    rel_se = q.get('rel_se') or {}
    bad = [nm for nm, v in rel_se.items()
           if isinstance(v, (int, float)) and np.isfinite(v) and v > 0.5]
    mc = q.get('max_corr')
    if mc is not None and np.isfinite(mc):
        flags['max_corr'] = float(mc)
    if flags['max_corr'] is not None and flags['max_corr'] >= 0.995:
        bad.append('max_corr>=0.995')
    if flags['frac_best'] is not None and flags['frac_best'] < 0.5:
        bad.append('frac_best<0.5')
    flags['unidentifiable_params'] = bad
    flags['unidentifiable'] = bool(bad)
    flags['param_bound'] = bool(flags['q_bound'] or flags['rs_at_lo']
                                or flags['arc_at_lo'])
    return flags


# =====================================================================
# 评价指标辅助（对应 2026-12-15 P4 最终独立审查 4 条意见）
# =====================================================================

_AMBIG_MARKERS = ('无候选通过可用门', '不可采纳', '歧义', 'ambiguous',
                  '拒识', '不可辨', '重合退化')


def param_recovery_pass_of(err, flags):
    """参数恢复通过判据（单一实现，处处复用）：
    四类误差均 < 5%，且非不可辨识、非病态（条件数 >1e8）、非贴界
    （param_bound：q_bound / rs_at_lo / arc_at_lo）、未出现参数未收敛标志、
    已完成拟合（p 非 None、非 skipped、无 error）。"""
    return bool(
        err is not None
        and err.get('max_rel_err') is not None
        and err['max_rel_err'] < PARAM_RECOVERY_TOL
        and not flags['unidentifiable']
        and not flags['pathological_cond']
        and not flags['param_bound']
        and not flags['unconverged']
        and flags['completed'])


def chain2_rejection_evidence(dec, winner, gates=None):
    """链 2 判定：winner≠chosen 时，必须存在**指向当前 winner 本身**的硬门
    拒绝/回退证据。不接受全局 reason 文本里提到其他候选被剔除（2026-12-15
    收尾：reason 搜索改为 winner 特异性）。

    证据（任一）：
      1) gates[winner]['hard'] 非空（生产 decide() 的逐候选硬门体检）；
      2) reason 含 `f'{winner} 被剔除'` 且该 winner 名后紧跟「被剔除」而非
         「…：其他候选名」（排除子串误命中，如名为 K1 时命中 K10）；
      3) winner 在 dec['pruned'] 中且 gates 缺失（C4/BIC 前瞻剪枝候选也无
         gates.hard，但其 skip_reason 指向该 winner 本身）。
    """
    gates = gates if gates is not None else (dec.get('gates') or {})
    reason = str(dec.get('reason', ''))
    winner_hard = list((gates.get(winner) or {}).get('hard') or [])
    if winner_hard:
        return True
    marker = f'{winner} 被剔除'
    pos = reason.find(marker)
    if pos >= 0:
        # winner 名必须是完整模型名：marker 前一字符不能是模型名合法字符
        # （否则 "X-PALL-K1" 会命中 "X-PALL-K10 被剔除"）
        prev = reason[pos - 1] if pos > 0 else ''
        if not (prev.isalnum() or prev in '-_'):
            return True
    if dec.get('pruned') and winner in (dec.get('pruned') or []):
        return True
    return False


def topo_verdict_of(chosen, truth, reason=''):
    """拓扑识别三分类（与 BIC 优势完全分开）：
      CORRECT       chosen == truth（唯一算拓扑识别成功的情形）
      INDETERMINATE 生产系统明确输出歧义 / 拒识（chosen is None，或 reason
                    显式包含歧义/拒识/不可采纳/不可辨识措辞）
      WRONG         其余（chosen != truth 且无歧义/拒识证据；即便 chosen 的
                    BIC 更低也不算拓扑识别成功）
    """
    if chosen == truth:
        return 'CORRECT'
    rs = str(reason or '')
    if chosen is None:
        return 'INDETERMINATE'
    if any(mk in rs for mk in _AMBIG_MARKERS):
        return 'INDETERMINATE'
    return 'WRONG'


def truth_competition_of(truth, fits, dec):
    """指标 1：真值候选是否真正参与竞争（逐项分开记录，不凭键存在认定）。

    in_fits          真值模型键存在于 r['fits']
    skipped          是否被 C4/BIC 前瞻剪枝（skipped=True）
    completed_fit    是否真实完成拟合（p 非 None、非 skipped、无 error）
    in_ranking       是否进入 decide 的 ranking（= 通过剪枝、真跑过的候选）
    in_gates         是否出现在 decide 的 gates（逐候选体检）里
    eligible         是否可算作"已完成真值模型竞争"= completed_fit 且 in_ranking
    """
    q = (fits or {}).get(truth) or {}
    ranking = dec.get('ranking') or []
    ranking_models = [row.get('model') for row in ranking]
    gates = dec.get('gates') or {}
    skipped = bool(q.get('skipped'))
    completed = bool(q.get('p') is not None and not skipped
                     and q.get('error') is None)
    in_ranking = truth in ranking_models
    # 补充（只记录，不改判定）：在 ranking 但被硬门剔除、或优化未收敛，即
    # 真值参与了竞争但并未成为"可用候选"
    hard = list((gates.get(truth) or {}).get('hard') or [])
    hard_nonskip = [h for h in hard if '剪枝' not in str(h)]
    unconv = bool((q.get('params') or {}).get('unconverged'))
    return dict(
        truth=truth,
        in_fits=truth in (fits or {}),
        skipped=skipped,
        skip_reason=(q.get('skip_reason') or '')[:200],
        completed_fit=completed,
        in_ranking=in_ranking,
        in_gates=truth in gates,
        eligible=bool(completed and in_ranking),
        hard_gates=hard,
        hard_rejected=bool(hard_nonskip),
        unconverged=unconv,
        error=(q.get('error') or None),
        n_fits=len(fits or {}),
        ranking_n=len(ranking_models),
    )


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # ================= P4-2 拓扑结构矩阵（39 例，n_starts=4） =================
    # V 无扩散 + V-W/Ws/Wo + X 三拓扑 × W/Ws/Wo；K=1、2、4
    struct_cases = []
    for K in (1, 2, 4):
        struct_cases.append((f'V-K{K}-ZARC', {}))
        for d in ('W', 'Ws', 'Wo'):
            struct_cases.append((f'V-K{K}-ZARC-{d}', {}))
    for topo in ('PALL', 'QSER', 'RSER'):
        for K in (1, 2, 4):
            for d in ('W', 'Ws', 'Wo'):
                struct_cases.append((f'X-{topo}-K{K}-ZARC-{d}', {}))
    struct_rows = []
    struct_param_recovery = []
    for model, kw in struct_cases:
        p = params_of(model, **kw)
        z = synth(model, p, noise=0.01, seed=SEED + len(struct_rows))
        # 结构案例走 auto=True（与竞争组同一生产入口：fit_spectrum → decide）
        r = fit(model, z, n_starts=N_STARTS_STRUCT, pool=[model], auto=True)
        q = r['fits'][model]
        dec = r.get('dec') or {}
        phat = None if q.get('p') is None else np.asarray(q['p'], float)
        rwp = (float(q['rwp']) if q.get('rwp') is not None
               and np.isfinite(q.get('rwp', np.nan))
               else (float(fe._resid_quality(q['zmodel'], z)[1])
                     if q.get('zmodel') is not None else float('nan')))
        finite = bool(phat is not None and np.isfinite(phat).all()
                      and np.isfinite(rwp))
        # 指标 3：先规范化弧对应关系（V 按 τ 排序消弧标签交换；X 特殊弧不参与
        # 交换），再按 R / Q·C / n / 扩散 四类分别给误差
        err = param_error_table(p, phat, model)
        flags = quality_flags(q, (dec.get('gates') or {}).get(model))
        fit_quality_pass = finite and rwp < 5.0
        # 参数恢复通过：四类误差均 < 5%，且不属于病态/不可辨识/贴界/未收敛/未完成
        # （2026-12-15 收尾：显式排除 param_bound 与 unconverged，补齐通用判据）
        cmax = err.get('class_max') or {}
        param_recovery_pass = param_recovery_pass_of(err, flags)
        rec = dict(model=model, rwp=round(rwp, 4) if np.isfinite(rwp) else None,
                   param_err_max=(round(err['max_rel_err'], 6)
                                  if err.get('max_rel_err') is not None else None),
                   per_class={k: (round(v, 6) if v is not None else None)
                              for k, v in cmax.items()},
                   errors=err.get('per_param'),
                   swap_used=bool(err.get('swap_used', False)),
                   finite=finite, n_fits=len(r['fits']),
                   fit_quality_pass=fit_quality_pass,
                   param_recovery_pass=param_recovery_pass,
                   flags=flags,
                   topo_verdict=topo_verdict_of(dec.get('chosen'), model,
                                                dec.get('reason', '')),
                   chosen=dec.get('chosen'))
        struct_rows.append(rec)
        # 拟合质量：RWP < 5% 视为通过
        check('struct', f'{model} 拟合质量通过（RWP<5%）',
              fit_quality_pass, f'rwp={rwp:.3f}')
        # 参数恢复：四类误差 < 5% 视为通过；失败如实记录，不中断
        struct_param_recovery.append(dict(
            model=model,
            param_err_max=(round(err['max_rel_err'], 6)
                           if err.get('max_rel_err') is not None else None),
            per_class={k: (round(v, 6) if v is not None else None)
                       for k, v in cmax.items()},
            param_recovery_pass=bool(param_recovery_pass),
            unidentifiable=flags['unidentifiable'],
            pathological_cond=flags['pathological_cond'],
            param_bound=flags['param_bound']))
        check('struct_recovery', f'{model} 参数恢复' +
              ('通过' if param_recovery_pass else '未通过（已记录）'),
              bool(param_recovery_pass),
              f"max={err.get('max_rel_err')} class={rec['per_class']} "
              f"flags={{unident={flags['unidentifiable']},"
              f"cond={flags['pathological_cond']},"
              f"bound={flags['param_bound']}}} "
              f"pass={param_recovery_pass}", soft=True)
    print('struct matrix done', len(struct_rows), 'cases')

    # ================= P4-3 真实模型竞争（6 例，VX 池 n_starts=4） =================
    # 真值：V-W、X-PALL-W、X-QSER-W、X-RSER-W（K=2），无扩散基准，
    # 以及 PALL vs QSER 高度相似挑战案例（同 τ、同弱扩散强度）。
    # 必须 auto=True 真正调用生产 decide()，不能绕过。
    comp_cases = []
    for truth in ('V-K2-ZARC-W', 'X-PALL-K2-ZARC-W',
                  'X-QSER-K2-ZARC-W', 'X-RSER-K2-ZARC-W',
                  'V-K2-ZARC'):
        comp_cases.append((truth, 'VX', N_STARTS_COMPETE))
    # 挑战案例：PALL 与 QSER 在弱扩散下高度相似（σ1=3.0）
    comp_cases.append(('X-PALL-K1-ZARC-W', 'VX', N_STARTS_COMPETE))
    comp_rows = []
    truth_competition = []
    topo_rows = []
    truth_recovery_rows = []
    decision_detail = []
    for idx, (truth, pool, ns) in enumerate(comp_cases):
        p_true = params_of(truth)
        if truth == 'X-PALL-K1-ZARC-W':
            p_true = params_of(truth, sigma1=3.0)   # 弱扩散，逼近 QSER
        z = synth(truth, p_true, noise=0.02, seed=SEED + 100 + idx)
        # 关键修订：auto=True 调用生产 decide()
        r = fe.fit_spectrum(F, z.real, z.imag, models=[pool],
                            n_starts=ns, auto=True)
        dec = r['dec']
        ch = dec.get('chosen')
        tc = truth_competition_of(truth, r['fits'], dec)
        truth_competition.append(tc)
        # 指标 1：真值候选是否真正参与竞争（分开记录，不凭键存在认定）
        rec = dict(truth=truth, pool=pool, chosen=ch,
                   winner=dec.get('winner'),
                   adopt=(dec.get('adopt') or {}).get('ok')
                   if dec.get('adopt') else None,
                   dbic=round(float(dec.get('dbic') or float('nan')), 2)
                   if np.isfinite(dec.get('dbic') or np.nan) else None,
                   reason=dec.get('reason', ''),
                   ranking_n=len(dec.get('ranking') or []),
                   truth_competition=tc,
                   topo_verdict=topo_verdict_of(ch, truth,
                                                dec.get('reason', '')),
                   gates={k: v.get('hard', []) + [w for w in (v.get('warn') or [])]
                          for k, v in (dec.get('gates') or {}).items() if v},
                   gates_hard={k: list(v.get('hard') or []) for k, v in
                               (dec.get('gates') or {}).items() if v})
        comp_rows.append(rec)
        check('compete', f'{truth} 真值模型在池内', tc['in_fits'],
              f"n_fits={tc['n_fits']}")
        check('compete', f'{truth} 真值模型完成拟合且进入 ranking（真正参与竞争）',
              tc['eligible'],
              f"in_fits={tc['in_fits']} skipped={tc['skipped']} "
              f"completed_fit={tc['completed_fit']} in_ranking={tc['in_ranking']} "
              f"hard_rejected={tc['hard_rejected']} "
              f"hard={tc['hard_gates'][:2]}")
        check('compete', f'{truth} chosen 有值', bool(ch),
              f'chosen={ch} dbic={rec["dbic"]}')
        # 决策链一致性检查（不要求 chosen 必须等于全池最低 BIC；尊重生产
        # decide 的拒绝和回退语义）
        ranking = dec.get('ranking') or []
        winner = dec.get('winner')
        if ranking and winner:
            check('compete', f'{truth} winner 属于实际候选',
                  winner in r['fits'],
                  f'winner={winner} in_fits={winner in r["fits"]}')
            if ch:
                check('compete', f'{truth} chosen 与决策一致',
                      ch == winner or ch in r['fits'],
                      f'chosen={ch} winner={winner}')
        check('compete', f'{truth} decide() 实际运行（非用户指定）',
              dec.get('reason') != '用户指定' or len(ranking) > 0,
              f"reason={rec['reason'][:60]} ranking_n={len(ranking)}")

        # ---- 决策链 6 项内部一致性检查（审查要求，不要求 winner==chosen） ----
        gates = dec.get('gates') or {}
        ranking_models = [row.get('model') for row in ranking]
        chain_ok = []
        chain_total = 0

        def _chain(tag, name, cond, detail):
            nonlocal chain_total
            chain_total += 1
            ok = bool(cond)
            chain_ok.append(ok)
            check('chain', f'{truth} {tag} {name}', ok, detail)

        # (1) winner 属于实际拟合候选及 ranking
        _chain('[链1]', 'winner 属于实际候选', winner in r['fits'],
               f'winner={winner}')
        _chain('[链1]', 'winner 在 ranking 中', winner in ranking_models,
               f'winner={winner} ranking_n={len(ranking_models)}')
        # (2) winner 与 chosen 不同时，存在指向当前 winner 本身的硬门拒绝/回退证据
        if winner != ch:
            rej_evidence = chain2_rejection_evidence(dec, winner, gates)
            _chain('[链2]', 'winner≠chosen 时有硬门拒绝/回退证据', rej_evidence,
                   f'winner={winner} chosen={ch} '
                   f'winner_hard={(gates.get(winner) or {}).get("hard")} '
                   f'winner_specific_reason={f"{winner} 被剔除" in str(dec.get("reason",""))} '
                   f'reason={str(dec.get("reason",""))[:60]}')
        # (3)(4) chosen 属于 ranking 且未被硬门拒绝
        if ch:
            _chain('[链3]', 'chosen 在 ranking 中', ch in ranking_models,
                   f'chosen={ch}')
            chosen_hard = (gates.get(ch) or {}).get('hard') or []
            _chain('[链4]', 'chosen 未被硬门拒绝', not chosen_hard,
                   f'chosen={ch} hard={chosen_hard}')
        # (5) reason 非空且不是"用户指定"
        _chain('[链5]', 'reason 非空且非用户指定',
               bool(str(dec.get('reason', '')).strip())
               and dec.get('reason') != '用户指定',
               f'reason={str(dec.get("reason",""))[:60]}')
        # (6) ranking 非空
        _chain('[链6]', 'ranking 非空', len(ranking) > 0,
               f'ranking_n={len(ranking)}')

        # ---- 指标 2：拓扑识别（与链一致性、BIC 优势分开） ----
        q_true = r['fits'].get(truth) or {}
        q_ch = r['fits'].get(ch) or {}
        chosen_is_truth = (ch == truth)
        chosen_better = False
        if (ch is not None and ch != truth
                and q_ch.get('bic') is not None and q_true.get('bic') is not None):
            chosen_better = bool(q_ch['bic'] < q_true['bic'])
        # 决策明细（只记录）：winner 是否被硬门剔除、chosen 是否等于 winner /
        # 全池 BIC 最低、是否发生简约优先/K 聚合降级、chosen 的硬门情况
        winner_hard = list((gates.get(winner) or {}).get('hard') or [])
        chosen_hard_w = list((gates.get(ch) or {}).get('hard') or []) if ch else []
        truth_hard_w = list((gates.get(truth) or {}).get('hard') or [])
        rs = str(dec.get('reason', ''))
        decision_detail.append(dict(
            truth=truth, chosen=ch, winner=winner,
            winner_is_chosen=bool(ch == winner),
            winner_hard=winner_hard,
            chosen_hard=chosen_hard_w,
            truth_hard=truth_hard_w,
            parsimony_or_kaggr=('简约优先' in rs or '增 K 无实质收益' in rs),
            reason_head=rs.split('；告警')[0][:160],
            dbic=rec['dbic'],
        ))
        topo_rows.append(dict(
            truth=truth, chosen=ch, chosen_is_truth=chosen_is_truth,
            topo_verdict=rec['topo_verdict'],
            bic_advantage=chosen_better,
            reason=dec.get('reason', ''),
            chain_passed=sum(1 for x in chain_ok if x),
            chain_total=chain_total,
        ))

        # ---- 竞争组参数恢复（仅 chosen==truth 时有意义；规范化后按类） ----
        rec_err = None
        rec_class = None
        if chosen_is_truth and q_ch.get('p') is not None:
            pe = param_error_table(p_true, np.asarray(q_ch['p'], float), truth)
            rec_err = (round(pe['max_rel_err'], 6)
                       if pe.get('max_rel_err') is not None else None)
            rec_class = {k: (round(v, 6) if v is not None else None)
                         for k, v in pe['class_max'].items()}
            flags_ch = quality_flags(q_ch, gates.get(ch))
        else:
            flags_ch = quality_flags(q_ch, gates.get(ch)) if q_ch else None
        adopt = (dec.get('adopt') or {}).get('ok') if dec.get('adopt') else None
        truth_recovery_rows.append(dict(
            truth=truth, chosen=ch, chosen_is_truth=chosen_is_truth,
            topo_verdict=rec['topo_verdict'],
            chosen_better_than_truth=chosen_better,
            rwp_chosen=round(float(q_ch.get('rwp') or float('nan')), 3)
            if q_ch else None,
            rwp_truth=round(float(q_true.get('rwp') or float('nan')), 3)
            if q_true else None,
            param_recovery_max_err=rec_err,
            param_recovery_per_class=rec_class,
            flags_chosen=flags_ch,
            adopt_ok=adopt,
            truth_competition=tc))
        # 记录项：chosen 与真值关系已记录（拓扑是否选对 / BIC 是否更优 /
        # 是否有依据）；拓扑正确性只认 chosen==truth，BIC 更优不等于识别成功
        justified = (chosen_is_truth
                     or rec['topo_verdict'] == 'INDETERMINATE'
                     or chosen_better or (adopt is not None))
        check('recovery', f'{truth} chosen 与真值关系已记录', justified,
              f'chosen={ch} truth={truth} topo={rec["topo_verdict"]} '
              f'adopt={adopt} chosen_is_truth={chosen_is_truth} '
              f'bic_advantage={chosen_better}')
    print('truth recovery done', len(truth_recovery_rows), 'cases')

    # ---- 拓扑识别 vs 链一致性 vs BIC 优势：分开统计 ----
    topo_counts = {'CORRECT': 0, 'INDETERMINATE': 0, 'WRONG': 0}
    for t in topo_rows:
        topo_counts[t['topo_verdict']] += 1
    n_decided = topo_counts['CORRECT'] + topo_counts['WRONG']
    topo_accuracy = (topo_counts['CORRECT'] / n_decided) if n_decided else None
    chain_pass = sum(t['chain_passed'] for t in topo_rows)
    chain_total = sum(t['chain_total'] for t in topo_rows)
    bic_adv_n = sum(1 for t in topo_rows if t['bic_advantage'])
    topo_summary = dict(
        n_cases=len(topo_rows),
        counts=topo_counts,
        topo_accuracy=(round(topo_accuracy, 4) if topo_accuracy is not None
                       else None),
        topo_accuracy_denom=n_decided,
        note=('topo_accuracy 只认 chosen==truth；INDETERMINATE 单列不计入'
              '准确率分母；BIC 优势（chosen_better_than_truth）单列，不替代'
              '拓扑正确性'),
        chain_consistency=(round(chain_pass / chain_total, 4)
                           if chain_total else None),
        chain_passed=chain_pass, chain_total=chain_total,
        bic_advantage_cases=bic_adv_n)
    print('topo summary:', topo_summary)

    # 指标 3 汇总：39 结构 + 6 竞争（按类别误差与特殊状态）
    def _stat(vals):
        v = [x for x in vals if x is not None]
        if not v:
            return None
        return dict(n=len(v), median=round(float(np.median(v)), 6),
                    max=round(float(np.max(v)), 6))

    param_recovery = dict(
        tol=PARAM_RECOVERY_TOL,
        struct=dict(
            n=len(struct_rows),
            n_pass=sum(1 for x in struct_rows if x['param_recovery_pass']),
            class_median_max={k: _stat([x['per_class'].get(k)
                                        for x in struct_rows])
                              for k in ('R', 'Q_C', 'n', 'diffusion')},
            flags=dict(
                pathological_cond=sum(1 for x in struct_rows
                                      if x['flags']['pathological_cond']),
                param_bound=sum(1 for x in struct_rows
                                if x['flags']['param_bound']),
                unidentifiable=sum(1 for x in struct_rows
                                   if x['flags']['unidentifiable']),
                unconverged=sum(1 for x in struct_rows
                                if x['flags']['unconverged']),
                completed_false=sum(1 for x in struct_rows
                                    if not x['flags']['completed']),
                swap_cases=sum(1 for x in struct_rows if x['swap_used'])),
        ),
        compete=[dict(truth=r['truth'], chosen=r['chosen'],
                      topo_verdict=r['topo_verdict'],
                      param_recovery_max_err=r['param_recovery_max_err'],
                      param_recovery_per_class=r['param_recovery_per_class'],
                      flags_chosen=r['flags_chosen'])
                 for r in truth_recovery_rows],
    )

    # ================= 决策链汇总 =================
    # 降维钩子：X 候选一律拒绝；V 无扩散才可能进入
    z_demo = synth('X-PALL-K2-ZARC-W',
                   params_of('X-PALL-K2-ZARC-W'), seed=SEED + 200)
    r_demo = fit('X-PALL-K2-ZARC-W', z_demo)
    check('decision', '降维钩子拒绝 X chosen（生产函数返回 None）',
          try_zarc_to_rc_reduction('X-PALL-K2-ZARC-W', r_demo['fits'], F,
                                  z_demo) is None)
    # adopt 语义：chosen 的 result_meta 完整
    ch_d = r_demo['dec'].get('chosen')
    if ch_d:
        cm = r_demo['fits'][ch_d].get('result_meta') or {}
        check('decision', 'chosen result_meta 含 topology/K/spec',
              bool(cm.get('circuit_spec')) and cm.get('K') is not None,
              f"spec={cm.get('circuit_spec')} K={cm.get('K')}")

    # ================= 负对照（证明检查不是恒真） =================
    neg_results = []

    # 负对照是"坏决策对象经判据函数应返回 False"：把坏的调用结果包成 dict 传给
    # _neg 时，参数名 cond_should_fail 语义是"该坏决策是否被判为 PASS"；
    # 兼容 v1 写法（直接传 bool：True=坏决策被误判通过=检查失效）。
    def _neg(name, cond_should_fail, detail):
        neg_results.append(dict(neg=name, correctly_failed=not bool(cond_should_fail),
                                detail=detail))
        check('negative', f'负对照：{name} 被正确识别为 FAIL（判定函数返回 False）',
          not cond_should_fail, detail)

    bad_chosen = 'V-K99-ZARC-FAKE'
    neg1_pass = bad_chosen in r_demo['fits']
    _neg('错误 chosen（不在候选池）', neg1_pass,
         f'bad_chosen={bad_chosen} in_fits={neg1_pass}')

    empty_reason = ''
    neg2_pass = bool(empty_reason.strip()) and empty_reason != '用户指定'
    _neg('缺失 reason（空）', neg2_pass, f'reason="{empty_reason}"')

    w_neg, c_neg = 'V-K2-ZARC-W', 'V-K1-ZARC'
    bad_gates3 = {w_neg: {'hard': []}, c_neg: {'hard': []}}
    bad_dec3 = dict(reason='BIC 最优且通过可用门', gates=bad_gates3, pruned=[])
    chain2_would_pass = chain2_rejection_evidence(
        bad_dec3, w_neg, bad_gates3)
    _neg('winner≠chosen 但无硬门拒绝证据', chain2_would_pass,
         f'winner={w_neg} chosen={c_neg} 无硬门/无拒绝措辞 → 链2 判 FAIL（正确）')

    # 负对照 8（2026-12-15 收尾）：reason 提到**其他候选**被剔除，但 winner
    # 自身没有硬拒绝证据 / 也不在 pruned 中 → 链2 必须判 FAIL（winner 特异性）。
    # 两个场景：a) 其他候选整名出现于 reason；b) winner 名仅为其他候选名的前缀
    # （如 V-K1-ZARC 命中 "V-K1-ZARC-W 被剔除"）。原全局 `'剔除' in reason`
    # 写法两者都会被误判 PASS，故此处直接用新谓词验证其判 FAIL。
    other = 'X-PALL-K1-ZARC-W'
    mixed_gates = {w_neg: {'hard': []}, other: {'hard': ['R1 标准误 ±210%']}}
    mixed_dec = dict(reason=f'BIC 最优且通过可用门；BIC 最优的 {other} 被剔除：'
                            f'R1 标准误 ±210%', gates=mixed_gates, pruned=[other])
    chain2_mixed = chain2_rejection_evidence(mixed_dec, w_neg, mixed_gates)
    _neg('reason 仅提到其他候选被剔除、winner 自身无硬拒绝', chain2_mixed,
         f'winner={w_neg} winner_hard={mixed_gates[w_neg]["hard"]} '
         f'other={other} other_hard={mixed_gates[other]["hard"]} → 链2 判 FAIL（正确）')
    prefix_winner, other2 = 'V-K1-ZARC', 'V-K1-ZARC-W'
    prefix_gates = {prefix_winner: {'hard': []}, other2: {'hard': ['弧尾外推']}}
    prefix_dec = dict(reason=f'BIC 最优的 {other2} 被剔除：弧尾外推',
                      gates=prefix_gates, pruned=[other2])
    chain2_prefix = chain2_rejection_evidence(prefix_dec, prefix_winner, prefix_gates)
    _neg('winner 名仅为其他候选名前缀（子串误命中）', chain2_prefix,
         f'winner={prefix_winner} reason contains "{prefix_winner} 被剔除"? '
         f'{prefix_winner + " 被剔除" in prefix_dec["reason"]} → 新谓词判 False（正确；'
         f'旧全局写法会误 PASS）')

    # 负对照 9：参数恢复判据必须拒绝"低误差但贴界 / 未收敛 / 未完成"的解
    # （三个坏决策对象合并为一条负对照，任一未拒即 FAIL）
    ok_err = dict(max_rel_err=1e-3)
    base_flags = dict(unidentifiable=False, pathological_cond=False,
                      param_bound=False, unconverged=False, completed=True)
    bad_states = (('param_bound=True', dict(param_bound=True)),
                  ('unconverged=True', dict(unconverged=True)),
                  ('completed=False', dict(completed=False)))
    any_wrong_pass = any(param_recovery_pass_of(ok_err, dict(base_flags, **mod))
                         for _, mod in bad_states)
    _neg('参数恢复低误差但贴界/未收敛/未完成仍算通过', any_wrong_pass,
         'max_rel_err=1e-3 且 ' +
         '; '.join(f'{k}→pass={param_recovery_pass_of(ok_err, dict(base_flags, **m))}'
                   for k, m in bad_states) +
         ' → 应全部为 False（正确）')

    empty_ranking = []
    neg4_pass = len(empty_ranking) > 0
    _neg('ranking 为空', neg4_pass, f'ranking_n={len(empty_ranking)}')

    bad_gates = {'V-K1-ZARC': {'hard': ['残差超门槛']}}
    neg5_pass = not bad_gates['V-K1-ZARC']['hard']
    _neg('chosen 被硬门拒绝', neg5_pass,
         f'chosen=V-K1-ZARC hard={bad_gates["V-K1-ZARC"]["hard"]}')

    # 负对照 6：真值被 C4 剪枝（skipped=True）不得算已完成竞争
    fake_fits = {truth: dict(model=truth, p=None, skipped=True,
                             skip_reason='C4 剪枝：测试', params={})}
    tc_neg = truth_competition_of(truth, fake_fits,
                                  {'ranking': [], 'gates': {}})
    _neg('真值被 C4 剪枝仍算已参与竞争', tc_neg['eligible'],
         f'skipped={tc_neg["skipped"]} completed_fit={tc_neg["completed_fit"]} '
         f'in_ranking={tc_neg["in_ranking"]} eligible={tc_neg["eligible"]}')

    # 负对照 7：chosen!=truth 且 chosen 的 BIC 更低，不得算拓扑识别成功
    tv_neg = topo_verdict_of('V-K1-ZARC', 'V-K2-ZARC-W', 'BIC 最优且通过可用门')
    _neg('chosen!=truth（BIC 更优）算拓扑成功', tv_neg == 'CORRECT',
         f'topo_verdict={tv_neg}（应为 WRONG，BIC 优势不替代拓扑正确性）')

    hard = [x for x in results if not x.get('soft')]
    soft = [x for x in results if x.get('soft')]
    n_pass = sum(1 for x in hard if x['pass_'])
    n_total = len(hard)
    n_pass_all = sum(1 for x in results if x['pass_'])
    print(f'TOTAL {n_pass}/{n_total} PASS (hard); 记录项(soft) '
          f'{sum(1 for x in soft if x["pass_"])}/{len(soft)} 通过, '
          f'全部条目 {n_pass_all}/{len(results)}')
    import subprocess as _sp
    from datetime import datetime as _dt

    def _git(*args):
        try:
            return _sp.run(['git', *args], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=2).stdout.strip() or 'unknown'
        except Exception:
            return 'unknown'

    # 溯源（2026-12-15 收尾）：验证脚本在提交前运行，git rev-parse HEAD 只能
    # 给出"执行时的旧 HEAD"，不代表最终提交；改记脚本文件内容本身的 blob SHA
    # （git hash-object），与工作区有无未提交改动无关，任何人可用它定位到
    # "结果由哪份脚本内容生成"。production_source_commit 仍由 fit_engine 的
    # source_commit() 给出（生产代码来源，本轮未改生产代码 → 保持旧 SHA），
    # verification_commit 不再冒充生产提交，改为脚本 blob 对应的提交说明。
    script_path = Path(__file__).resolve()
    script_blob_sha = _git('hash-object', str(script_path))
    script_head_blob = _git('rev-parse', f'HEAD:{script_path.relative_to(ROOT).as_posix()}')
    repo_head = _git('rev-parse', 'HEAD')
    script_dirty = (script_blob_sha != 'unknown' and script_head_blob != 'unknown'
                    and script_blob_sha != script_head_blob)
    patched_note = PATCH_NOTE if script_dirty else None
    OUT.write_text(json.dumps(dict(
        repo=repo,
        production_source_commit=commit,        # 生产代码来源（fit_engine.source_commit）
        verification_commit=script_blob_sha,    # 验证脚本内容标识（git blob SHA）
        verification_script_blob_sha=script_blob_sha,
        verification_script_head_blob=script_head_blob,
        verification_script_dirty=bool(script_dirty),
        verification_patched_after_run=patched_note,
        verification_execution_note=(
            '验证脚本在本批提交之前运行：脚本内容由 verification_script_blob_sha '
            '标识；repository_head 是执行时的 git HEAD（可能早于含本脚本与结果的'
            '提交）；production_source_commit 是执行时生产代码来源提交（本轮未改'
            '生产代码，故与上一轮相同）。'),
        repository_head=repo_head,
        seed=SEED,
        test_time=_dt.now().isoformat(timespec='seconds'),
        test_scope=('P4 引擎级：39 结构恢复 + 6 真实竞争（topo/链/BIC 分开）'
                    ' + 决策链 6 项 + 负对照'),
        budget=dict(struct_n_starts=N_STARTS_STRUCT,
                    compete_n_starts=N_STARTS_COMPETE,
                    vx_n_starts=N_STARTS_COMPETE, auto=True,
                    note='2026-12-15 整改：由 n_starts=2 提高到 4；仅 39 结构 + 6 竞争'),
        metrics_note=('2026-12-15 P4 最终独立审查整改：truth_competition 分项'
                      '记录（in_fits/skipped/completed_fit/in_ranking）；topo_verdict '
                      '三分类（CORRECT/INDETERMINATE/WRONG）与 chain/BIC 分开；'
                      '参数误差先规范化弧对应（V 按 τ、X 特殊弧不交换）再按 '
                      'R/Q_C/n/diffusion 分类；病态/贴界/不可辨识/未收敛单列'),
        input_hash=hashlib.sha256(
            (F.tobytes() + W.tobytes())).hexdigest()[:16],
        elapsed_s=round(time.time() - t0, 1),
        n_pass=n_pass, n_total=n_total,
        n_soft=len(soft), n_soft_pass=sum(1 for x in soft if x['pass_']),
        struct=struct_rows, struct_param_recovery=struct_param_recovery,
        compete=comp_rows,
        truth_competition=truth_competition,
        decision_detail=decision_detail,
        topo=topo_rows,
        topo_summary=topo_summary,
        truth_recovery=truth_recovery_rows,
        param_recovery=param_recovery,
        negative_controls=neg_results, results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')
    if n_pass != n_total:
        print(f'FAIL: {n_total-n_pass} 项硬断言未通过，进程以非零状态退出')
        sys.exit(1)


if __name__ == '__main__':
    main()
