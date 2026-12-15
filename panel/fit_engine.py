# -*- coding: utf-8 -*-
"""面板拟合引擎：独立副本，不改 bmdrt 的 bm_*.py（文件锁/身份契约）。

复用：
  - circuit_builder.py（通用电路构建器，与 MoO3 工程同一份）
  - fit 核心从 moo3_analysis/fit_models.py 精简移植（fit_one / decide_topology）
  - 导入用父目录的 spectrum_io.parse（csv/xlsx/txt/z 等）

适合交互式批量：不做 NUTS，走加权复数最小二乘 + 多起点 + BIC/门判据。
NUTS 仍可经 bmdrt.py 原入口跑，面板不替代、不改写它的产物。
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import numpy as np
# scipy.optimize + scipy.stats 合计要 1.26 s，占整个启动时间的一半，但两者都只在
# 真正拟合时才用到（least_squares 一处、differential_evolution 一处、student_t
# 的 ppf 一处）。改成首次调用时再导入：启动快 1.2 s，代价是第一次点「开始拟合」
# 多等 1.2 s——而那一轮本来就要跑几秒到几十秒，用户感知不到。
_LAZY_FN = {}


def _lazy(mod, name):
    key = (mod, name)
    fn = _LAZY_FN.get(key)
    if fn is None:
        fn = getattr(__import__(mod, fromlist=[name]), name)
        _LAZY_FN[key] = fn
    return fn


def least_squares(*a, **kw):
    return _lazy('scipy.optimize', 'least_squares')(*a, **kw)


def differential_evolution(*a, **kw):
    return _lazy('scipy.optimize', 'differential_evolution')(*a, **kw)


class _StudentT:
    """student_t.ppf(...) 的惰性代理：只有区间估计那一处用到。"""

    def __getattr__(self, name):
        return getattr(_lazy('scipy.stats', 't'), name)


student_t = _StudentT()

from circuit_builder import build_circuit, register_templates, CATALOG
from na_family import NA_ALL, NA_CORE
from lit_lib import P_CONFIGS, register_p
from x_family import (TOPOLOGIES as X_TOPOLOGIES, register_x as register_x_models,
                      x_feature_diag as _x_feature_diag,
                      normal_arc_numbers as _x_normal_arc_numbers,
                      diffusion_param_suffix as _x_diff_suffix)

MODELS = {}
TEMPLATES = register_templates(MODELS)
# ---------------------------------------------------------------------------
# 模型命名规范（2026-12-01 统一）
#   名称 = V-K<K>-<弧类型>[-<扩散>][-L]
#     弧类型   ZARC（R‖CPE，即 bmdrt zeta=1 基底）| RC（理想电容）
#     扩散     W（半无限）| Ws（有限长透射 tanh）| Wo（有限长阻挡 coth）
#   例：V-K2-ZARC-W  = Rs + (R‖Q) + (R‖Q) + Warburg
#   circuit 字段为标准电路串（circuit_builder 语法），alias 为旧名，保证
#   旧结果/脚本/导出 CSV 仍能对上。
#   元件口径与 bmdrt 一致：Wo = R_W·coth(√(jωτ_D))/√(jωτ_D)（bm_diff.z_wopen），
#   Ws = R_W·tanh(·)/·（bm_diff.z_wshort），W = σ/√(jω)。
# ---------------------------------------------------------------------------
K_SCAN_MAX = 4          # K 扫描上限（bmdrt 原生 K_MAX=5，面板默认 4）
# C4 剪枝阈值：同一扩散档内某 K 的参数相关系数已达此值（解已病态、协方差
# 近乎奇异），更大的 K 不再单独拟合。取 0.995——比硬剔除门 0.99 略高一档，
# 与判据门留出数值余量（不受边界抖动影响）；设成 1.01 可关闭剪枝。
# 实测 7 电位：省 27–49% 时间，chosen 全部不变。
PRUNE_CORR = 0.995
ARC_TYPE = {'ZARC': 'ARC', 'RC': '(R|C)'}


# ---------------------------------------------------------------------------
# 候选闸（展示层）：跨族合并那一步只按 RMSE 排序，不设门——于是 T15/T16
# 采样失败、或者让用户只勾了 V 族，表里剩下的「候选」会清一色是 V 族，
# 看起来像 V 族绕过了门禁。这里按**族**给候选行打标，不删行（删行会动
# already-saved 结果的可追溯性），只在 verdict/alarm 里写明为什么它不该
# 被当成「这一族的赢家」。
#   · V 族候选行 = BMDRT_K{k}，是同一支 bm_real.run 扫出来的**其他 K**
#     （alt-K），winner 本身仍是 BMDRT_AUTO_K{k}，与面板 rankCell 的口径
#     （前 3 名）一致；跨电位比较请用 winner / chosen 列。
#   · n/a 族若一个可用模型都没跑成（采样失败），合并后的「候选」里就只剩
#     V，这时 reason 必须写清楚，否则看起来像自动判族只跑了一族。
# ---------------------------------------------------------------------------
FAMILY_OF_PREFIX = (('BMDRT_AUTO_', 'V'), ('BMDRT_', 'V'),
                    ('BAYES_V_', 'V'), ('V-K', 'V'),
                    ('X-PALL-', 'X'), ('X-QSER-', 'X'), ('X-RSER-', 'X'),
                    ('N-', 'NA'), ('P-', 'P'),
                    # 旧模板 T01–T14 属于串联骨架（T15–T18 自己带 family 字段，
                    # 走上面那条分支，不受这一行影响）。早先这里写的是 ('T1','NA')，
                    # 把 T10/T11/T12/T13/T14 全误标成了嵌套族。
                    ('T', 'V'),
                    ('CUSTOM', 'CUSTOM'))


def name_family(name):
    """模型名 → 骨架标签（'V' 串联 / 'NA' 嵌套 / 'P' 并列 / 'CUSTOM' / ''）。

    先看模型自己声明的 family 字段（P 族和 n/a 的扩展变体都显式写了），
    再退回前缀表。前缀表兜住拟合期拼出来的名字（BAYES_V_K1_W 这类不在
    MODELS 里的），所以两条路都要留。
    """
    s = str(name or '')
    md = MODELS.get(s) if isinstance(MODELS, dict) else None
    if md and md.get('family'):
        return str(md['family'])
    for pfx, fam in FAMILY_OF_PREFIX:
        if s.startswith(pfx):
            return fam
    return ''


def _samp_brief(p):
    """把采样越线项压成一句：R̂=1.669/ESS=5/div=63。无诊断则返回空串。

    展示层专用：两条判族路径（bmdrt_auto 与 merge）都要把“未过门禁”说清，
    只写“未收敛”用户看不出差多少——0005mA 上 K2 的 R̂=1.669 与 K3 的
    1.031 在旧文案里长得一模一样。
    """
    def _f(x):
        try:
            x = float(x)
            return x if np.isfinite(x) else None
        except (TypeError, ValueError):
            return None
    bits = []
    r, b, t = _f(p.get('rhat_max')), _f(p.get('bulk_min')), _f(p.get('tail_min'))
    d = _f(p.get('divergences'))
    if r is not None and r > 1.01:
        bits.append('R̂=%.3f' % r)
    if b is not None and b < 400:
        bits.append('ESS=%.0f' % b)
    elif t is not None and t < 400:
        bits.append('ESS=%.0f' % t)
    if d:
        bits.append('div=%d' % int(d))
    return '/'.join(bits)


#: bm_real.select_k 在「没做过 K 比较」时写这个状态（单 K 单跑、K_force
#: 固定 K、ls_fastk 指定 K 都会走到）。它不是门禁结论，只是「没比过」。
_NO_COMPARE = 'not_compared'


def _gate_attribution(st, gr):
    """bmdrt 的 selection_status / grade → 一句话归因（原因 + 要不要补预算）。

    为什么不能一句「门禁未过、采样预算不足」包打天下：`selection_status`
    有四种来源，只有一种是预算问题，其余三种说「加 warmup/samples」是把
    用户往错的方向推。

      · not_compared  ← len(res_list)==1，压根没跑 compare_models / select_k。
                        全自动档传 krange='K,K' 时**每条谱都是这个状态**，
                        旧文案把它写成「门禁未过（rejected/grade=2）」，
                        而 grade=2 恰恰是严格通过——状态与分级直接打架。
      · rejected      ← 分两种情况：grade≥1 说明被硬筛掉的不是采样而是物理/
                        LOO 规则（φζ>1、Pareto-k、LOO 不可用），加预算没用；
                        grade=0 才是采样真的没过。按 grade 分开说。
      · degraded      ← 只到「可用」档（grade=1）。差点没到严格线，补预算
                        有救，但也可能只是模型本身不合格——两种都说。
      · exploratory   ← quick 档（800/400/2）。预算与严格线不在同一尺度，
                        这不是「模型被否证」，就是预算不足，只能重跑正式档。

    返回 (tag, why, remedy)，三者都可能是空串。tag 是给候选行/说明用的
    短归类词，why 是原因，remedy 是建议动作。
    """
    st = str(st or '')
    try:
        g = int(gr) if gr is not None and str(gr) != '' else None
    except (TypeError, ValueError):
        g = None
    if st == _NO_COMPARE:
        return ('未做 K 比较',
                '本次只跑了一个 K（krange 固定或 fast_k 指定），'
                '没跑 compare_models / select_k，'
                + ('该 K 采样已达严格线' if g == 2 else
                   '该 K 采样只到「可用」档' if g == 1 else
                   '该 K 采样未过门禁' if g == 0 else '采样分级未知'),
                '这不是模型选择结论：要比较 K 请放开 K 扫描')
    if st == 'exploratory':
        return ('quick 档探索性结果',
                '采样预算 800/400/2，与严格收敛线（R̂≤1.01/ESS≥400/div=0）'
                '不在同一尺度，因此判 rejected/degraded **不代表模型被否证**',
                '要引用 K 请用正式档（3000/1000/3）重跑，别加大当前的 quick 档')
    if st == 'converged' and g == 2:
        # 正常通过：调用方通常在进本函数前就跳过这一档，但状态是
        # converged 而 grade 落后于 tier（版本差异）时也会走到这里。
        # 不能落到下面的「严格档但仍被规则剔除」——那会把一次成功说成剔除。
        return '', '', ''
    if g == 0:
        # grade=0 有两种成因，bm_real.grade() 的 grade_loose 已写明越线项，
        # 这里只把两类列出来，不去猜是哪一类（猜错就是新的错误归因）。
        return ('采样未过门禁',
                '采样分级 0：R̂/ESS/div 主观上越线（R̂≥1.05 / ESS≤100 / '
                'div>0.5%），或 φζ>1 超容忍、Pareto-k>0.7 超 10%、LOO 不可用',
                '先补 warmup/samples 重跑；若预算已足仍 grade=0，'
                '问题在模型基底或噪声水平，加预算救不回来')
    if g == 1:
        return ('只到「可用」档',
                '有 K 只到「可用」档（R̂<1.05/ESS>100），未达严格线'
                '（R̂≤1.01/ESS≥400/div=0）',
                '可试加大 warmup/samples；若补预算仍如此，说明该 K 本身欠拟合')
    if g == 2:
        return ('严格档但仍被规则剔除',
                '采样已达严格线（R̂/ESS/div 全部通过），被剔除的原因是'
                '物理有效性或 LOO 规则（φζ>1 超容忍 / Pareto-k>0.7 超 10% / '
                'LOO 不可用），**不是采样预算**',
                '加预算没用：要动的是模型基底、频窗或噪声口径')
    return ('状态未明', 'bmdrt 未给出可解释的状态/分级', '查看 bmdrt 六联图与 k_selection')


def _row_verdict(nm, p, winner, compare_label='未参与 K 比较（对照）'):
    """候选行标签：采样未过时把越线项写进去，别只给一句“未收敛”。"""
    unc = (bool(p.get('unconverged'))
           or str(p.get('selection_status') or '') == 'rejected')
    brief = _samp_brief(p)
    if nm == winner:
        if not unc:
            return '采纳'
        return (('采纳（采样未过：%s，仅相对最优）' % brief) if brief
                else '采纳（采样未过门禁，仅相对最优）')
    if str(p.get('selection_status') or '') == 'not_compared':
        return compare_label
    if unc:
        return (('未收敛对照（%s，不引用）' % brief) if brief
                else '未收敛对照（不引用）')
    return '候选'


def gate_candidate_rows(fits, ranking, chosen, na_error='', fam=None):
    """给 ranking 的每个候选行补 family/alt_k 与族级提示，返回新列表。

    纯展示层：不改 rmse/rwp/acf，不改 chosen，不触发重拟合。已有 alarm
    的保留（用「；」接上），避免覆盖残差告警。`fam` 是
    detect_spectrum_family 的结果：数据侧判 V 族不适用时，V 行一并标明。
    """
    ch_fam = name_family(chosen)
    fam_bad = bool(fam and fam.get('verdict') == 'caveat')
    out = []
    for row in ranking or []:
        r = dict(row)
        nm = r.get('model')
        fami = name_family(nm)
        r['family'] = fami
        notes = []
        if fami == 'V' and fam_bad:
            notes.append('数据侧判 V 族不适用（低频感抗尾 / 无完整弧峰，'
                         '见 reason），V 曲线只作对照，参数不宜引用')
        if r.get('verdict') != '采纳':
            if fami == 'V' and str(nm).startswith('BMDRT_K'):
                notes.append('同支 V 族 alt-K（bm_real 扫描中的其他 K 值），'
                             '不是单独假设；V 支的比较对象请用 winner 行')
            elif fami == 'NA' and ch_fam == 'V':
                notes.append('n/a 族候选：本表 chosen 来自 V 支，'
                             'n/a 支没有可用模型（见 reason）' if na_error
                             else 'n/a 族候选（RMSE 劣于 winner）')
        if fami and fami != ch_fam and ch_fam and not (fami == 'V' and fam_bad):
            notes.append(f'跨族：{ch_fam} 支胜出，本行为 {fami} 族参考')
        if notes:
            base = r.get('alarm')
            r['alarm'] = '；'.join(([base] if base else []) + notes)
        out.append(r)
    return out


def _na_failure_note(na_models, na_error):
    """n/a 支一个都没跑成时的说明串（空串表示正常）。"""
    if na_models and na_error:
        return (f'n/a 支（{"、".join(na_models)}）全部失败：{na_error}——'
                '本表只剩 V 支候选，跨族比较**没有发生**，chosen 只是 V 支内部的最优')
    return ''


#: 结构预检：Im Z / max|Z| 超过该阈值才算「有感抗」。与上游 bmdrt
#: bm_select.IND_TOL_SPEC 同值（REF: REFS_DIGEST §2.I ⑥）。
_IND_TOL_SPEC = 0.05
#: 低频感抗至少要几个点才认作真特征。上游没有下限，但短接谱（|Z|~50 mΩ）
#: 上 1–2 个噪声穿越会误触发；3 点是实测能把 AZ31（9–12 点）与噪声分开的
#: 保守下限。仍只是标注，不替用户拍板。
_IND_LO_MIN = 3


def detect_spectrum_family(f, z):
    """数据侧的族判据：V 族（串联 K 个 R‖Q 弧）到底能不能解释这条谱。

    自动判族在跨族合并那一步**只看 RMSE**，不看形状，所以「V 族没赢」和
    「V 族本就不该出现在这条谱里」在表里长得一模一样。这里补的是后者——
    只读数据，不读任何拟合结果。

    **主判据（2026-12-06 由上游 bmdrt 的 bm_select.voigt_can_represent 移植）**
    是确定性的分频段预检，不做拟合：

      · 感抗点 = `Im Z > 0.05·max|Z|`（只看正虚部）；
      · 分界 = 几何中频 `sqrt(f_min·f_max)`，不是物理阈值，只是把「低频
        吸附环」和「高频仪器电感」分开；
      · 低频有 ≥3 个感抗点 → `family='NA'`：V 族只有**串联** jωL（贡献
        ωL，高频大、低频小），结构上造不出低频 R∥L 环。AZ31 五个真实谱
        实测 0.01–0.373 Hz 有 9–12 个这样的点，上游 out/meta.json 也判 nested；
      · 只有高频感抗 → `family='V+L'`：V 挂 include_L 就能表达，**不是**改族
        理由（上游 `_voigt_excluded_only_by_L` 踩过这个坑：3E 谱误切 nested
        后 rms 10.38%，留在 voigt+L 只有 0.78%）。

    另保留两条形状启发式（容性占比、弧峰位置），只追加说明、不单独改 family。
    返回 dict(family='V'|'V+L'|'NA', verdict='ok'|'caveat', notes=[], stats={})。
    只在 reason/alarm 里标注，**不改 chosen**：结构上做不出 ≠ 拟合上不该选，
    真正胜出仍由采样门禁 + 跨族 ΔRMSE 保护决定。
    """
    f = np.asarray(f, float)
    z = np.asarray(z, complex)
    o = np.argsort(f)
    f, z = f[o], z[o]
    neg = -z.imag                      # -Im Z，容性为正
    n = len(f)
    out = dict(family='V', verdict='ok', notes=[], stats={})
    if n < 6:
        return out

    # ---- 主判据：确定性分频段预检 ----
    zmax = float(np.max(np.abs(z))) or 1.0
    fi = f[z.imag / zmax > _IND_TOL_SPEC]
    split = float(np.sqrt(f.min() * f.max()))
    lo, hi = fi[fi <= split], fi[fi > split]
    out['stats'].update(
        f_split=round(split, 4), n_ind_lo=int(lo.size), n_ind_hi=int(hi.size),
        f_ind_lo=([round(float(lo.min()), 4), round(float(lo.max()), 4)]
                  if lo.size else None),
        f_ind_hi=([round(float(hi.min()), 4), round(float(hi.max()), 4)]
                  if hi.size else None))
    if lo.size >= _IND_LO_MIN:
        out['family'] = 'NA'
        out['verdict'] = 'caveat'
        out['notes'].append(
            f'数据侧：低频感抗 {lo.min():.3g}–{lo.max():.3g} Hz（{lo.size} 点，'
            f'Im Z>{_IND_TOL_SPEC:.0%}·max|Z|，分界 {split:.3g} Hz）——'
            'V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；'
            '这条谱的 V 曲线只能作对照，参数不宜引用')
    elif hi.size:
        out['family'] = 'V+L'
        out['notes'].append(
            f'数据侧：高频感抗 {hi.min():.3g}–{hi.max():.3g} Hz（{hi.size} 点）'
            '可用 V 族的 include_L（串联 jωL）表达，不构成改族理由')

    # ---- 辅助形状启发式（不单独改 family） ----
    k = max(2, n // 3)
    frac_pos = float(np.mean(neg > 0))
    imax = int(np.argmax(neg))
    peak_in = 0 < imax < n - 1
    low_inductive = bool(np.mean(neg[:k] < 0) > 0.6 and
                         np.median(neg[:k]) < np.median(neg[-k:]))
    out['stats'].update(frac_im_pos=round(frac_pos, 3),
                        peak_at=('floor' if imax == 0 else
                                 'ceil' if imax == n - 1 else 'inside'),
                        f_peak=float(f[imax]), low_negz=bool(low_inductive))
    if frac_pos < 0.5:
        out['verdict'] = 'caveat'
        out['notes'].append(
            f'数据侧：全谱只有 {frac_pos*100:.0f}% 的点 -Im Z>0，多数点在感抗'
            '侧，V 族的容性弧假设前提不足')
    if not peak_in:
        out['verdict'] = 'caveat'
        out['notes'].append(
            f'数据侧：-Im Z 极大值落在频窗{"下" if imax == 0 else "上"}边缘'
            f'（f={f[imax]:.3g} Hz），窗内没有完整的弧峰，K 再叠加也只是在'
            '拟窗外尾巴')
    return out


def _vk_name(K, arc='ZARC', diff=None, with_L=False):
    return f"V-K{K}-{arc}" + (f"-{diff}" if diff else '') + ('-L' if with_L else '')


def _vk_circuit(K, arc='ZARC', diff=None, with_L=False):
    """标准电路串。L 写在串尾（'R + ARC + L'），与旧模板 T06/T13 写法一致，
    这样 `_canon_circuit` 判等才能认出它们是同一个电路（串联可交换）。"""
    a = ARC_TYPE[arc]
    s = 'R' + ''.join(f' + {a}' for _ in range(K))
    if diff:
        s += f' + {diff}'
    if with_L:
        s += ' + L'
    return s


def _vk_desc(K, arc='ZARC', diff=None, with_L=False):
    d = {'W': '半无限 Warburg', 'Ws': '有限长透射 Warburg(tanh)',
         'Wo': '有限长阻挡 Warburg(coth)'}
    s = f'Rs + {K}×{"R‖CPE" if arc == "ZARC" else "R‖C"}'
    if diff:
        s += ' + ' + d[diff]
    if with_L:
        s += ' + L'
    return s


def _register_vk(models):
    """bmdrt 同款 V 族：K=1..K_SCAN_MAX 个 ZARC 弧 × 扩散 {none,W,Ws,Wo} × L{无,有}。

    V-K* 的 bounds 是 callable(w, z)：每个弧的 Q 按当前频率窗口收窄，使
    τ_i=(R_i Q_i)^(1/n_i) 落在 [1/(2π f_max)/10, 1/(2π f_min)·10]（bmdrt tau
    先验 pad≈1 dec）。这样 ZARC 无法退化成纯电阻/纯电容去冒充 Rs 或 C。
    """
    made = []
    for K in range(1, K_SCAN_MAX + 1):
        for diff in (None, 'W', 'Ws', 'Wo'):
            for with_L in (False, True):
                nm = _vk_name(K, 'ZARC', diff, with_L)
                md = build_circuit(_vk_circuit(K, 'ZARC', diff, with_L),
                                   _vk_desc(K, 'ZARC', diff, with_L))
                md['circuit'] = _vk_circuit(K, 'ZARC', diff, with_L)
                md['K'] = K
                md['diffusion'] = diff
                md['with_L'] = with_L
                static_lo, static_hi = md['bounds']
                pn = md['param_names']
                q_idx = [i for i, p_ in enumerate(pn) if p_.startswith('Q')]
                # bm_topo 自动命名：Rs=串联，R1..RK=各弧（'Rs' 不匹配 R\d+）
                r_idx = [i for i, p_ in enumerate(pn) if re.fullmatch(r'R\d+', p_)]
                rs_idx = (pn.index('Rs') if 'Rs' in pn
                          else (pn.index('R1') if 'R1' in pn else None))
                # Q_i 窗口：τ=(R·Q)^(1/n) 落在 [1/(ω_max·10), 10/ω_min]，
                # R∈[1e-3,R_max]，n∈[0.3,1] 的包络 Q = τ^n/R
                # R_i 上界：≤ 10·max|Z|，防止用巨大 R + 极小 Q 伪装高频弧
                # Rs 下界：≥ 0.3·min(Re Z)，防止某个 ZARC 退化成纯电阻把 Rs 抢到 0
                def _bounds(w, z, _lo=list(static_lo), _hi=list(static_hi),
                            _qi=q_idx, _ri=r_idx, _rs=rs_idx):
                    lo, hi = list(_lo), list(_hi)
                    w = np.asarray(w, float)
                    w_min, w_max = max(float(np.min(w)), 1e-12), float(np.max(w))
                    zmax = max(float(np.max(np.abs(z))), 1e-9)
                    r_max = 10.0*zmax
                    # 2026-12-12：原来取 1%·max|Z|。宽频带谱（|Z| 跨 2.5 个数量级）
                    # 里，比 max|Z| 小两数量级的真弧会被顶在这条**人工**下界上，
                    # 再被 arc_at_lo 当「退化成短路」硬剔除，还连带把 rel_se 放大
                    # → 又撞 ±50% 门（实测 MoO3-环氧化-0.7V：R3=28.73 vs 下界 28.28，
                    # 六个 2.6–2.9% 的候选全灭）。降到 0.1%，退化保护仍由 arc_at_lo
                    # 与 BIC 惩罚承担。
                    r_min = 0.01*zmax        # 一个可见弧的电阻至少占 |Z| 的 1%
                    tau_lo, tau_hi = 1.0/w_max/10.0, 10.0/w_min
                    for i in _qi:
                        lo[i] = max(lo[i], tau_lo ** 0.3 / r_max)
                        hi[i] = min(hi[i], tau_hi / r_min)
                    for i in _ri:
                        lo[i] = max(lo[i], r_min)
                        hi[i] = min(hi[i], r_max)
                    if _rs is not None:
                        lo[_rs] = max(lo[_rs], 0.3*float(np.min(np.real(z))))
                        hi[_rs] = min(hi[_rs], r_max)
                    return (lo, hi)
                md['bounds'] = _bounds
                models[nm] = md
                made.append(nm)
    return made


def _register_rc(models):
    """纯电容弧（R‖C）：K=1,2 两条，补「数据本来就是理想电容」这一档。

    为什么必须单独加：ZARC 用 CPE 指数 n 描述弧的压扁程度，n 的上界就是 1.0
    ——理想电容正好是 n=1 的极限。碰到纯电容主导的谱，最优解必然是 n=1.000，
    而 decide 的硬门写的是 `0.32 < n < 0.98`，于是 BIC 最好的候选被自己判成
    「CPE 指数贴界（不可辨识）」，只剩一个欠拟合的候选过门。
    实测（PPT 四支路合成谱，Rwp 噪声底 0.29%）：V-K2-ZARC 的 n1=0.998/n2=1.000
    被贴界剔除，最后选中的 V-K1-ZARC-W 是 1.735%。有 RC 变体后，这种情况有
    一个 n 不参与、参数更少的等价模型可走。

    只补 K=1,2、不带扩散/感抗：RC 弧表达的就是「理想电容」这一档，再叠扩散或
    感抗只会让 R 与 C 互相抵消；K≥3 的纯电容谱在实测里还没出现过。
    """
    made = []
    for K in (1, 2):
        nm = _vk_name(K, 'RC')
        spec = _vk_circuit(K, 'RC')
        md = build_circuit(spec, _vk_desc(K, 'RC'))
        md['circuit'] = spec
        md['K'] = K
        md['diffusion'] = None
        md['with_L'] = False
        static_lo, static_hi = md['bounds']
        pn = md['param_names']
        c_idx = [i for i, p_ in enumerate(pn) if re.fullmatch(r'C\d+', p_)]
        r_idx = [i for i, p_ in enumerate(pn) if re.fullmatch(r'R\d+', p_)]
        rs_idx = (pn.index('Rs') if 'Rs' in pn
                  else (pn.index('R1') if 'R1' in pn else None))

        def _bounds(w, z, _lo=list(static_lo), _hi=list(static_hi),
                    _ci=c_idx, _ri=r_idx, _rs=rs_idx):
            lo, hi = list(_lo), list(_hi)
            w = np.asarray(w, float)
            w_min, w_max = max(float(np.min(w)), 1e-12), float(np.max(w))
            zmax = max(float(np.max(np.abs(z))), 1e-9)
            r_max = 10.0*zmax
            r_min = 0.01*zmax       # 与 _register_vk 同口径（见那里的注释）
            tau_lo, tau_hi = 1.0/w_max/10.0, 10.0/w_min
            for i in _ci:
                # n=1 时 C = τ/R，不需要 CPE 那种按 n∈[0.3,1] 取的包络
                lo[i] = max(lo[i], tau_lo/r_max)
                hi[i] = min(hi[i], tau_hi/r_min)
            for i in _ri:
                lo[i] = max(lo[i], r_min)
                hi[i] = min(hi[i], r_max)
            if _rs is not None:
                lo[_rs] = max(lo[_rs], 0.3*float(np.min(np.real(z))))
                hi[_rs] = min(hi[_rs], r_max)
            return (lo, hi)
        md['bounds'] = _bounds
        models[nm] = md
        made.append(nm)
    return made


VK_MODELS = _register_vk(MODELS) + _register_rc(MODELS)
# X 族：沿用 V 的 K 弧骨架，只把一个扩散元件嵌入第 1 弧（36 个基础模型）。
# 独立注册函数，不改 V 的定义/边界/默认池；族键见 FAMILY_MODELS。
X_MODELS = register_x_models(MODELS, build_circuit)
# 并列骨架（P 族）：同一节点挂三条以上支路、支路内还能再嵌套。V（串联）和
# n/a（两分支梯形）都画不出这种形状，见 lit_lib 的模块注释。
P_MODELS = register_p(MODELS, build_circuit)
# adr 是最简的 P（三支路平铺在一个节点），归 P 池；N 池只留真正的梯形。
MODELS['T15_bmdrt_adr']['family'] = 'P'
P_POOL = ['T15_bmdrt_adr'] + list(P_MODELS)
NA_NESTED = [m for m in NA_ALL if m != 'T15_bmdrt_adr']

# 手写基准（与 moo3_analysis 对齐，便于面板与脚本结果互认）
def _coth_over_s(s):
    """coth(s)/s，s→0 时用级数 1/s²+1/3 防 0/0（与 circuit_builder 同式）。"""
    s = np.asarray(s, dtype=complex)
    tiny = np.abs(s) < 1e-4
    ss = np.where(tiny, 1.0, s)
    with np.errstate(over='ignore'):      # tanh 内部 exp 中间量溢出，结果仍饱和到 ±1
        out = (1.0/np.tanh(ss))/ss
    if np.any(tiny):
        out = np.where(tiny, 1.0/np.where(tiny, s, 1.0)**2 + 1.0/3.0, out)
    return out


MODELS.update({
    'M1_Rs_RctCPE': dict(nparam=4,
        z=lambda w,p: p[0] + p[1]/(1+(1j*w*p[1]*p[2])**p[3]),
        unpack=lambda p: dict(Rs=p[0],Rct=p[1],Q=p[2],n=p[3]),
        init=lambda w,z: [np.min(z.real),np.ptp(z.real),1e-5,0.85],
        bounds=([0,1e-3,1e-12,0.3],[1e3,1e7,1e2,1.0]),
        circuit='R + ARC'),
    'M3_arc_W': dict(nparam=5,
        z=lambda w,p: p[0]+p[1]/(1+(1j*w*p[1]*p[2])**p[3])+p[4]/np.sqrt(1j*w),
        unpack=lambda p: dict(Rs=p[0],Rct=p[1],Q=p[2],n=p[3],sigma=p[4]),
        init=lambda w,z: [np.min(z.real),0.6*np.ptp(z.real),1e-4,0.85,100.0],
        bounds=([0,1e-3,1e-12,0.3,0],[1e3,1e7,1e2,1.0,1e6]),
        circuit='R + ARC + W'),
    # 有限长**阻挡式**（open）扩散：Z = R_W·coth(√(jωτ_D))/√(jωτ_D)，
    # 与 bm_diff.z_wopen、circuit_builder 的 Wo 同式。旧版这里误用 tanh
    # （那是透射式 Ws），名不符实，已修正。
    'M4_arc_Wo': dict(nparam=6,
        z=lambda w,p: (p[0] + p[1]/(1+(1j*w*p[1]*p[2])**p[3])
                       + p[4]*_coth_over_s(np.sqrt(1j*w*p[5]))),
        unpack=lambda p: dict(Rs=p[0],Rct=p[1],Q=p[2],n=p[3],sigma=p[4],tau_d=p[5]),
        init=lambda w,z: [np.min(z.real),0.5*np.ptp(z.real),1e-4,0.85,100.0,10.0],
        bounds=([0,1e-3,1e-12,0.3,0,1e-6],[1e3,1e7,1e2,1.0,1e6,1e6]),
        circuit='R + ARC + Wo'),
})
FALLBACK = 'M3_arc_W'

# 采纳门槛（decide 用）：过了数值门（硬门）≠ 能描述这条谱。
# chosen 若比「全池最优」（含被硬门剔除的候选）差太多，说明这条谱需要的结构
# 在数值上不可辨识——此时报「不可采纳」比硬报一个明显欠拟合的 K1 诚实。
# 案例 MoO3-环氧化-1V：K1 的 rwp_w 4.35%，K4 2.11%，但 K2/K3/K4 全被硬门
# 剔除（n 贴界、max_corr≈1、多起点 25%），K1 只是唯一幸存者。
ADOPT_RATIO = 1.5     # chosen 的 rwp_w 不得超过全池最优的 1.5 倍
ADOPT_DELTA = 0.8     # 且至少差 0.8 个百分点（防 0.2% vs 0.3% 这种量级误报）
# 中段（结构证据）侧翼门槛：全谱不差太多、但中段被侧翼碾压，同样算「结构缺失」。
# 案例 2EMC1-1_0200mA：V-K1-ZARC-L 全谱 8.543 vs V-K3-ZARC-L 8.111（只差 5%）
# 但中段 2.44 vs 1.21 = 2.0×——两端都被扩散/感抗吸收，K1 只是「够用」。
MID_FLANK_MIN_RATIO = 1.8   # 中段倍数
MID_FLANK_MIN_GAP = 0.5     # 绝对差（百分点），防 0.4% vs 0.2% 这种小量级
FRONT_RWP_DELTA = 0.3       # 侧翼全谱允许比 chosen 差多少（百分点）：太差的侧翼不算

MODEL_NAMES = list(MODELS)
MODEL_DESC = {n: MODELS[n].get('description', '') for n in MODELS}
MODEL_DESC.update({'M1_Rs_RctCPE': '手写单弧', 'M3_arc_W': '手写弧+扩散（回退）',
                   'M4_arc_Wo': '手写弧+有限扩散'})

# 旧名 → 新规范名（供结果表/导出/旧脚本对照）。T14 是混合弧，无单一新名。
ALIAS = {
    'M1_Rs_RctCPE': 'V-K1-ZARC', 'T03_RQ': 'V-K1-ZARC',
    'M3_arc_W': 'V-K1-ZARC-W', 'T04_RQ_W': 'V-K1-ZARC-W',
    'T05_RQ_Wo': 'V-K1-ZARC-Wo',
    'M4_arc_Wo': 'V-K1-ZARC-Wo',   # M4 已改为 coth（阻挡式），与 V-K1-ZARC-Wo 同式
    'T06_RQ_L': 'V-K1-ZARC-L',
    'T08_2RQ': 'V-K2-ZARC', 'T09_3RQ': 'V-K3-ZARC',
    'T10_2RQ_W': 'V-K2-ZARC-W', 'T11_2RQ_Wo': 'V-K2-ZARC-Wo',
    'T02_RC': 'V-K1-RC',
}
MODEL_CIRCUIT = {n: (MODELS[n].get('circuit') or MODELS[n].get('spec') or '')
                 for n in MODELS}

# 族级候选池
def _canon_circuit(s):
    """串联电路的规范形式：按顶层 ' + ' 拆分、排序、重拼，用于判等。

    串联元件可交换，'L + R + ARC' 与 'R + ARC + L' 是同一个电路；只拆顶层
    （并联型 n/a 电路的 '+' 都在括号内，不受影响）。
    """
    parts = [p.strip() for p in str(s or '').split(' + ')]
    return ' + '.join(sorted(p for p in parts if p))


V_LEGACY = ['M1_Rs_RctCPE', 'M3_arc_W', 'M4_arc_Wo'] + [n for n, _, _ in CATALOG]
_VK_CANON = {_canon_circuit(MODEL_CIRCUIT[n]) for n in VK_MODELS}
# 旧模板里与某个 V-K* 电路完全相同的（M1/T03→K1、M3/T04→K1-W、M4/T05→K1-Wo、
# T06/T13→K1-L、T08→K2、T09→K3、T10→K2-W、T11→K2-Wo）。这些只留在 V:legacy
# 供旧结果对名，不再进「全部」池——否则同一电路要拟合两遍。
V_LEGACY_DUP = [n for n in V_LEGACY if _canon_circuit(MODEL_CIRCUIT[n]) in _VK_CANON]
V_LEGACY_UNIQUE = [n for n in V_LEGACY if n not in V_LEGACY_DUP]
VK_SCAN = [n for n in VK_MODELS if not MODELS[n]['with_L']]      # K 扫描 × 扩散（无 L）
VK_NO_L = list(VK_SCAN)
V_ALL = list(dict.fromkeys(VK_MODELS + V_LEGACY_UNIQUE))
FAMILY_MODELS = {
    # 默认 V 族 = bmdrt 同款 K=1..4 个 ZARC 弧 × 扩散 {无, W, Ws, Wo}，16 个。
    # 早先这里只放 无/W 两档，于是最小二乘**根本不会去拟合 Wo**，用户在贝叶斯
    # 里看到 Wo 明显更好时，LS 却只能报 Ws/无扩散——候选池里就没有那个模型。
    # 四档一起进池的代价可以忽略：C4 剪枝会跳过同档高 K，实测 1V 谱 8 模型
    # 20.5 s、16 模型 21.8 s。含感抗的谱由 fit_spectrum 的 auto_L 自动补
    # V-K*-L（detect_L 命中才加，见该函数注释）
    'V': list(VK_SCAN),
    'V:kscan': VK_SCAN,
    'V:all': V_ALL,
    # 以下两族不进 UI 下拉（列表保持 3 个：V / NA / MIX），
    # 仅供旧结果对照与旧脚本显式调用。
    'V:legacy': V_LEGACY,
    'NA': list(NA_NESTED),
    'NA:all': list(NA_NESTED),
    # 跨族混池：最小二乘本来就接受任意模型列表（V-K* / 旧模板 / n/a 梯形
    # 的 BIC 可直接比，只是机制解释口径不同）。UI 原来按族单选，看不到这个
    # 能力；加一个显式族把两族同时摆进多选列表。
    'MIX': list(dict.fromkeys(V_ALL + NA_NESTED)),
    # X 族：弧内扩散连接拓扑（PALL/QSER/RSER × W/Ws/Wo × K1..4，36 个）。
    # 独立族；不塞进 V，避免改变 V 默认池的耗时与结果。
    'X': list(X_MODELS),
    # V+X 同池对照：V 的 K 扫描 + X 全部；用于同数据、同权重公平竞争。
    'VX': list(dict.fromkeys(VK_SCAN + X_MODELS)),
    # 并列骨架（P）：同一节点挂三条以上支路、支路内还能再嵌套。
    # adr（T15）是「最简的 P」——Qw ∥ Rct ∥ RL 三条支路平铺在一个节点上，
    # 结构上属于并列而不是梯形，所以它在 P 池里、不在 N 池里（`NA_ALL` 仍
    # 保留它，因为 bmdrt 的 n/a 族本来就是 adr + nested 两条腿，族判定要用）。
    'P': P_POOL,
    # 全池用 VK_SCAN（18，K=1–4 × 扩散四档 + 2 条 RC，不含 -L）而不是 V_ALL：
    # V_ALL 里的 32 个含 L 变体 + 4 个旧模板会让池子涨到 50+，单条谱 40 s 起；
    # 含感抗的谱由 auto_L 在 detect_L 命中时补 V-K*-L，效果一样但只在该补时补。
    # ALL 现在显式含 X；默认族仍是 V，ALL 仍不是默认入口。
    'ALL': list(dict.fromkeys(VK_SCAN + NA_NESTED + P_POOL + X_MODELS)),
}
# UI 下拉：S 串联（默认，key 仍叫 V，老脚本/会话快照都按这个 key 取）/ N 嵌套 /
# 跨族 / P 并列 / X 弧内扩散 / VX 弧外对弧内 / 全池。
# key 不改是为了兼容已存结果与旧脚本，只改显示名。
FAMILY_VISIBLE = ('V', 'NA', 'MIX', 'P', 'X', 'VX', 'ALL')
# 下拉框只有一行的宽度：标签只留「骨架 + 规模」，细节在框下面的 FAMILY_NOTES 里
# （原来把整句说明塞进 option，右侧被截成半句，看着像文字出框）。
FAMILY_LABELS = {
    'V': 'S 串联 · K=1–4 · 扩散四档 + RC',
    'V:kscan': 'S 串联 · 全扩散 K×4',
    'V:all': 'S 串联 · 全部（含旧模板 %d）' % len(V_LEGACY_UNIQUE),
    'V:legacy': 'S 串联 · 旧模板（对照）',
    'NA': 'N 嵌套 · 梯形 + 弧内扩散（%d）' % len(NA_NESTED),
    'NA:all': 'N 嵌套 · 全部（%d）' % len(NA_NESTED),
    'MIX': '跨族 · S + N（同池比较）',
    'P': 'P 并列 · 三/四支路（%d）' % len(P_POOL),
    'X': 'X 弧内扩散 · PALL/QSER/RSER（%d）' % len(X_MODELS),
    'VX': 'VX 对照 · V 弧外 + X 弧内（%d）' % len(FAMILY_MODELS['VX']),
    'ALL': '全池 · S + N + P + X（%d）'
           % len(FAMILY_MODELS['ALL']),
}

#: n/a 族的对外显示名：T15/T16 是内部编号，用户没法从名字验证电路长什么样。
#: key 不改——结果表、CSV、脚本都按 key 取，改动只影响显示。
NA_LABELS = {
    'T15_bmdrt_adr': 'adr（T15）· Qw∥Rct∥R∥L',
    'T16_bmdrt_nested2': 'nested-2（T16）· 两层梯形',
    'T17_bmdrt_nested1': 'nested-1（T17）· 单层梯形',
    'T18_bmdrt_nested3': 'nested-3（T18）· 三层梯形',
    'N-nested1-W': 'nested-1 + 弧内 W',
    'N-nested1-Ws': 'nested-1 + 弧内 Ws',
    'N-nested1-Wo': 'nested-1 + 弧内 Wo',
    'N-nested2-Qb': 'nested-2 + 最内层裸 CPE',
    'N-nested2-R': 'nested-2 · 最内层纯 R（7 参）',
}

#: NUTS 侧唯一没有模型定义的 n/a 拓扑（`bm_top` 只到 nested-2）。
#: 选「n/a 族 · 全部」时会在 `expand_models` 里被带进来，必须在贝叶斯入口
#: 剔除；最小二乘侧照旧可用。
_T18 = 'T18_bmdrt_nested3'
_T18_NUTS_NOTE = 'T18 三层不在贝叶斯档（bm_top 只到 nested-2），仅最小二乘可用'

# ---------------------------------------------------------------------------
# 参数计数（跨越两族比较与候选表共用，所以放在引擎层而不是 server）
# ---------------------------------------------------------------------------
#: params 里混着的元信息 / 别名 / 派生量，不算独立拟合参数。
#: 不剔掉它们，BIC 的 k·ln n 惩罚会虚高（T15 报 16、实为 7，惩罚差 43），
#: 而「复杂模型被 BIC 罚」正是候选表要展示的东西——不能罚错。
_CAND_META = {'K', 'W', 'R_inf', 's_rel', 'G', 'L_ad',
              'include_L', 'include_L_source', 'diffusion', 'diffusion_bmd',
              'diffusion_mode', 'sigma_mode', 'diffusion_scan',
              'selection_status', 'grade', 'elpd', 'elpd_diff', 'candidate',
              'k_forced', 'ls_k_hint', 'auto_mechanism'}
#: 真·电路参数的键名（白名单）：params 里只存元信息时（BMDRT_*）兜底用
_CAND_PARAM_RE = re.compile(
    r'^(Rs|R\d+|Q\d*|n\d*|Rct|R_ad|tau_ad|Aw|Rw|Rws\d*|Rwo\d*|'
    r'taus\d*|taud\d*|sigma\d*|L\d*)$')


def n_free_params(params, model=''):
    """数真正独立的拟合参数。

    三种来源，按可靠度取：
      1. 拟合时直接落的 `k = len(p)`（新结果才有，最准）；
      2. `MODELS[model]['nparam']`——电路结构声明的个数（扩散项 Aw/sigma 与
         顶层 L 不一定在内，按 params 补）；
      3. 贝叶斯/BMDRT 的 params 只有元信息，按 V 族结构算：`1+3K+扩散+L`；
      4. 再不行才数白名单键名。
    元信息与别名（`R_inf≡Rs`、`W≡R1`、`G`、`L_ad`）一律不计。

    2026-12-06 从 `server` 移到引擎层：跨族简约保护（`_merge_bmdrt_families`
    的 na_margin）以前用 `len(params)` 当 k，而两族的 params 键数口径根本
    不同——LS 分支的 T15 只有 8 个键且含派生量 G/L_ad（少算），后验分支的
    T15 是 11–12 个键且含扩散/σ/元信息（多算）。同一个模型在两支里 k 不同，
    「n/a 多几个参数」这句话本身就不成立。现在两条路径共用一个口径。
    """
    params = params or {}
    if params.get('k') is not None:
        try:
            return int(params['k'])
        except (TypeError, ValueError):
            pass
    diff = str(params.get('diffusion_bmd')
               or params.get('diffusion') or 'None').lower()
    has_diff = diff not in ('none', 'null', '')
    # 扩散项吃几个参数，看参数名而不是看标签：`W` 只有 σ（或 Aw）一个，
    # `Ws`/`Wo` 有 R+τ 两个。标签（diffusion_bmd）与实际结构不一定一致，
    # 例如 OER 的 BAYES_V_K1_W 标着 Ws，但参数里只有 Aw。
    if any(re.fullmatch(r'(Rws|Rwo|taus|taud)\d*', str(kk))
           for kk in params):
        d_extra = 2
    else:
        d_extra = 1 if has_diff else 0
    md = MODELS.get(model)
    if md is not None:
        k = int(md['nparam'])
        # MODELS 的 nparam 是裸电路；扩散系数 Aw 与顶层 L 另外算
        if d_extra == 1 and 'Aw' in params:
            k += 1
    elif 'K' in params:
        try:
            nk = max(1, int(round(float(params.get('K') or 1))))
        except (TypeError, ValueError):
            nk = 1
        k = 1 + 3 * nk + d_extra
    else:
        k = sum(1 for nm, v in params.items()
                if nm not in _CAND_META and not isinstance(v, bool)
                and isinstance(v, (int, float, np.integer, np.floating))
                and _CAND_PARAM_RE.match(nm))
    if float(params.get('include_L') or 0):
        k += 1
    return max(1, k)


def _fallback_for(models):
    """全 n/a 候选时不混进 V 族 M3：回退用 T15（或候选中的首个 n/a 模型）。"""
    ms = list(dict.fromkeys(models or FAMILY_MODELS['V']))
    if ms and all(m in NA_ALL for m in ms):
        return 'T15_bmdrt_adr' if 'T15_bmdrt_adr' in ms else ms[0]
    if FALLBACK in ms:
        return FALLBACK
    # 回退模型不在候选池里（V:all 已剔除重复旧模板、或池里只有 V-K*）：
    # 取池内最简单的那个（K 最小、名字最短），与 bmdrt「退到最小 K」同口径。
    return min(ms, key=lambda m: (_k_of(m) or 99, len(m))) if ms else FALLBACK


def expand_models(tokens):
    """族键 → 具体模型名；单个模型名原样保留。

    注意 `tokens is None` 才回落默认族：**空列表是"不要任何模板"**，
    不能当成"没指定"。自定义电路只在面板填了电路串、一个模板都没勾时会
    传 []——若这里回落成 V 族，就会把 8–12 个模板一起跑（慢几十秒）。
    """
    if tokens is None:
        tokens = FAMILY_MODELS['V']
    out = []
    for tok in tokens:
        key = next((k for k in FAMILY_MODELS if k.lower() == tok.lower()), tok)
        if key in FAMILY_MODELS:
            out.extend(FAMILY_MODELS[key])
        else:
            out.append(tok)
    return list(dict.fromkeys(out))


def _auto_starts(nparam):
    """起点数按参数量自适应：4 参 12 个、7 参 9 个、10+ 参 8 个。

    实测（0.7V 大 Rct 谱，K3/K4-W）：8 起点与 16 起点收敛到同一 Rwp，
    耗时降到 1/3。参数越多，单起点越贵，收益递减。

    注意这只是**上限**：`fit_one` 现在会提前停止（见 EARLY_STOP_TOL），
    实测 126 个 V-K* 候选全部在跑到一半以内就停了。
    """
    return int(max(8, min(12, 16 - nparam)))


# ---------------------------------------------------------------------------
# 数值稳健性升级（2026-12-11，与 EIS Battery Intelligence 口径对齐）
#   * 权重地板改成相对 |Z|：不再把 1e-3 Ω 硬编码进目标函数（换单位不改目标）
#   * 正参数在对数空间拟合：Q/R 跨数量级时，默认 2-point 的绝对步长会远大于
#     Q 本身，导数几乎估不出来；log10 后 y~O(1–20)，步长与量纲无关。
#   * 显式中心差分 jac + 缓存：比 scipy 默认前向差分稳，且 fun/jac 同点复用。
#   * 协方差走 SVD/pinv：病态时不再静默变成 NaN，弱可辨识方向单独标记。
#   * 争议谱 DE 复核：仅在 top2 打平且诊断冲突时做，默认不增加常规耗时。
#
# 三个环境开关供 A/B 与回退（默认全开）：
#   BMDRT_FIT_LOGSPACE=0  关 log 参数化
#   BMDRT_FIT_EXPLICIT_JAC=0  关显式 jac（退回 scipy 2-point）
#   BMDRT_FIT_DE_CHECK=0  关争议谱 DE 复核
# ---------------------------------------------------------------------------
WEIGHT_FLOOR_REL = 1e-12
JAC_REL_STEP = 1e-5
LOGSPACE_FIT = os.environ.get('BMDRT_FIT_LOGSPACE', '1') != '0'
EXPLICIT_JAC = os.environ.get('BMDRT_FIT_EXPLICIT_JAC', '1') != '0'
DE_GLOBAL_CHECK = os.environ.get('BMDRT_FIT_DE_CHECK', '1') != '0'

# ---------- 统一结果元数据（P2）----------
_SOURCE_COMMIT = None


def source_commit():
    """当前代码版本；可用 BMDRT_FIT_COMMIT 覆盖，失败时返回 unknown。"""
    global _SOURCE_COMMIT
    if _SOURCE_COMMIT is None:
        _SOURCE_COMMIT = os.environ.get('BMDRT_FIT_COMMIT') or 'unknown'
        if _SOURCE_COMMIT == 'unknown':
            try:
                # 向上逐级找 .git，只在确实是源码仓库时才起 git 子进程。
                # 安装版 app 目录（以及拷贝出的绿色版）没有 .git；原先无条件
                # 执行 git.exe 会在 pythonw 下弹出控制台窗口——首次拟合时闪一下。
                root = None
                p = os.path.dirname(os.path.abspath(__file__))
                for _ in range(8):
                    if os.path.exists(os.path.join(p, '.git')):
                        root = p
                        break
                    q = os.path.dirname(p)
                    if q == p:
                        break
                    p = q
                if root is not None:
                    kw = dict(cwd=root, capture_output=True, text=True,
                              timeout=2, stdin=subprocess.DEVNULL)
                    if os.name == 'nt':
                        kw['creationflags'] = getattr(
                            subprocess, 'CREATE_NO_WINDOW', 0)
                    _SOURCE_COMMIT = subprocess.run(
                        ['git', 'rev-parse', 'HEAD'], **kw
                    ).stdout.strip() or 'unknown'
            except Exception:                      # pragma: no cover
                _SOURCE_COMMIT = 'unknown'
    return _SOURCE_COMMIT


def _parameter_mapping(m):
    """权威参数映射：参数名→索引、普通/特殊弧、扩散参数。"""
    pn = [str(x) for x in (m.get('param_names') or [])]
    index = {nm: i for i, nm in enumerate(pn)}
    if len(index) != len(pn):
        raise ValueError(f'参数名重复：{pn}')
    arcs = sorted({int(k[1:]) for k in pn
                   if re.fullmatch(r'R\d+', k)
                   and f'Q{k[1:]}' in index and f'n{k[1:]}' in index})
    is_x = m.get('family') == 'X'
    special = int(m['special_arc']) if is_x and m.get('special_arc') else None
    normal = ([int(i) for i in (m.get('normal_arcs') or [])] if is_x
              else [i for i in arcs if i != special])
    diff = [nm for nm in pn
            if re.fullmatch(r'(?:sigma|Rws|Rwo|taus|taud|Rw|Aw)\d*', nm)]
    return dict(param_names=pn, index=index, normal_arcs=normal,
                special_arc=special, diffusion_params=diff)


def _result_meta(model_name, m, n_starts=None, decision=None):
    """所有拟合结果共用的权威元数据；旧字段保留，增量添加本字段。"""
    mapping = _parameter_mapping(m)
    cfg = dict(engine='ls', n_starts=int(n_starts or 0),
               logspace=bool(LOGSPACE_FIT),
               explicit_jac=bool(EXPLICIT_JAC),
               de_check=bool(DE_GLOBAL_CHECK),
               weight_floor_rel=float(WEIGHT_FLOOR_REL),
               jac_rel_step=float(JAC_REL_STEP),
               early_stop_tol=float(EARLY_STOP_TOL),
               early_min_starts=int(EARLY_MIN_STARTS),
               k_scan_max=int(K_SCAN_MAX))
    return dict(canonical_model=str(model_name or m.get('name') or ''),
                circuit_spec=str(m.get('circuit') or m.get('spec') or ''),
                topology=m.get('topology'),
                diffusion_type=m.get('diffusion'),
                K=int(m['K']) if m.get('K') is not None else None,
                parameter_mapping=mapping,
                convergence=None, decision=decision,
                source_commit=source_commit(),
                fitting_config=cfg)


def legacy_result_meta(model, params):
    """旧 X 结果兼容：按显式 legacy 映射转成规范参数名与元数据。

    绝不按新编号直接解释旧结果；扩散参数不参与弧号重映射。
    非 X 或没有 legacy 元数据时返回 (原样 params, None)。
    """
    md = MODELS.get(model) or {}
    leg = md.get('legacy') or {}
    if md.get('family') != 'X' or not leg:
        return params, None
    mapping = dict(leg.get('param_map') or {})
    # 'spec' 是电路串元数据，不属于元件参数，不参与参数名映射；
    # 'source_commit' 是历史来源证据（上面已单独读取），同样不进参数表。
    mapped = {}
    for k, v in (params or {}).items():
        if k in ('spec', 'source_commit'):
            continue
        mapped[mapping.get(k, k)] = v
    meta = _result_meta(model, md, decision=None)
    meta['circuit_spec'] = str(leg.get('circuit') or '')
    meta['legacy'] = True
    meta['legacy_param_map'] = mapping
    # 来源语义（2026-12-14 审查）：旧结果不是当前代码拟合出来的，
    # 不得把当前运行代码的 source_commit 冒充成旧拟合的代码版本。
    # 原始记录里带历史 commit 证据时原样保留；没有证据就写 unknown。
    # 当前转换程序版本另记在 meta_generated_by 字段，不与拟合来源混淆。
    _hist = (params or {}).get('source_commit') if isinstance(params, dict) else None
    meta['source_commit'] = str(_hist) if _hist else 'unknown'
    meta['meta_generated_by'] = source_commit()
    return mapped, meta


def _weights_for_z(z):
    """按 |Z| 归一化的权重，下限是 max|Z| 的相对量，不含绝对单位。"""
    zmax = float(np.max(np.abs(z))) if np.size(z) else 0.0
    floor = max(zmax * WEIGHT_FLOOR_REL, np.finfo(float).tiny)
    return 1.0/np.maximum(np.abs(z), floor)


def _cpe_index_name(name):
    """CPE 指数保持线性：n / n1 / n2 / n_b …，不取 log10。

    2026-12-12：原正则 `n\d*` 漏掉 N-nested2-Qb 的 `n_b`（下标带下划线），
    于是那条支路的 CPE 指数既不进 log 参数化、也不进 decide 的贴界门
    （`Q_b` 却因为 startswith("Q") 被 q_bound 覆盖，Q 有门 n 没有）。
    """
    return bool(re.fullmatch(r'n_?[A-Za-z0-9]*', str(name)))


def _param_transform(m, lo, hi, enabled=True):
    """构造 (mask, encode, decode, lo_e, hi_e)。

    只有下界 >0 且不是 CPE 指数的参数取 log10；Rs（lo=0）、σ（lo=0）与
    n 都在原空间，避免 log(0) 与指数语义被改写。
    """
    lo = np.asarray(lo, float); hi = np.asarray(hi, float)
    pn = list(m.get('param_names') or [])
    mask = np.array([
        bool(enabled and lo[i] > 0 and hi[i] > lo[i]
             and (i >= len(pn) or not _cpe_index_name(pn[i])))
        for i in range(len(lo))
    ], bool)

    def encode(x):
        y = np.asarray(x, float).copy()
        if mask.any():
            y[mask] = np.log10(np.maximum(y[mask], 1e-300))
        return y

    def decode(y):
        x = np.asarray(y, float).copy()
        if mask.any():
            x[mask] = 10.0 ** x[mask]
        return x

    return dict(mask=mask, encode=encode, decode=decode,
                lo_e=encode(lo), hi_e=encode(hi))


# ---------------------------------------------------------------------------
# 多起点提前停止（LS 提速的主要来源）
#
# 为什么：cProfile 一条 K4 候选（13 参）21.9s 里 16.9s（77%）在 scipy 的
# 数值 Jacobian（每次约 nparam+1 次正演，共 122k 次 resid）；单次正演只要
# 0.125 ms。也就是说「优化本身不贵，估 Jacobian 贵」，减起点是最直接的杠杆。
#
# 判据：跑够 EARLY_MIN_STARTS 个起点之后，若
#       best_cost ≤ (1+EARLY_STOP_TOL) × 次优起点 cost
# 就停——剩下的起点只是在重复同一个盆地。
# 实测（42 条合成谱 × K2/K3/K4 共 126 个候选）：**全部**在 4–6 个起点内满足，
# 起点使用率中位 50%，估算总耗时 336s→167s（省 50%）。
# 注意 `frac_best` 的口径随之变化：它变成「已跑起点里落在最优 1% 内的比例」，
# 分母不再是全部起点数，注释见 out.update 处。
EARLY_STOP_TOL = 0.02     # best 领先次优 2% 即视为已找到
EARLY_MIN_STARTS = 4      # 至少跑这么多个起点才允许停
# 早停的第二个前提：best 的残差本身得够好。只看「几个起点收敛到同一个解」
# 会把「一起掉进同一个坏盆地」误判成「已找到最优」——P/N 族多支路，坏盆地的
# 吸引域比好盆地大得多。实测 P-3branch 拟合 L4 三支路：8 个起点里 6 个落到
# 11.0%，只有 2 个到 0.315%，早停在第 4 个就锁死了坏解，结果完全取决于种子
# （seed 102/103/104 全错，其余全对）。加这条后残差 >3% 的候选必须跑满起点。
EARLY_STOP_RWP = 0.03


def _rwp_of_cost(cost, wsum2):
    """least_squares 的 cost（0.5·Σ|r|²）→ 加权相对残差，与 rwp_w 同源。

    resid 就是 (Zm−Z)·wt，所以 Σ|e·wt|² = 2·cost。而
        rwp_w = sqrt(mean|e·wt|²) / sqrt(mean|Z·wt|²)
              = sqrt(Σ|e·wt|² / Σ|Z·wt|²)        （同乘 N，分子分母抵消）
    故 rwp_w = sqrt(2·cost / wsum2)，wsum2 = Σ|Z·wt|² = Σ max(1, |Z|/floor)²。

    ---- 为什么不再用 Σ|Z|² 当分母（2026-12-12 修）----
    旧式 `sqrt(2·cost / Σ|Z|²)` 的分母与优化目标不同源：cost 里除了 wt²
    （=1/max(|Z|,floor)²，量级 1e-2~1e-6），分母又是 Σ|Z|²（1e2~1e6），
    双重压低。实测 5 类真实 EIS 形状里 4 类恒 < 0.03：
        普通单弧 0.0245%（真值 7.06%）、高阻 0.0002%（真值 588%）、
        多弧三支路 0.0063%（真值 11.29%）、扩散 W 0.0245%（真值 7.06%）
    ⇒ EARLY_STOP_RWP=0.03 这道门从未生效，早停实际只看「best 领先次优 2%」。

    新式与 rwp_w 只差分母：wsum2 ≥ Σ wt²（因 wt ≤ 1/floor），所以本函数
    ≥ rwp_w，是**保守**方向——宁可多跑起点，不会在残差还大时误停。
    """
    return float(np.sqrt(max(2.0 * float(cost), 0.0) / max(float(wsum2), 1e-30)))


# ---------------------------------------------------------------------------
# BIC 前瞻剪枝（lookahead）：在拟合之前就砍掉「数学上追不上」的更高 K
#
# 为什么：42 条合成谱上 K4 档 0/24 条能打平 BIC，却吃掉 56% 的耗时
# （181s / 322s，K4-ZARC-Wo 单条就要 50s）。换句话说是「花一半时间证明它没用」。
#
# 判据是纯数学的，不是经验阈值：n 个残差点、多 dk 个参数时，
#     BIC_new <= BIC_old  ⟺  rms_new/rms_old <= exp(-dk·ln(n)/n)
# n=122（61 点 ×2）、一档 ZARC 多 3 参 → 0.8886，即 rms 至少要降 11.1%。
# 若某档实测改善已经低于这条线，那么参数更多的下一档不可能靠 rms 赢回惩罚
# （实测：K2→K3 中位改善仅 1.5%、K3→K4 仅 0.2%），直接跳过。
#
# 两条安全边界（缺一条就会有误伤）：
#   1. **K>=3 才判**。K1→K2 是「有没有第二个弧」的定性问题，改善常在 8–10%
#      这条线附近波动（case 19：9.8% 但 ΔBIC=+9.3 真的更优），不能剪。
#   2. **DRT 峰数 >= 3 不剪**。多峰是「存在多弧真结构」的独立证据；K_true=3
#      的 3 条误伤案例 n_pk 全是 3–4，其余被安全剪掉的 n_pk 多在 1–2。
# 满足这两条后：42 条谱剪 13 条、**误伤 0**，省约 17% 耗时。
#
# 为什么不做更激进的版本：把边界 2 去掉能省 56%，但会误伤 3 条真 K=3 的谱
# ——那正是「判断力」本身，不能拿它换速度。
LOOKAHEAD_MIN_K = 3        # 只对 K>=3 判（K1→K2 是定性问题，不剪）
LOOKAHEAD_MIN_PEAKS = 3    # DRT 峰数达到这个数就不剪（多弧真结构证据）


def _bic_plateau(dk, n):
    """多 dk 个参数时，rms 要降到原来的多少倍才能不输 BIC。

    推导：BIC = n·ln(RSS/n) + k·ln(n)，RSS ∝ rms²，故
          ΔBIC = 2n·ln(rms_new/rms_old) + dk·ln(n) <= 0
          ⟹ rms_new/rms_old <= exp(-dk·ln(n)/(2n))
    注意这里的 rms 是**相对残差**（已除以 |Z|），RSS 口径下要乘 2 回来，
    即分母是 2n —— 与 decide() 里 `bic = n*log(cost*2/n)+k*log(n)` 同一口径。
    """
    return float(np.exp(-dk*np.log(max(n, 2))/(2.0*max(n, 2))))


def _lookahead_stop(fits, n_pts, peaks):
    """返回（要跳过的最大 K, 说明）——没有该剪的档时返回 (None, '')。

    只在某个 K 档**全部变体都跑完**之后调用一次：拿该档最好 rms 与上一档
    最好 rms 比。低于 plateau 说明这一档已经在白捡参数，更大的 K 更追不上。
    """
    if not fits:
        return None, ''
    best = {}                                   # K → 该档最好 rms
    for nm, ft in fits.items():
        k = _k_of(nm)
        if k is None or ft.get('p') is None or ft.get('skipped'):
            continue
        # 用不加权 rmse：plateau 阈值 0.7 是按这个尺度标定的。2026-12-12 试过换成
        # rmse_w（理由是「BIC 用加权」，但 plateau 是**相对改善**、与绝对权重无关），
        # 结果剪枝明显变钝——case27 从跑 12 个模型涨到 16 个、单谱 7.0s→20.3s，
        # 42 谱总耗时 330s→579s，而命中率一点没变。改回 rmse。
        r = ft.get('rmse')
        if not (r is not None and np.isfinite(r) and r > 0):
            continue
        if k not in best or r < best[k]:
            best[k] = r
    if len(best) < 2:
        return None, ''
    n_pk = len(peaks) if peaks else 0
    if n_pk >= LOOKAHEAD_MIN_PEAKS:
        return None, ''
    ks = sorted(best)
    # 从最高档往回找第一个「改善已低于 plateau」的档
    for k in ks:
        if k < LOOKAHEAD_MIN_K:
            continue
        prev = [q for q in ks if q < k]
        if not prev:
            continue
        kp = max(prev)
        dk = 3*(k - kp)                          # 每档 ZARC = R/Q/n 三参
        plateau = _bic_plateau(dk, n_pts)
        if best[k]/best[kp] > plateau:
            return k, ('BIC 前瞻：K%d 档最好 rms 只比 K%d 好 %.1f%%'
                       '（打平线需 %.1f%%），更高的 K 不可能追回 BIC 惩罚'
                       % (k, kp, 100*(1 - best[k]/best[kp]),
                          100*(1 - plateau)))
    return None, ''


def _diag_from_p(md, p, w, z, lo, hi, cost, n, k):
    """给定一个解 p，算全部「参数可信度」诊断（Jacobian / 协方差 / 贴界）。

    2026-12-12 从 fit_one 里抽出来，供 `_de_check_top` 复用：DE 复核替换解后
    原先只重算 BIC/Rwp/band，`rel_se / max_corr / q_bound / arc_at_lo / ci95`
    还是**旧解**的——硬门（R 标准误 ±50%、CPE 贴界、弧贴界）于是拿错标尺判
    新解，可能出现「更优解被旧诊断判死」或「病态新解被旧诊断放行」。
    这里只依赖 (模型定义, p, 数据, 上下界)，与优化过程无关，两条路径共用。
    """
    p = np.asarray(p, float)
    lo = np.asarray(lo, float); hi = np.asarray(hi, float)
    pn = list(md.get('param_names') or [])
    wt = _weights_for_z(z)
    d = dict(rel_se={}, corr_top=None, max_corr=np.nan, cond_number=np.inf,
             q_bound=False, rs_at_lo=False, arc_at_lo=[],
             identifiable=[True]*len(p), ci95=[None]*len(p),
             ci_outside=[False]*len(p))
    if len(p) == 0:
        return d

    def resid(vec):
        with np.errstate(all='ignore'):
            r = (md['z'](w, vec)-z)*wt
        r = np.concatenate([r.real, r.imag])
        return r if np.all(np.isfinite(r)) else None

    # 诊断用的 Jacobian 直接在**物理参数**上做中心差分（不从 best.jac 换算：
    # log 参数化的链式因子容易把量级弄反）。步长相对 + **绝对下限**：参数恰好
    # 落在 0（Rs 贴 0、L=0）时 max(|p|, 1e-30) 会把 h 压到 1e-35，差分恒为 0，
    # 该方向梯度与标准误全变 0——2026-12-12 实测 Rs=0 时 Δ|Z| 精确为 0。
    jac = np.empty((2*len(z), len(p)), float)
    for j in range(len(p)):
        # 步长必须跟着参数自己的量级走：物理空间里 Q~1e-5 F、L~1e-4 H，用
        # max(|p|, 1.0) 会给出 h=1e-5 —— 对 Q 就是 100% 的步长，中心差分直接
        # 跨出线性区，rel_se/max_corr 全失真（2026-12-12 实测它把 42 谱基准里
        # 3 条本该 K2 的判成 K1-Ws）。只有参数恰为 0（Rs=0/L=0/σ=0）时给一个
        # 绝对小步长，那才是老代码真正会塌成 1e-35 的情形。
        h = JAC_REL_STEP*abs(p[j]) if abs(p[j]) > 0 else 1e-6
        pp = p.copy(); pm = p.copy()
        pp[j] = min(max(p[j]+h, lo[j]), hi[j])
        pm[j] = min(max(p[j]-h, lo[j]), hi[j])
        den = float(pp[j]-pm[j])
        if den == 0.0:
            jac[:, j] = 0.0
            continue
        rp, rm = resid(pp), resid(pm)
        if rp is None or rm is None:
            jac[:, j] = 0.0
            continue
        jac[:, j] = (rp-rm)/den

    # Q 贴界：按该参数**实际** lo/hi（V-K* 的 Q 边界是数据相关的），对数空间
    # 离两端 <2% 即判贴界
    def log_bound(i, v):
        l, h = lo[i], hi[i]
        if not (l > 0 and h > l):
            return False
        lq, hq = np.log10(l), np.log10(h)
        lv = np.log10(max(v, 1e-300))
        return (lv-lq)/(hq-lq) < 0.02 or (hq-lv)/(hq-lq) < 0.02

    d['q_bound'] = any(log_bound(i, p[i]) for i, nm_ in enumerate(pn)
                       if nm_.startswith('Q') or nm_.startswith('Qw'))
    d['rs_at_lo'] = (bool(p[0] <= lo[0]*1.02)
                     if (pn and pn[0] in ('R1', 'Rs')) else False)
    arc_lo = []
    for i, nm_ in enumerate(pn):
        if not re.fullmatch(r'R[0-9]+', str(nm_)):
            continue
        if not (lo[i] > 0 and hi[i] > lo[i]):
            continue
        if float(p[i]) <= lo[i]*1.02:
            arc_lo.append(nm_)
    d['arc_at_lo'] = arc_lo

    if len(pn) != len(p):
        return d                     # 参数名对不上时只给贴界结论，不算协方差
    try:
        # 协方差前先按参数幅值缩放（等价于在相对误差尺度上做 SVD），否则
        # Q~1e-12 的列会让 pinv 把整个 Q 方向当数值噪声截掉。
        pscale = np.maximum(np.abs(p), 1e-30)
        Js = jac*pscale[None, :]
        _, sv, _ = np.linalg.svd(Js, full_matrices=False)
        d['cond_number'] = (float(sv[0]/max(sv[-1], 1e-300))
                            if len(sv) and sv[0] > 0 else np.inf)
        C_s = np.linalg.pinv(Js.T@Js, rcond=1e-12)
        C = C_s*np.outer(pscale, pscale)      # (Js^T Js)^-1 = D^-1 (J^T J)^-1 D^-1
        sd = np.sqrt(np.maximum(np.diag(C), 0.0))
        R = np.nan_to_num(C/np.maximum(np.outer(sd, sd), 1e-300), nan=0.0)
        d['max_corr'] = float(np.max(np.abs(R-np.eye(len(R)))))
        # 线性化协方差乘残差方差 sigma^2=2*cost/(n-k) 才是参数方差
        s2 = 2.0*float(cost)/max(n-k, 1)
        d['rel_se'] = {nm_: float(np.sqrt(max(C[ii, ii], 0.0)*s2)
                                  / max(abs(p[ii]), 1e-30))
                       for ii, nm_ in enumerate(pn)}
        dof = max(n-k, 1)
        tq = float(student_t.ppf(0.975, dof))
        for ii in range(len(p)):
            lo_b = float(lo[ii]) if ii < len(lo) else 0.0
            hi_b = float(hi[ii]) if ii < len(hi) else np.inf
            half = tq*float(np.sqrt(max(C[ii, ii], 0.0)*s2))
            d['ci95'][ii] = (p[ii]-half, p[ii]+half)
            if lo_b > 0 and (d['ci95'][ii][0] < lo_b or d['ci95'][ii][1] > hi_b):
                d['ci_outside'][ii] = True
        d['identifiable'] = [
            not (d['rel_se'].get(nm_, np.nan) > 0.5
                 or any(abs(R[ii, jj]) > 0.995
                        for jj in range(len(pn)) if jj != ii))
            for ii, nm_ in enumerate(pn)]
        Rz = np.abs(R - np.eye(len(R)))
        ia, ib = np.unravel_index(int(np.argmax(Rz)), Rz.shape)
        d['corr_top'] = (pn[ia], pn[ib], float(Rz[ia, ib]))
    except Exception:
        d['max_corr'] = np.nan
    return d


def fit_one(w, z, model, n_starts=None, seed=0, diag=True, p0_extra=None,
            progress=None):
    """单模型多起点拟合。

    `progress(k, kt)`：每跑完一个起点调一次（k 已完成数，kt 计划起点数）。
    面板用它把「这条谱跑到哪了」实时报给前端——此前前端只能拿到"完成几条"，
    单条谱要跑十几秒，进度条只能靠固定节拍的假爬升顶着，看着像卡死。
    """
    m = MODELS[model]
    # bounds 可以是静态列表，也可以是 callable(w, z)——V-K* 用它把每个弧的
    # 时间常数窗口收窄到频率窗口附近（bmdrt 的 tau 先验范围），否则 ZARC 会在
    # n→1、τ→0 处退化成纯电阻，把 Rs 抢到 0，参数不可解读。
    b = m['bounds'](w, z) if callable(m['bounds']) else m['bounds']
    lo = np.array(b[0]); hi = np.array(b[1])
    wt = _weights_for_z(z)
    # wsum2=Σ|Z·wt|²，供 _rwp_of_cost 用，保证早停门槛与 rwp_w / BIC 同源。
    _wsum2 = float(np.sum(np.abs(z * wt) ** 2))
    # 2026-12-11：正参数默认进 log10 空间优化（见 _param_transform 注释）。
    # 对外口径不变：p、all_starts_p、warm 解都存解码后的物理参数，
    # 只有优化器内部看到编码向量。
    tf = _param_transform(m, lo, hi, enabled=LOGSPACE_FIT)
    mask = tf['mask']
    lo_e, hi_e = tf['lo_e'], tf['hi_e']
    def resid_phys(p):
        with np.errstate(all='ignore'):
            r = (m['z'](w, p)-z)*wt
        r = np.concatenate([r.real, r.imag])
        if not np.all(np.isfinite(r)):
            raise FloatingPointError('电路预测包含非有限值')
        return r
    cache = {}
    def _cache_get(y):
        y = np.asarray(y, float)
        if cache.get('y') is not None and y.shape == cache['y'].shape \
                and np.array_equal(y, cache['y']):
            return cache['r'], cache['J']
        r = resid_phys(tf['decode'](y))
        cache.update(y=y.copy(), r=r)
        if EXPLICIT_JAC:
            J = np.empty((r.size, len(y)), float)
            for i in range(len(y)):
                # 相对步长 + 小下限：编码空间 y 恰为 0（log 参数取值恰为 1）时
                # max(|y|,1e-30) 会把 h 压到 1e-35，差分两侧回落成同一浮点数，
                # 该列恒 0 → 梯度消失。下限取 0.1 而不是 1.0：|y|>0.1 的参数步长
                # 与改动前逐位相同，只有贴近 0 的才抬到 1e-6（log10 空间），
                # 不至于把 |y|=0.01 的步长放大 100 倍（2026-12-12 实测那会改动
                # 42 谱基准里的 3 条 K 判定）。
                # 下限 1e-6：|y|>1e-6 时与改动前逐位相同（HEAD 是 1e-30，等价），
                # 只有 y 恰为 0（log 参数取值恰好为 1）时才起作用——那里老代码的
                # 1e-30 会把 h 压到 1e-35，差分两侧回落成同一浮点数、该列恒 0。
                h = JAC_REL_STEP*max(abs(y[i]), 1e-6)
                yp = y.copy(); yp[i] += h
                ym = y.copy(); ym[i] -= h
                # 贴界时改单侧差分，分母用实际步长；否则会在边界外
                # 评估出非物理参数（例如 n<0 或 R<0）导致整条候选失败。
                yp[i] = min(max(yp[i], lo_e[i]), hi_e[i])
                ym[i] = min(max(ym[i], lo_e[i]), hi_e[i])
                den = float(yp[i]-ym[i])
                if den == 0.0:
                    J[:, i] = 0.0
                    continue
                rp = resid_phys(tf['decode'](yp))
                rm = resid_phys(tf['decode'](ym))
                J[:, i] = (rp-rm)/den
            cache['J'] = J
        else:
            cache['J'] = None
        return r, cache['J']
    def resid(y):
        return _cache_get(y)[0]
    def jac(y):
        return _cache_get(y)[1]
    rng = np.random.default_rng(seed)
    base = np.array(m['init'](w, z), float)
    # 起点池：warm start（上游 K 的解）优先，再是初值 + 对数正态扰动
    starts = [np.asarray(q, float) for q in (p0_extra or [])
              if np.size(q) == len(base)]
    starts.append(base.copy())
    n_tot = n_starts if n_starts is not None else _auto_starts(m['nparam'])
    # 随机扰动的尺度。V 族的 base 有 DRT / warm start 加持，已经落在数据附近，
    # ±60%（σ=0.6）就是局部精修的量级；N/P 族拿不到这两种初值，而且多支路的
    # 坏盆地吸引域大得多——实测 P-3branch 拟合 L4 三支路：σ=0.6 时 8 个起点
    # 里 6 个落在同一个 11% 的盆地（真解 0.315%），σ 一律给 1.4 又会跑到无意义
    # 区域（失败 4/8）。所以要**多尺度混着来**：局部精修 + 跨数量级探索。
    # 只给 P 族：N 族的 base 初值本来就够（实测 L7 的 N-nested2-Qb 在 σ=0.6
    # 下 8 个起点全部收敛到 0.29%，加了 1.1/1.8 的扰动反而跑出盆地，4 个起点
    # 只剩 1 个到最优）。
    _scales = ((0.6, 0.6, 1.1, 1.1, 1.8, 1.8, 2.6)
               if name_family(model) == 'P' else (0.6,))
    # 收敛判据：1e-9 与 1e-11 的 Rwp 差 <1e-5 个百分点（实测），
    # 但 nfev 少一半以上。1e-11 已在双精度极限附近空转。
    nfev_cap = int(min(3000, max(800, 160*m['nparam'])))
    # 每个起点用的扰动尺度（0 = 结构化初值，算作精修）。frac_best 只用「精修」
    # 那批统计：P 族混了 1.8/2.6 的大尺度探索起点，它们到不了最优是正常的。
    sig_used = []
    best = None; best_conv = None; costs = []; conv_flags = []; start_sols = []
    for k in range(n_tot):
        # 子进度：报「已完成 k 个起点 / 共 n_tot」。放在循环头而不是循环尾，
        # 是因为循环里有 4 处 continue（异常/非法起点），尾部上报会漏。
        if progress is not None:
            try:
                progress(k, n_tot)
            except Exception:
                pass
        if k < len(starts):
            p0 = starts[k]
            _s = 0.0
        else:
            _s = _scales[k % len(_scales)]
            p0 = base*np.exp(rng.normal(0, _s, len(base)))
        y0 = np.clip(tf['encode'](p0), lo_e, hi_e)
        if np.any(~np.isfinite(y0)) or np.any(hi_e <= lo_e):
            continue
        cache.clear()
        try:
            sol = least_squares(resid, y0, bounds=(lo_e, hi_e),
                                max_nfev=nfev_cap,
                                xtol=1e-9, ftol=1e-9, gtol=1e-9,
                                x_scale='jac',
                                jac=(jac if EXPLICIT_JAC else '2-point'))
        except Exception:
            continue
        costs.append(sol.cost)
        sig_used.append(_s)
        start_sols.append(tf['decode'](sol.x).copy())
        # T02：逐起点记录收敛状态（scipy 语义：status=0 为 max_nfev 用尽
        # 且无改进，success=False）。此前只按 sol.cost 选 best，未收敛解
        # 与收敛解无区别地参与排名和采纳。
        conv_flags.append(bool(getattr(sol, 'success', True))
                          and int(getattr(sol, 'status', 1)) != 0)
        # best 选择：收敛解优先（阶段 3 修复）。
        # 旧代码只看 sol.cost，未收敛解（max_nfev 用尽、参数贴界）可能以
        # 假性小残差抢占 best，导致下游 adopt_gate / BIC 全被污染。
        # 新逻辑：有收敛解时只在收敛解里选最低 cost；全未收敛时才退回未收敛。
        _is_conv = bool(getattr(sol, 'success', True)) \
                   and int(getattr(sol, 'status', 1)) != 0
        if _is_conv and (best_conv is None or sol.cost < best_conv.cost):
            best_conv = sol
        if best is None or sol.cost < best.cost:
            best = sol
        # --- 提前停止：见 EARLY_STOP_TOL 注释 ---
        # 只在前 MIN_STARTS 个之后判；次优解取「除 best 外最小的 cost」，
        # 因为成本数组随迭代增长，直接排序的 n 很小（≤12），开销可忽略。
        if len(costs) >= max(EARLY_MIN_STARTS, 2):
            others = min(c for c in costs if c > best.cost) \
                if any(c > best.cost for c in costs) else None
            if (others is not None
                    and best.cost <= (1.0 + EARLY_STOP_TOL)*others
                    # 残差还大就别停：这只说明起点们一起掉进了坏盆地
                    and _rwp_of_cost(best.cost, _wsum2) < EARLY_STOP_RWP):
                break
    if best is None:                    # 全部起点异常：退回初值
        raise RuntimeError(f'{model} 所有起点优化失败')
    # 阶段 3：有收敛解时，用收敛解替换 best（即使未收敛解 cost 更低）。
    # 未收敛解的 cost 是 max_nfev 用尽时的"途中值"，不反映真实最优；
    # 收敛解的 cost 才是优化器真正找到的极小值。
    if best_conv is not None and best is not best_conv:
        best = best_conv
    costs = np.array(costs)
    # 多解诊断（2026-12-09）：记录每个收敛起点的参数，供 decide 判断
    # 「近优但参数不同」的解簇。纯记账——不改变 best 的选择与任何判据。
    # canonical 化（按 tau 排序）由诊断侧做，这里只存原始向量。
    all_starts_p = np.array(start_sols) if start_sols else None
    opt = dict(converged=bool(getattr(best, 'success', True))
               and int(getattr(best, 'status', 1)) != 0,
               success=bool(getattr(best, 'success', True)),
               status=int(getattr(best, 'status', 1)),
               nfev=int(getattr(best, 'nfev', len(costs))),
               message=str(getattr(best, 'message', '') or '')[:160],
               n_starts=len(conv_flags),
               n_starts_planned=int(n_tot),
               # 结构化初值（DRT 峰 / 热启动拆解）给了几个。decide 用它判断
               # 「多起点不稳」这道门该不该生效——见该处的注释。
               n_struct=len(p0_extra or []),
               n_unconv=sum(1 for c in conv_flags if not c))
    p = tf['decode'](best.x).copy()
    zm = m['z'](w, p)
    r = zm-z
    rmse = float(np.sqrt(np.mean(np.abs(r)**2)/np.mean(np.abs(z)**2)))
    n = 2*len(z); k = m['nparam']
    # ---- BIC 必须与**拟合目标**同源 ----
    # 残差定义是 (Zm−Z)·wt，wt=1/max(|Z|, max|Z|·1e-12)（2026-12-11 改相对地板），故
    #     cost = ½Σ|r|²  ⇒  RSS_w = 2·cost = Σ|Zm−Z|²/|Z|²
    # 旧式 `bic = n·ln(2·cost/n) + k·ln n` 只有在 |Z|≡1 时才等于上式的 RSS_w；
    # 真实谱 |Z| 跨 10¹–10³ Ω，两者差 n·ln(mean|Z|²)，**对所有候选是同一个
    # 平移**，因此不影响谁赢，却让「BIC 列」与「Rwp_w 列」（权重项 Σ|e/|Z||/
    # Σ|1|=N 恰好就是这个 RSS_w）不同源，逼得用户自己去对账。
    # 实测 MoO3-OER-0.9V：加权重排后 K1-W 的 Rwp_w=3.415% 仍不如 K1-Ws 的
    # 2.224%，两者 ΔBIC=99.8 → 结论不变，但数字现在能一眼对上。
    # RSS_w 由 2·cost 反推（不是重算残差），保证与优化器实际最小化的量一致。
    rss_w = 2.0*float(best.cost)
    bic = float(n*np.log(max(rss_w/n, 1e-30))+k*np.log(n))
    # rmse 不加权（全谱一个分母，展示用）；rmse_w 是加权 RMS，
    # 与 BIC（n·ln(RSS_w/n)）和 rwp_w 同源，判据一律用它。
    # BIC 的 RSS_w 是 2N 个分量（实/虚各一）的和，而 Rwp 定义在**每个复点**上，
    # 两者差一个 √2：rwp_w*100 == sqrt(2*rss_w/n)。这里按复点口径给 rmse_w，
    # 好让「加权 rms」和 rwp_w 能直接对帐（比值型判据不受这个系数影响）。
    rmse_w = float(np.sqrt(max(2.0*rss_w, 0.0)/n))
    out = dict(model=model, params=m['unpack'](p), p=p, rmse=rmse,
               rmse_w=rmse_w, bic=bic,
               rss_w=rss_w,
               zmodel=zm, opt=opt, all_starts_p=all_starts_p,
               all_starts_cost=costs)
    meta = _result_meta(model, m, n_starts=n_tot, decision=None)
    meta['convergence'] = dict(converged=bool(opt.get('converged')),
                               n_starts=int(len(costs)),
                               n_starts_planned=int(n_tot),
                               n_unconv=int(opt.get('n_unconv', 0)))
    out['result_meta'] = meta
    if m.get('family') == 'X':
        # 电路图按 spec 走通用画法：X 的串并联形状无法从模型名推断，
        # 不写 spec 会被 circuit_draw 当成普通串联弧画错。
        out['params']['spec'] = str(m.get('circuit') or m.get('spec') or '')
    if not opt['converged']:
        # 与 bmdrt 链同一键名（2103 行同款）：decide 的采纳池据此把未收敛
        # 候选排除在「全池最优」基准外，候选页 verdict 也据此写明剔除原因。
        out['params']['unconverged'] = True
    if diag:
        # 诊断统一走 _diag_from_p（与 DE 复核同一条路径）：
        #  - 贴界 / 标准误 / 条件数 / CI 都由 p 直接算，DE 替换解后不会再
        #    出现「新解配旧诊断」；
        #  - 雅可比步长带绝对下限（参数=0 时不再塌成 1e-35）。
        out.update(_diag_from_p(m, p, w, z, lo, hi, float(best.cost), n, k))
        # frac_best 分母是**实际跑过**的起点数（不是计划数）。提前停止时后者
        # 更大，用计划数会把「跑 4 个就停、其中 3 个落在最优盆地」算成
        # 3/12=0.25，于是多起点稳定性门（frac_best<0.5）会因为省时间而误杀。
        # 分子语义不变：有效起点中落在最优 1% 内的比例；只算「精修尺度」
        # （σ≤1.1 或结构化初值）那批，大尺度探索起点到不了最优是正常的。
        _cv = np.array(costs, float)
        _mk = np.array([s0 <= 1.1 for s0 in sig_used[:len(_cv)]], bool)
        _frac = (float(np.mean(_cv[_mk] <= best.cost*1.01)) if _mk.any()
                 else float(np.mean(_cv <= best.cost*1.01)))
        out['frac_best'] = _frac

    return out


def _acf_max(x, lags=(1, 2, 3, 4, 5)):
    """残差自相关的最大绝对值（滞后 1–5），与 bmdrt `bm_experiments.acf_max` 同式。

    去均值后按零滞后能量归一，白噪声时 |ρ|≲1.96/√n。这是**缺项探针**：
    rms 贴到噪声底只说明"总误差小"，模型表达不了的东西留在残差里表现为
    相邻点同号，acf 抓的就是这个。
    """
    x = np.asarray(x, float)
    x = x - x.mean()
    dd = float(np.dot(x, x))
    if dd <= 0:
        return 0.0
    return max(abs(float(np.dot(x[:-L], x[L:])) / dd) for L in lags if L < x.size)


def _band_resid(f, zm, z):
    """把拟合残差按 log f 三分位切成低/中/高段，各段报相对 RMS（%）。

    与 `bm_kk._band_rms` 及上游 dmdrt 同口径：按**十倍频程**切段而不是按
    索引，频点疏密不均时也成立。为什么必须分三段看：
      · 低频端的系统偏差常来自「窗口外扩散尾 / 没闭合的弧」——模型在窗内
        可以很准，窗边必然拖尾；
      · 高频端常来自感抗 L 没吸收干净；
      · 中段才是「这个结构到底对不对」的证据，全谱 RMS 会被两端拉偏。
    实测 MoO3-OER-0.9V：K1-W 的 rmse 1.82% 明显好于 K1-Ws 的 3.51%，但
    前者误差集中在 0.1 Hz 端（Ws 有有限长扩散项，端部天生更贴）——不分段
    就永远解释不清「残差更好却不如它」。
    """
    nan3 = {'low': None, 'mid': None, 'high': None, 'n': {}}
    f = np.asarray(f, float)
    zm = np.asarray(zm)
    z = np.asarray(z, complex)
    if f.size < 9 or f.size != z.size or zm.size != z.size:
        return nan3
    rel = np.abs(zm - z) / np.maximum(np.abs(z), 1e-30)
    lf = np.log10(f)
    q1, q2 = (float(x) for x in np.quantile(lf, [1.0 / 3.0, 2.0 / 3.0]))
    masks = {'low': lf <= q1, 'mid': (lf > q1) & (lf <= q2), 'high': lf > q2}
    if not all(bool(m.any()) for m in masks.values()):
        return nan3
    out = {k: (round(float(np.sqrt(np.mean(rel[m] ** 2)) * 100), 3)
               if np.isfinite(rel[m]).all() else None)
           for k, m in masks.items()}
    out['n'] = {k: int(m.sum()) for k, m in masks.items()}
    out['f_low_max'] = round(float(10 ** q1), 6)
    out['f_mid_max'] = round(float(10 ** q2), 6)
    return out


def _resid_quality(zm, z):
    """残差质量：**两个** Rwp + acf。

    为什么要两个 Rwp：拟合最小化的是模量加权残差 `(Zm−Z)/|Z|`（EIS 跨数量级，
    这是标准做法），而结果表一直展示的是不加权 `Rwp=‖Zm−Z‖/‖Z‖`。两者不是
    同一个量，极端时会给出相反结论——实测 3E-2 全电池谱上 V-K2-ZARC 不加权
    1.28%、加权 0.72%，而 V-K2-ZARC-L 不加权 5.25%、加权却只有 0.51%
    （它靠改善高频小阻抗点挣分，低频大弧变差但被 |Z| 归一后看不出来）。
    用不加权 Rwp 当**决策门槛**、却用加权残差拟合和算 BIC，三者口径不一致，
    会同时出现"BIC 更偏好但 Rwp 更差"的矛盾。

    · `rwp`   不加权，Σ|e|/Σ|Z|。传统写法、能看出低频大弧差多少，只作展示。
    · `rwp_w` 模量加权，Σ|e/|Z||/Σ|Z/|Z||。**与拟合目标和 BIC 同源**，
              决策门槛一律用它。
    · `acf`   实部、虚部各自滞后 1–5 的最大自相关再取大（同 bmdrt），
              >0.85 说明形状没拟合上，与 Rwp 大小无关。

    两者不是替代关系：Rwp 回答"够不够准"，acf 回答"形状对不对"。
    """
    e = np.asarray(zm) - np.asarray(z)
    ab = np.abs(z)
    den = float(np.sqrt(np.mean(ab**2)))
    rwp = float(np.sqrt(np.mean(np.abs(e)**2))/den*100) if den > 0 else float('nan')
    # 2026-12-12：权重必须与拟合同源。此前这里仍是 1/max(|Z|, 1e-3) 的
    # **绝对**地板，而 fit_one 的目标函数早已换成 _weights_for_z 的**相对**
    # 地板（max|Z|·1e-12）。在 |Z| 会落到 1e-3 Ω 以下的谱上两者差到 2.2 倍
    # （合成谱实测 rwp_w 1.13% vs 目标口径 2.47%），而 adopt_gate / 中段侧翼 /
    # 结果表全看 rwp_w——等于用另一个目标函数在验收。直接复用同一个权重。
    wt = _weights_for_z(z)
    den_w = float(np.sqrt(np.mean(np.abs(z*wt)**2)))
    rwp_w = (float(np.sqrt(np.mean(np.abs(e*wt)**2))/den_w*100)
             if den_w > 0 else float('nan'))
    acf = float('nan')
    if e.size > 5:
        acf = max(_acf_max(e.real), _acf_max(e.imag))
    return rwp, rwp_w, acf


def _arc_ids_for_model(p, model=None):
    """标准 ZARC 弧编号；X 族剔除特殊弧（编号 K，含扩散，τ 形式量非物理）。"""
    ids = sorted({int(k[1:]) for k in (p or {}) if re.fullmatch(r'R\d+', k)
                  and f'Q{k[1:]}' in p and f'n{k[1:]}' in p})
    md = MODELS.get(model) if model else None
    if md is not None and md.get('family') == 'X':
        ids = [i for i in ids if i != int(md.get('special_arc') or 1)]
    return ids


def _slow_tau(params, model=None):
    """最慢过程的时间常数：RQ 弧的 (R·Q)^(1/n) 与 Ws/Wo 的 τ 一起看。

    半无限 W 没有 τ（它的尾巴不是弧），所以不参与。弧尾是否闭合要看的就是
    这个值——峰位 1/(2πτ) 落在频率窗口外多少，决定 R/τ 是「轻度外推」还是
    「压根没测到」。
    """
    taus = []
    for k, v in (params or {}).items():
        if not isinstance(v, (int, float, np.floating)):
            continue
        m = re.fullmatch(r'Q(\d+)', k)
        if m:
            i = m.group(1)
            md = MODELS.get(model) if model else None
            if (md is not None and md.get('family') == 'X'
                    and int(i) == int(md.get('special_arc') or 1)):
                continue          # X 特殊弧的 τ_form 不作物理时间常数
            R, nn = params.get(f'R{i}'), params.get(f'n{i}')
            try:
                if float(v) > 0 and float(R) > 0 and float(nn) > 0:
                    taus.append((float(R)*float(v))**(1.0/float(nn)))
            except (TypeError, ValueError):
                continue
        elif re.fullmatch(r'taus\d+|taud\d+', k) and float(v) > 0:
            # build_circuit 对扩散元件独立编号（通常 1），不跟弧号走。
            taus.append(float(v))
    return max(taus) if taus else None


def _acf_note(acf, thr=0.85):
    """acf 超阈值给一句人话，用于候选表**标注**（不参与剔除）。

    旧代码把 acf>0.85 当剔除条件，但旧口径是「残差幅值」的滞后 1 相关——
    幅值本身随频率单调变化，相邻点必然高度相关，实测每条谱都 0.90–0.997，
    等于把所有候选都筛掉了，候选排序常年只剩采纳模型 + 回退。
    现在改用实部/虚部分量（与 bmdrt 同式），acf 只作为「形状是否差」的提示。
    """
    try:
        a = abs(float(acf))
    except (TypeError, ValueError):
        return None
    if not np.isfinite(a) or a <= thr:
        return None
    return f'残差有结构 acf={a:.2f}>{thr}（可能缺项，Rwp 小也不代表形状对）'


def _k_of(m):
    """模型名里的 K（V-Kn-…）；旧模板/手写模型按弧数推断。"""
    md = MODELS.get(m)
    if md is not None and md.get('K') is not None:
        return int(md['K'])
    mt = re.match(r'V-K(\d+)', m)
    return int(mt.group(1)) if mt else None


def _tau_list(p, model=None):
    """各普通 ZARC 弧的 τ_i = (R_i·Q_i)^(1/n_i)。

    X 族特殊弧（编号 K）含扩散，RK/QK/nK 不再构成标准 ZARC——这里显式剔除，
    避免把形式 τ 当物理时间常数去排序/做间距硬门（见 x_family 注释）。
    """
    ids = _arc_ids_for_model(p, model)
    return ids, [(p[f'R{i}']*p[f'Q{i}'])**(1.0/p[f'n{i}']) for i in ids]


# ---------------------------------------------------------------------------
# 多起点解簇诊断（2026-12-09）：纯记账，不改判型
#
# frac_best 只统计「落在最优 1% 的起点比例」，分不清两种完全不同的情况：
#   ① 所有起点收敛到同一个解（唯一解，健康）；
#   ② 多个起点收敛到参数差很远的近优解（多解，参数不可信）。
# 本函数按参数特征聚类，只在 ② 时报「近优多解」。关键：必须先 canonical
# 化（按 τ 排序），否则 K 弧的 R1↔R2 排列对称性会让每条 K2 都假判多解
# ——已在 14 条 MoO3 谱上验证（`ls_diagnostics/reports/辨识度诊断验证报告.md`）。
# 只输出告警文本，不进 hard 门，不参与 BIC。
# ---------------------------------------------------------------------------
SIG_CLUSTER_RWP_TOL = 1.5   # 近优：Rwp <= 1.5 × 最优
SIG_CLUSTER_DIST = 0.45     # 参数对数空间距离阈值
SIG_CLUSTER_MIN_SIZE = 2    # 少于此起点的簇视为数值噪声


def _x_signature_indices(model):
    """X 族多起点规范化的参数索引：特殊弧用 K，扩散元件用独立编号。

    `build_circuit` 对扩散元件独立编号（当前恒为 1），不跟随弧号；不能把
    `special_arc` 当成 diffusion suffix。返回 (special_idx, normal_groups)，
    两者合起来必须恰好覆盖 param_names 一次，否则直接报错，避免 canon 漏参。
    """
    md = MODELS.get(model) or {}
    pn = [str(x) for x in (md.get('param_names') or [])]
    sp = int(md.get('special_arc') or md.get('K') or 1)
    ds = _x_diff_suffix(pn)
    special_names = {'Rs', f'R{sp}', f'Q{sp}', f'n{sp}'}
    for base in ('sigma', 'Rws', 'Rwo', 'taus', 'taud', 'Rw', 'Aw'):
        nm = f'{base}{ds}'
        if nm in pn:
            special_names.add(nm)
    special = [i for i, nm in enumerate(pn) if nm in special_names]
    normal = []
    for arc in (md.get('normal_arcs') or _x_normal_arc_numbers(md)):
        try:
            normal.append([pn.index(f'R{arc}'), pn.index(f'Q{arc}'),
                           pn.index(f'n{arc}')])
        except ValueError:
            continue
    covered = special + [i for group in normal for i in group]
    if (len(covered) != len(pn) or len(set(covered)) != len(pn)
            or sorted(covered) != list(range(len(pn)))):
        raise ValueError(f'X 规范化索引不完整/重复：{model} '
                         f'pn={pn} special={special} normal={normal}')
    return special, normal


def _x_canon(p, model):
    """X 族参数向量规范化：特殊弧原样保留，普通弧按 τ 降序重排。"""
    special, normal = _x_signature_indices(model)
    out = [p[i] for i in special]
    groups = []
    for idx in normal:
        R, Q, n_ = p[idx[0]], p[idx[1]], p[idx[2]]
        tau = (max(R, 1e-9) * max(Q, 1e-15)) ** (1.0 / max(n_, 0.3))
        groups.append((tau, [p[i] for i in idx]))
    groups.sort(key=lambda x: -x[0])
    for _, vals in groups:
        out.extend(vals)
    return np.asarray(out, float)


def _signature_diagnose(g, model=None):
    """Return a warning string if >=2 substantive near-optimal solution clusters.

    X 族的参数顺序不是 Rs,R,Q,n 三元组（RSER 把扩散插在 R/Q 之间），
    而且特殊弧没有物理 τ，所以这里按 param_names 分组：特殊弧（编号 K）与
    它的扩散参数固定在末尾，只对普通 ZARC 弧按形式 τ 做排列规范化。
    """
    P = g.get('all_starts_p')
    C = g.get('all_starts_cost')
    if P is None or C is None or len(P) < 4:
        return None
    P = np.asarray(P, float)
    C = np.asarray(C, float)
    model = model or g.get('model')
    md = MODELS.get(model) if model else None
    is_x = bool(md and md.get('family') == 'X')
    if is_x:
        def canon(p):
            return _x_canon(p, model)

        def feats(p):
            return np.log(np.maximum(np.abs(p), 1e-30))
    else:
        k = P.shape[1]
        n_arc = max(0, (k - 1) // 3)

        def canon(p):
            if n_arc == 0:
                return np.asarray(p, float)
            taus = [(max(p[1 + 3 * i], 1e-9) * max(p[2 + 3 * i], 1e-15))
                    ** (1.0 / max(p[3 + 3 * i], 0.3)) for i in range(n_arc)]
            order = sorted(range(n_arc), key=lambda i: -taus[i])
            out = [p[0]]
            for i in order:
                out += [p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]]
            return np.asarray(out)

        def feats(p):
            if n_arc == 0:
                return np.log(np.maximum(np.abs(p), 1e-30))
            out = [np.log(max(p[0], 1e-9))]
            for i in range(n_arc):
                R, Q, n_ = p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]
                tau = (max(R, 1e-9) * max(Q, 1e-15)) ** (1.0 / max(n_, 0.3))
                out += [np.log(max(R, 1e-9)), np.log(max(tau, 1e-12)), np.log(n_)]
            return np.asarray(out)

    best_c = float(np.min(C))
    # cost is 0.5*sum(res^2); rwp ratio ~ sqrt(cost ratio), hence square the tol
    cand = [canon(P[i]) for i in range(len(P))
            if C[i] <= best_c * SIG_CLUSTER_RWP_TOL ** 2]
    if len(cand) < SIG_CLUSTER_MIN_SIZE * 2:
        return None
    F = [feats(q) for q in cand]

    def dist(a, b):
        return float(np.sqrt(np.mean((F[a] - F[b]) ** 2)))

    clusters = [0]  # cluster id per candidate
    members = [[0]]  # member indices per cluster
    for i in range(1, len(F)):
        # single-linkage: distance to nearest member of each cluster
        nearest_ci, nearest_d = 0, np.inf
        for ci, mem in enumerate(members):
            d = min(dist(i, j) for j in mem)
            if d < nearest_d:
                nearest_ci, nearest_d = ci, d
        if nearest_d <= SIG_CLUSTER_DIST:
            clusters.append(nearest_ci)
            members[nearest_ci].append(i)
        else:
            clusters.append(len(members))
            members.append([i])
    sizes = {c: len(mem) for c, mem in enumerate(members)}
    n_sub = sum(1 for v in sizes.values() if v >= SIG_CLUSTER_MIN_SIZE)
    if n_sub >= 2:
        return (f'近优多解（{n_sub} 簇参数不同的解，'
                '参数不可信；仅供诊断，不影响采纳）')
    return None


# ---------------------------------------------------------------------------
# 同族跨 K 聚合判据（KAGGR_GAP）
#
# 为什么需要：τ 靠得很近的弧，优化器可以「换一种拆法」把残差压到几乎一样
# （实测 case 23：真 τ 间距 0.92 dec、噪声 1%，K2 收敛到 sep=0.31 dec 的假解，
# K3 再捡到同一点）。此时 BIC/AICc/PRESS 全都在 K1<K2<K3 上单调，任何罚项都
# 救不了——42 条合成谱上 6 种罚项都卡在 57%-67%。
#
# 关键观察：**增 K 的真实收益与增 K 无关**。K→K+1 在真值分离的谱上，只需把
# 新弧放到旧弧形成的「间隙」里，残差跳一次；而在不该增 K 的谱上，每增一档
# 只能挤进旧弧旁边（sep≈0.3 dec），压出的残差改善只有前者的一半左右。
# 所以「每弧相对残差改善 r_i = 1 − rms_i/rms_{i-1}」应当大致恒定；
# 第二段明显小于第一段 = 在拟合噪声。
#
# 判决用「RMS 之比」而不是 BIC 的 n·log(SSE)：n=122 时 BIC 的 1 个参数罚分
# 折成相对残差只有 1.4e-5，噪声级改善（1e-4 量级）都能过——这就是现行口径
# 「ΔBIC<6 简约优先」在这批谱上形同虚设的原因。改成每弧改善低于
# 1/√k（k 为该档参数量）就停，量纲是「改善了百分之几」，与频点数无关。
KAGGR_GAP = 0.5          # dec：相邻档 τ 最大间隙 < 此值 → 判为同族可聚合
KAGGR_EPS = 1.0          # 每弧改善门槛的放大系数：r_i < EPS/√k → 判为噪声

# 扩散顶替弧的门槛（见 decide 里的 _usurp_* 说明）：
# γ = rms(该候选) / rms(同 K 无扩散)。真扩散需要 γ≈0.1（残差降一个数量级）；
# 顶替一个弧只要 γ≈0.2–0.25。阈值取 0.5 —— 实测真扩散 0.10、冗余扩散
# 0.96–1.00，冒名顶替 0.22–0.25，0.5 落在两团之间且离两边都远。
# **方向别写反**：残差改善 = rms 变小，所以 γ 越小越「有用」。
USURP_GAMMA = 0.5
USURP_TAUDEC = 2.0       # dec：τ_D 比该候选最慢的**弧**（RQ 弛豫）还慢几个数量级


def _tau_clusters(p, gap=KAGGR_GAP, model=None):
    """按 τ 的 log10 间隙把谐波聚成簇（同一簇 = 同一个物理过程）。"""
    ids, taus = _tau_list(p, model)
    if not taus:
        return 0
    ts = sorted(float(t) for t in taus if np.isfinite(t) and t > 0)
    if not ts:
        return 0
    n = 1
    for a, b in zip(ts[:-1], ts[1:]):
        if np.log10(b / a) >= gap:
            n += 1
    return n


def _family_key(m):
    """聚合键：同扩散档、同 include_L、同 branch 才算同族。

    X 族必须再按 topology 分开：PALL 的 K2 与 QSER 的 K2 是不同电路，
    K 聚合/C4 剪枝跨拓扑会误剪。
    """
    md = MODELS.get(m) or {}
    return (str(md.get('diffusion')), bool(md.get('with_L')),
            md.get('branch'), md.get('kind'), md.get('topology'))


def _tau_d_by_model(fits):
    """{模型名: 该候选 τ_D}（只有 Wo/Wshort 支才带 tauD）。"""
    out = {}
    for m, dg in (fits or {}).items():
        pm = dg.get('params') or {}
        md = MODELS.get(m) or {}
        ds = _x_diff_suffix(list(pm.keys()) or list((md.get('param_names') or [])))
        for key in (f'taus{ds}', f'taud{ds}'):
            v = pm.get(key)
            if isinstance(v, (int, float, np.floating)) and np.isfinite(v) and v > 0:
                out[m] = float(v)
                break
    return out


def _base_K_of(m):
    """去掉扩散档、L、和家族后缀后的「同 K 无扩散」对照名。

    V-K2-ZARC-Ws  → V-K2-ZARC
    V-K2-ZARC-L   → V-K2-ZARC
    T16_bmdrt_nested2 → None（n/a 族没有这条对照，按不同族处理）

    注意 V-K* 系列在 MODELS 里标着 `custom=True`（它们是程序生成的电路串），
    不能拿 custom 当排除条件，只能排除 n/a 族（`family='NA'`/`kind='adr'`）。
    """
    md = MODELS.get(m)
    if md is None:
        return None
    if md.get('kind') == 'adr' or md.get('family') == 'NA':
        return None
    k = _k_of(m)
    if k is None:
        return None
    # 弧类型必须一致：V-K2-RC 的对照不是 V-K2-ZARC（RC 是纯电容、ZARC 是 CPE，
    # 参数口径与自由度都不同），跨弧类型比较会把「该不该增 K」判歪。
    if not re.match(r'V-K%d-ZARC' % k, str(m)):
        return None
    b = 'V-K%d-ZARC' % k
    return b if (b in MODELS and b != m) else None


def _usurp_diagnose(fits):
    """扩散项「顶替一个弧」的判据，返回 {模型名: 说明}。

    为什么需要：n=1% 的合成谱里 9/12 条真值是 K=2/K=3，却被 V-K1-ZARC-Ws 抢走。
    实测那一组 K1-Ws 的 `Rws1=4.39 Ω, τ_D=10.6 s`，而真值第二条弧是
    `R=5.09 Ω, τ=4.43 s`——**数值上就是同一个低频过程**，只是 Ws 用 2 个参数
    表达了本该 3 个参数的弧。它的 rel_se 只有 6%/14%（统计上完全可辨识），
    所以任何基于「不可辨识」的门都拦不住：这是**拓扑偏好错**，不是数值病。

    两条判据同时成立才判顶替：
      ① 弧已闭合：数据自身的 -Z'' 峰（f_peak）不在频窗下边缘。闭合弧的最低频
         侧是「回到实轴」，透射 Warburg 是「继续向下」，两者形状不兼容。
      ② γ = rms(该候选) / rms(同 K 无扩散) < 0.5：真扩散要么把残差降一个数量级
         （γ≈0.1），要么完全没用（γ≈1.0）；只有「顶替」这个中间段才会 0.2–0.25。
      ③ τ_D 比该候选最慢的**弧**还慢 10² 倍以上：扩散尾的时间尺度与弧不在一个
         量级，说明它描述的是被省掉的那个慢过程，而不是电极的扩散尾巴。
    """
    out = {}
    for m, dg in (fits or {}).items():
        pm = dg.get('params') or {}
        md = MODELS.get(m) or {}
        ds = _x_diff_suffix(list(pm.keys()) or list((md.get('param_names') or [])))
        # 扩散档看**模型定义**，不看 params：LS 的 unpack 只回电路参数，
        # 不会把 `diffusion` 写进 params（后验分支才写）。用 params 判会在
        # 最小二乘侧把全部候选都当「无扩散」直接跳过——这是本判据第一版
        # 在 42 条谱上一次都没触发的原因。
        if (md.get('diffusion') is None
                and f'taus{ds}' not in pm and f'taud{ds}' not in pm):
            continue
        # 用**不加权** rmse：USURP_GAMMA=0.5 是在这个尺度上实测标定的
        # （真扩散 0.10 / 冗余 0.96–1.00 / 冒名 0.22–0.25）。2026-12-12 一度
        # 换成 rmse_w，同一批谱的 γ 从 0.358 变 0.544，判据整条失效，
        # 42 谱基准上 3 条本该 K2 的被判成 K1-Ws —— 换尺子必须重标阈值，
        # 不能顺手换。
        dg_rms = dg.get('rmse')
        if dg_rms is None or not np.isfinite(dg_rms):
            continue
        base = _base_K_of(m)
        if base is None or base not in fits:
            continue
        rb = fits[base].get('rmse')
        if not (isinstance(rb, (int, float)) and np.isfinite(rb) and rb > 0):
            continue
        gamma = float(dg_rms) / rb
        if not (np.isfinite(gamma) and gamma < USURP_GAMMA):
            continue
        td = None
        for key in (f'taus{ds}', f'taud{ds}'):
            v = pm.get(key)
            if isinstance(v, (int, float, np.floating)) and np.isfinite(v) and v > 0:
                td = float(v)
                break
        if td is None:
            continue
        _ids, taus = _tau_list(pm, m)
        tmax = max(taus) if taus else None
        if not (tmax and tmax > 0):
            continue
        dec = np.log10(td / tmax)
        if dec < USURP_TAUDEC:
            continue
        out[m] = ('扩散项顶替一个弧：K=%d 的 %s 比同 K 无扩散（rms %.4f）'
                  '把残差压到 %.2f 倍，但 τ_D=%.3g s 比最慢的弧'
                  '（τ=%.3g s）慢 %.1f 个数量级——它描述的是被省掉的那个慢过程，'
                  '不是扩散尾；弧已经闭合时应改用 K=%d 加一条弧'
                  % (_k_of(m), _diff_label(md.get('diffusion')),
                     float(rb), gamma, td, tmax, dec, (_k_of(m) or 1) + 1))
    return out


def _kaggr_decide(ok, fits, bic_w):
    """把 ok 里同一族、τ 可聚合的相邻 K 摆在一根轴上挑。

    返回 (chosen, note)。note 为空字符串表示没触发聚合（与旧逻辑等价）。
    """
    fams = {}
    for m in ok:
        k = _k_of(m)
        if k is None or fits[m].get('p') is None:
            continue
        fams.setdefault(_family_key(m), []).append(m)
    lead = None
    for key, ms in fams.items():
        ms = sorted(ms, key=lambda x: _k_of(x))
        if len(ms) < 2:
            continue
        ks = [_k_of(x) for x in ms]
        # K 必须连续，否则不是「同一档位序列」
        if ks != list(range(ks[0], ks[0] + len(ks))):
            continue
        # 必须 τ 可聚合：相邻档之间，多出来的那条弧落进了旧谐波的间隙里
        prev = None
        cl = []
        for m in ms:
            c = _tau_clusters(fits[m]['params'], model=m)
            if prev is not None and c > prev:
                # 多出的弧贴着旧弧（没有形成新簇）
                pass
            cl.append(c)
            prev = c
        # 邻档簇数不增 = 新弧被塞进旧簇，才是可聚合的「冗余 K」
        merged = all(b <= a for a, b in zip(cl[:-1], cl[1:]))
        if not merged:
            continue
        seq = ms
        rms = [float(fits[m]['rmse']) for m in seq]
        gain = [(rms[i - 1] - rms[i]) / rms[i - 1]
                for i in range(1, len(rms))]
        per_arc = []
        best = seq[0]
        for i, g in enumerate(gain, start=1):
            kk = len(MODELS[seq[i]].get('param_names') or [])
            thr = KAGGR_EPS / max(np.sqrt(max(kk, 1)), 1e-9)
            per_arc.append(g)
            if g < thr:
                break                       # 这一档没挣到「一个弧」的改善
            best = seq[i]
        if best is not seq[-1]:
            # 确实提前停了：说明后面的 K 是靠挤进旧弧挣残差
            lead = (lead, best, seq, rms, gain, cl)
    if lead is None:
        return None, ''
    _, best, seq, rms, gain, cl = lead
    # 与 BIC 近优集合的兼容：聚合结论只在「未与 BIC 最优冲突太远」时采用，
    # 若 BIC 最优比聚合结果低 10 以上，交给 BIC（说明确有结构性改善）。
    if fits[best]['bic'] - bic_w > 10.0:
        return None, ''
    note = ('；同族跨 K 聚合：' + ' → '.join(seq[:seq.index(best) + 1])
            + f'（τ 簇数 ' + '/'.join(str(c) for c in cl[:seq.index(best) + 1])
            + '，每弧改善 '
            + '/'.join('%.1e' % g for g in gain[:seq.index(best)]) +
            '，后一档 <1/√k 判为拟合噪声，停在 %s）' % best)
    return best, note



def adopt_gate(chosen, rwp_by_model, band_by_model=None,
               min_mid_ratio=MID_FLANK_MIN_RATIO, min_gap=MID_FLANK_MIN_GAP):
    """采纳门槛：chosen 的加权 Rwp 是否比「全池最优」差到不能当结论用。

    `rwp_by_model`：{模型名: rwp_w}，**包含被硬门剔除的候选**——正是因为它们
    里有人明显更贴合、却又在数值上不可辨识，才说明这条谱缺的是结构、不是参数。
    返回 None（可采纳）或 dict(ok=False, model, rwp_w, best, ratio, ...)。

    ---- 第二道：**中段**残差被侧翼碾压（2026-12-07 补）----
    只看全谱 Rwp_w 会漏掉一种情形：两端（低频扩散尾 / 高频感抗）的残差把
    chosen 和侧翼同时压住，全谱比值看着温和，但真正判「结构对不对」的中段
    差了好几倍。实测 MoO3-OER-1.0V：采纳 V-K1-ZARC-W 的全谱 Rwp_w 3.205%
    vs 池最优 1.698%（1.89×，刚过 1.5× 线被拦）；MoO3-环氧化-1V 的
    V-K1-ZARC 4.354% vs 2.113%（2.06×，被拦）。而 2EMC1-1_0200mA 的
    V-K1-ZARC-L 全谱 8.543 vs 8.111 只差 5%，中段却是 2.441 vs 1.205
    = **2.03×** —— 同样「中段像 K1、两端靠扩散/感抗吸收」的结构。
    所以判据加一条 AND：全谱比值也 ≥1.2× 且绝对差 ≥0.3 个百分点，才判
    「侧翼中段拟合了真正的结构」。侧翼含被硬门剔除的候选（同第一道口径）。

    为什么用中段、不用高/低频：两端本来就有「窗口外扩散尾 / 感抗没吸收干净」
    这类正常失配（bm_kk 的 attribution 也这么归因），拿它们当结构证据会误伤。
    """
    if not chosen:
        return None
    band_by_model = band_by_model or {}
    vals, mid_of = [], {}
    for m, v in (rwp_by_model or {}).items():
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if np.isfinite(fv):
            vals.append(fv)
        bm_ = (band_by_model.get(m) or {}).get('mid')
        if bm_ is not None:
            try:
                mv = float(bm_)
            except (TypeError, ValueError):
                mv = None
            if mv is not None and np.isfinite(mv):
                mid_of[m] = mv
    if not vals:
        return None
    best = min(vals)
    try:
        cur = float((rwp_by_model or {}).get(chosen, np.inf))
    except (TypeError, ValueError):
        return None
    if not np.isfinite(cur) or best <= 0:
        return None
    ratio = cur/best
    # ---- 中段侧翼：找全谱不算太差、但中段明显更好的候选 ----
    mid_flank = None
    if len(mid_of) >= 2 and chosen in mid_of:
        cand = []
        for m, mv in mid_of.items():
            if m == chosen:
                continue
            rw = (rwp_by_model or {}).get(m)
            try:
                rw = float(rw)
            except (TypeError, ValueError):
                continue
            if not np.isfinite(rw):
                continue
            cond = (mv > 0 and mid_of[chosen]/mv >= min_mid_ratio
                    and mid_of[chosen] - mv >= min_gap
                    and rw <= cur*1.0
                    and cur - rw >= FRONT_RWP_DELTA)
            if cond:
                cand.append((mv, m, rw))
        if cand:
            mv, m, rw = min(cand)
            mid_flank = dict(model=m, mid=round(mv, 3),
                             mid_own=round(mid_of[chosen], 3),
                             mid_ratio=round(mid_of[chosen]/mv, 2),
                             rwp_w=round(rw, 3),
                             gap=round(cur - rw, 3))
    if cur <= max(ADOPT_RATIO*best, best + ADOPT_DELTA):
        if mid_flank is None:
            return None
        # 中段差了 min_mid_ratio 倍，但全谱几乎打平：说明 chosen 的强项在两端
        # （扩散尾 / 感抗），弱项正是中段。这种情况仍要拦——「两端好」不能
        # 顶替「结构对不对」。但 reason 要写清是哪一条触发的。
        return dict(ok=False, model=chosen, rwp_w=round(cur, 3),
                    best=round(best, 3), ratio=round(ratio, 2),
                    mid_flank=mid_flank, gate='mid')
    return dict(ok=False, model=chosen, rwp_w=round(cur, 3),
                best=round(best, 3), ratio=round(ratio, 2),
                mid_flank=mid_flank, gate='rwp')


def adopt_note(ad):
    """采纳门槛的人话说明（结果表「理由」列的前缀，与服务端补算共用一套措辞）。

    两道门分开写，别把「中段倍率」套进全谱 Rwp 的句式里——实测
    2EMC1-1_0200mA 的全谱比只有 1.05×，写成 1.1 倍会让读者以为门槛是
    1.05 而不是 1.8，反而看不出是哪条判据拦的。
    """
    if ad.get('gate') == 'mid':
        mf = ad.get('mid_flank') or {}
        return (f'⚠ 不可采纳：{ad["model"]} 的全谱加权 Rwp {ad["rwp_w"]:.2f}% '
                f'与池最优 {ad["best"]:.2f}% 几乎持平（{ad["ratio"]:.2f}×，未过'
                f' {ADOPT_RATIO:g}× 全谱门），但**中段**（结构证据）'
                f'{mf.get("mid_own")}% vs {mf.get("model")} {mf.get("mid")}% '
                f'差 {mf.get("mid_ratio")}× → 两端差异被扩散尾/感抗吸收，'
                f'中段结构仍缺，Rct/τ 不要引用。')
    return (f'⚠ 不可采纳：{ad["model"]} 的加权 Rwp {ad["rwp_w"]:.2f}% 是全池'
            f'最优 {ad["best"]:.2f}% 的 {ad["ratio"]:.1f} 倍'
            f'（门槛 {ADOPT_RATIO:g}× 且 ≥+{ADOPT_DELTA:g} 个百分点）；'
            f'它只是唯一过了数值门的候选，欠拟合来自结构缺失，Rct/τ 不要引用。')


def mid_flank_note(mf):
    """中段侧翼碾压的人话说明（独立成句，供 reason / 结论卡复用）。"""
    if not mf:
        return ''
    return (f'中段（结构证据）{mf["mid_own"]:.2f}% vs {mf["model"]} '
            f'{mf["mid"]:.2f}%，差 {mf["mid_ratio"]:.1f}×，而全谱加权 Rwp 仅'
            f'差 {mf["gap"]:+.2f} 个百分点 → 两端由扩散尾/感抗吸收，中段结构'
            f'仍缺；{mf["model"]} 是更能描述结构的拓扑（数值上是否可辨识另判）')


def decide(fits, z, rs_hf=None, f_peak=None, fallback=None,
           allow_extrapolate=False, style='bmdrt', f=None):
    """模型决策。

    style='bmdrt'（默认，与 bmdrt 选 K 口径对齐）：
      1) 硬剔除：多起点不稳（frac_best<0.5）、**电阻的相对标准误 >50%**、
         Q 贴界、CPE 指数贴界、**弧尾外推（慢过程峰位 < f_min/2）**——这些是
         「该候选能否可靠参与比较」的问题。
         注意：相关系数 |ρ|≥0.99 **不是**硬门（RQ 元件 R↔Q 天生高相关，
         单弧 K1 也有 0.96，但 R1 只有 ±1%），只作告警并点出相关的那一对；
         真正判不可辨识的是 rel_se（K2-W 的 ρ=0.9959 对应 R2 ±81%）。
      2) 峰位出窗**只记录不淘汰**（bmdrt 2026-11-06 审查意见）：
         一个分量峰位在窗口外，仍可能对窗口内阻抗有显著贡献；它改由
         ranking 里的 peak_out 字段单独标注，不由它否决 K。
      3) Rs 门改为**告警**：高频有电感尾巴时截距偏高，bmdrt 的 R∞ 本身
         就允许低于 Rs_hf；只在偏差 >25% 时才视为不可用。
      4) τ 间距门：只在两弧**几乎重合**（<0.5 dec）时判退化；间距大是
         正常的（例：530 Hz 电荷转移弧 + 0.03 Hz 的 Warburg 近似弧，
         间距 4.2 dec，bmdrt 合法选 K=2）。
      5) 简约优先：通过门的候选里，ΔBIC < 6 的视为「与最优难以区分」，
         取其中 K 最小者（对应 bmdrt 的 deficit < max(2,dse) 取小 K）。
      6) 同 K 内扩散档：W/Ws/Wo 与 none 的 ΔBIC < 6 时不加扩散（简约）。
    style='classic'：旧四门（BIC→可用性→参数→稳定性），向后兼容。
    """
    if style == 'classic':
        return _decide_classic(fits, z, rs_hf, f_peak, fallback,
                               allow_extrapolate)
    fallback = fallback if fallback in fits else FALLBACK
    order = sorted(fits, key=lambda m: fits[m]['bic'])
    winner = order[0]
    dbic = fits[order[1]]['bic']-fits[winner]['bic'] if len(order)>1 else np.nan
    if rs_hf is None:
        rs_hf = float(np.median(z.real[-3:]))
    f_lo = float(np.min(f)) if f is not None else None
    f_hi = float(np.max(f)) if f is not None else None
    # 弧尾是否闭合（数据自身的 -Z'' 峰位）。贴着最低频 = 弧没闭合，
    # 此时「最慢那个过程的峰位离窗口多远」决定 R/τ 是不是纯外推。
    arc_closed = (f_peak is None) or (f_peak > 0.15)
    # 扩散顶替弧：先整池算一遍（需要「同 K 无扩散」对照的 rms，属跨候选信息，
    # 不适合放进逐候选循环）。判据说明见 _usurp_diagnose 的 docstring。
    _usurp = _usurp_diagnose(fits) if arc_closed else {}

    # ---- 逐候选体检：hard（剔除）/ warn（告警）/ peak_out（记录）----
    diag = {}
    for m in order:
        p = fits[m]['params']; dg = fits[m]
        hard, warn = [], []
        if dg.get('skipped', False):
            hard.append(dg.get('skip_reason') or 'C4 剪枝跳过')
        _op = dg.get('opt') or {}
        if _op and _op.get('converged') is False:
            hard.append(f"优化未收敛（status={_op.get('status')} "
                        f"nfev={_op.get('nfev')}：{_op.get('message') or ''}"
                        f"）｜起点未收敛 {_op.get('n_unconv')}/{_op.get('n_starts')}")
        md_ = MODELS.get(m) or {}
        if md_.get('custom'):
            # 任意拓扑里「第一个 R」不等于高频截距（中间可能还串着别的 R），
            # 直接拿模型在最高频的实部比：那才是高频极限。
            zm_ = dg.get('zmodel')
            rs = (float(np.real(np.asarray(zm_)[-1]))
                  if zm_ is not None and len(zm_) else np.nan)
        else:
            rs = p.get('Rs', np.nan)
        rs_dev = 100*(rs-rs_hf)/rs_hf if rs_hf else np.nan
        if np.isfinite(rs_dev) and abs(rs_dev) > 25:
            hard.append(f'Rs 偏差 {rs_dev:+.1f}% >25%')
        elif np.isfinite(rs_dev) and abs(rs_dev) > 10:
            warn.append(f'Rs 偏差 {rs_dev:+.1f}%')
        # 自定义拓扑：逐参数看是否贴上/下界。文献电路照抄过来最常见的失败
        # 就是「多出来的那一支」被优化器推到 1e7（开路）或 1e-3（短路），
        # 此时 BIC 再低也是靠退化挣来的，必须写出来。
        if md_.get('custom') and dg.get('p') is not None:
            pn2 = md_.get('param_names') or []
            bnd = md_.get('bounds')
            if (isinstance(bnd, (tuple, list)) and len(bnd) == 2
                    and len(bnd[0]) == len(pn2) == len(dg['p'])):
                hits = []
                for nm2, v2, h2, l2 in zip(pn2, dg['p'], bnd[1], bnd[0]):
                    if h2 > 0 and v2 >= h2*(1 - 1e-3):
                        hits.append(f'{nm2} 贴上界 {h2:.3g}（该支路近乎开路/失效）')
                    elif l2 and (v2 <= l2*(1 + 1e-3) if l2 > 0
                                 else v2 <= l2*(1 - 1e-3)):
                        hits.append(f'{nm2} 贴下界 {l2:.3g}（该元件退化成短路）')
                if hits:
                    warn.extend(hits[:3])
        # 用 _cpe_index_name，别再用 len(kk)==2 的土判据：n_b 会被漏掉
        ns = [v for kk, v in p.items() if _cpe_index_name(kk)]
        # 上界不再按数值剔除。n→1 时 ZARC 是否该降为 RC，属嵌套模型检验
        # （ΔBIC / RWP），交给 decide 末尾的降维路径判定；硬删只会把统计上
        # 显著更优的 ZARC 换成更差的 RC。
        # 依据 tools/B325_n_boundary_probe.json：60 dB、同 seed/网格下，
        # n=0.985 的 ZARC 比 RC 好 183.1 BIC，n=0.995 好 33.8；而 RC 在
        # n=0.985/0.99 的 RWP 是预算的 2.3×/1.5×。上界仅在 n 越过拟合
        # 上界（1.0，即模型边界失守）时仍判硬界。
        if any(v <= 0.32 or v > 1.0 for v in ns):
            hard.append('CPE 指数贴界')
        elif any(v >= 0.98 for v in ns):
            warn.append(f'CPE 指数接近理想电容（n={max(ns):.4f}≥0.98），'
                        f'降维待 ΔBIC/RWP 证据判定')
        if dg.get('q_bound', False):
            hard.append('Q 贴界（对数空间）')
        if dg.get('rs_at_lo', False):
            hard.append('Rs 贴下界（某弧退化成纯电阻抢走 Rs）')
        # 弧退化：某弧的 R 贴上界（该弧开路，等于白加一个参数）或下界
        # （短路，该弧在模型里存在但数据不需要它）。判据是参数自己的 bounds，
        # 不是相关系数——相关系数是「两个参数互相抵消」，这是「一个参数自己
        # 就不该在模型里」。实测 42 条合成谱里 K=2/K3 有大量 R1/R2 压到
        # 0.45–0.65 Ω（下界），旧版完全不报，高 K 因此永远赢。
        _alo = dg.get('arc_at_lo') or []
        if _alo:
            hard.append(('/'.join(_alo) + ' 贴下界（该弧退化成短路，'
                         '参数不被数据需要）'))
        if m in _usurp:
            hard.append(_usurp[m])
        # 多起点稳定性：最优解至少被一半起点重复找到即可。bmdrt 不用这个门
        # （它用 R̂/ESS/LOO）；对 LS 来说 K≥2 的多起点 landscape 天然更崎岖，
        # 0.8 的旧阈值会把 bmdrt 合法选出的 K=2 也挡掉。
        if dg.get('frac_best', 1.0) < 0.5:
            # V-K* 由 build_circuit 生成、一律带 custom=True，于是这道门对
            # 18 条 V + 3 条 P 静默失效。**试过收紧，结论是别动**：
            # 把判据换成「有没有拿到结构化初值（opt.n_struct）」后，42 条基准
            # 里 #41 的 V-K3-ZARC（rwp 0.433%、物理正确）因 frac_best<0.5 被
            # 硬剔，算法退到 V-K2-ZARC-Wo（rwp 3.192%，差 7.4 倍）。K≥2 的
            # LS landscape 天然崎岖，「不到半数起点落进最优盆地」在这一族里
            # 是常态，不是「解错了」的可靠信号；拿它当硬门会挑出明显更差的解。
            # 所以这里保持原样：custom 的拓扑提示、n_struct 的诊断值都留着，
            # 但门只对 NA 族（custom=False）生效。
            if md_.get('custom'):
                # 自定义拓扑没有模板那套初值先验，landscape 天生更崎岖，
                # 「半数起点收敛到同一解」用不上；只提示，不剔除。
                warn.append(f'多起点不一致（最优解占 {dg.get("frac_best", 0):.0%}，'
                            '自定义拓扑初值不适用，建议换起点复核）')
            else:
                hard.append(f'多起点不稳（最优起点占比 {dg.get("frac_best", 0):.2f}）')
        # 参数可信度：看**相对标准误**，不看相关系数。
        # 相关系数高是 RQ 元件的结构性问题（R、Q 通过 τ=(RQ)^(1/n) 互偿，
        # 连单弧 K1 都有 ρ=0.96），单凭 0.99 判「不可辨识」会把
        # 「相关但两个都准」和「相关且其中一个根本没定义」混为一谈。
        # 实测同一批候选：K1 ρ=0.96/R1 ±1.1%（可用）vs K2-W ρ=0.9959/R2 ±81%
        # （不可用）。所以硬门设在「电阻的 ± 值」上，ρ 降级为告警并点出是谁和谁。
        rel = dg.get('rel_se') or {}
        for nm3, v3 in rel.items():
            if not nm3.startswith('R') or not np.isfinite(v3):
                continue          # Rs / R1../ Rct / Rw1 / Rws1；Q、n、σ 不设门
            if v3 > 0.5:
                hard.append(f'{nm3} 标准误 ±{100*v3:.0f}%（该电阻不可辨识）')
            elif v3 > 0.2:
                warn.append(f'{nm3} 标准误 ±{100*v3:.0f}%')
        # 2026-12-11：SVD 条件数与 95% CI 越界（只告警，不改判型）
        cnd = dg.get('cond_number')
        if cnd is not None and np.isfinite(cnd) and cnd > 1e6:
            warn.append(f'条件数 {cnd:.1e}（参数尺度病态，CI 可能偏窄）')
        _cio = dg.get('ci_outside') or []
        _pn3 = md_.get('param_names') or []
        _bad_ci = [_pn3[i] for i, v in enumerate(_cio)
                   if v and i < len(_pn3)]
        if _bad_ci:
            warn.append('95% CI 越界：' + '/'.join(_bad_ci[:4]) + '（区间不可靠）')
        if dg.get('max_corr', 0.0) >= 0.99:
            ct = dg.get('corr_top')
            # 同一弧的 Q↔n 天生共线：CPE 的这两个参数互相补偿，实测几乎每条谱
            # 都报 ρ≈0.997。把它当告警天天弹，用户就对所有告警免疫了——而真正
            # 要提防的是**跨元件**共线（老 L4 真值的 R2↔R3 ρ=0.999998，那才是
            # 「数据分不出这两个电阻」，直接导致 R2 标准误 ±127%）。同弧 Q↔n
            # 的实际后果是参数 CI 偏宽，上面那条「95% CI 越界」已经单独报过。
            _a, _b = (ct[0], ct[1]) if ct else ('', '')
            _same_arc_qn = (len(_a) == 2 and len(_b) == 2
                            and {_a[0], _b[0]} == {'Q', 'n'}
                            and _a[1:] == _b[1:])
            if not _same_arc_qn:
                warn.append('参数强相关' + (f'（{_a}↔{_b} ρ={ct[2]:.4f}）'
                                           if ct else ''))
        ids, taus = _tau_list(p, m)
        tau_sep = (max(np.log10(max(taus)/min(taus)), 0.0) if len(taus) >= 2
                   and min(taus) > 0 else np.nan)
        if len(taus) >= 2 and np.isfinite(tau_sep) and tau_sep < 0.5:
            hard.append(f'多弧 τ 间距 {tau_sep:.2f} dec 重合退化')
        # 峰位出窗：只记录
        peak_out = []
        if f_lo is not None and len(taus):
            for i, t in zip(ids, taus):
                f0 = 1.0/(2*np.pi*t)
                if f0 < f_lo:
                    peak_out.append(f'R{i}/Q{i} 峰位 {f0:.3g} Hz < f_min')
                elif f0 > f_hi:
                    peak_out.append(f'R{i}/Q{i} 峰位 {f0:.3g} Hz > f_max')
        # 弧没闭合时，「最慢过程的峰位」就是 R 的外推倍率：峰位在 f_min 的
        # 一半以外（>2 倍）说明这个 R 基本靠外推，与 n 贴界同级的不可辨识。
        # 1.2V 的 K2：τ=2.4 s → 0.066 Hz（f_min 的 1/1.5）→ 留；
        # 0.7V 的 K1-W：τ=10 s → 0.016 Hz（1/6）→ 剔。
        if not arc_closed and not allow_extrapolate:
            _ts = _slow_tau(p, m)
            if _ts and f_lo:
                _fa = 1.0/(2*np.pi*_ts)
                if _fa < f_lo/2.0:
                    hard.append(f'弧尾外推（最慢过程峰位 {_fa:.3g} Hz < '
                                f'f_min/2={f_lo/2:.3g} Hz）')
        # X 族专属诊断：特殊弧没有物理 ZARC τ，单列形式峰与扩散特征频率的
        # 重叠告警，并把「不适用 V 的 τ 间距硬门」明确记下来（不静默跳过）。
        _xd = None
        if md_.get('family') == 'X':
            _xd = _x_feature_diag(m, p, 2*np.pi*np.asarray(f, float)
                                  if f is not None else None, md_)
            if _xd.get('overlap_dec') is not None and _xd['overlap_dec'] < 1.0:
                warn.append(_xd['note'])
            else:
                warn.append('X 特殊弧 τ_form 仅形式对照，不作物理 ZARC 时间常数；'
                            'V 的弧间 τ 间距门对本拓扑不适用（已跳过）')
        # 多解诊断：纯告警，不剔除。见 _signature_diagnose 注释。
        _sig = _signature_diagnose(dg, m)
        if _sig:
            warn.append(_sig)
        diag[m] = dict(hard=hard, warn=warn, peak_out=peak_out,
                       tau_sep=tau_sep, rs_dev=rs_dev,
                       signature=_sig, x_features=_xd)

    # ---- 弧尾超窗（所有候选的主峰都在窗口外）----
    # 不再一刀切 NONE：f_peak 贴在最低频，只说明「弧没闭合」，不说明「一定
    # 外推了几十倍」。判据换成 chosen 自己最慢那个过程的峰位离窗口多远——
    #   1.2V：τ_slow≈2.4 s → 0.066 Hz，只是 f_min(0.1 Hz) 的 1/1.5，弧其实
    #         差一点就闭合了，R2 的 ± 只有 21%，另一款软件同样直接报 6.116 Ω；
    #   0.7V：τ_slow≈10 s → 0.016 Hz，是 f_min 的 1/6，R1 被外推到 12 kΩ，
    #         那种才该留白。
    # 所以先照常选（弧尾不参与选择），选完再按 chosen 的 τ 决定「轻度超窗」
    # （保留 + 标注）还是「真外推」（NONE）。
    arc_closed = (f_peak is None) or (f_peak > 0.15)
    ok = [m for m in order if not diag[m]['hard']
          and np.isfinite(fits[m].get('bic', np.nan))]
    if not ok:
        # 全部候选都被硬门拦下：不给假答案。winner（BIC 最优）照常返回——
        # 前端在「不可采纳」时本来就用 winner 画拟合线（模型下拉的
        # 「自动（改用 winner）」、图例的「拟合线(winner)」），所以留空不丢信息。
        # 早先这里塞的是 fallback='M3_arc_W'：那是手写遗留模型，**不在当前
        # 候选池里**，chosen 于是指向一个从未拟合过的名字——前端按名字查不到
        # 拟合结果，模型列只能显示一列「—」；而 arc_closed 为 False 时下面
        # `fits[chosen]` 会直接 KeyError。两个都是假答案的代价。
        chosen = None
        _others = [m for m in order if m != winner][:2]
        reason = (f'无候选通过可用门（共 {len(order)} 条）：BIC 最优 {winner} 被剔除：'
                  + '/'.join(diag[winner]['hard'])
                  + ('；' + '；'.join(f'{m}: {"/".join(diag[m]["hard"])}'
                                      for m in _others) if _others else '')
                  + '；建议换起点或放宽约束后复核')
    else:
        bic_w = min(fits[m]['bic'] for m in ok)
        best_ok = min(ok, key=lambda m: fits[m]['bic'])
        close = [m for m in ok if fits[m]['bic'] - bic_w < 6]
        # 简约优先：难以区分的候选里取 K 最小；同 K 取无扩散、无 L
        def _simp(m):
            md = MODELS.get(m, {})
            k = _k_of(m)
            return (k if k is not None else 99,
                    0 if not md.get('diffusion') else 1,
                    1 if md.get('with_L') else 0,
                    fits[m]['bic'])
        chosen = min(close, key=_simp)
        w = diag[chosen]['warn']
        reason = ('BIC 近优集合内简约优先'
                  if chosen != best_ok else 'BIC 最优且通过可用门')
        if chosen != best_ok:
            reason += (f'（{chosen} 与可用最优 {best_ok} ΔBIC='
                       f'{fits[chosen]["bic"]-bic_w:.1f}<6）')
        # ---- 同族跨 K 聚合：ΔBIC<6 在这批谱上几乎不起作用（n=122 时 1 个
        # 参数折成相对残差只有 1.4e-5），改用「每弧改善 vs 1/√k」判「该不该
        # 再增一档」。只在未与 BIC 最优冲突时采用，见 _kaggr_decide。
        _ka, _kn = _kaggr_decide(ok, fits, bic_w)
        if _ka is not None and _k_of(_ka) is not None \
                and _k_of(_ka) < (_k_of(chosen) or 99):
            chosen = _ka
            reason = 'BIC 近优集合内判「增 K 无实质收益」' + _kn
            w = diag[chosen]['warn']
        if w:
            reason += '；告警：' + '；'.join(w)
        # BIC 最优者若被硬门剔除，必须说明——否则用户看到「我的电路 BIC
        # 明显更好却没被采纳」无从判断（例如 9 参数电路里有 3 个参数贴界，
        # 残差是靠退化成更简电路挣来的）。
        if winner != chosen and diag.get(winner, {}).get('hard'):
            reason += (f'；BIC 最优的 {winner} 被剔除：'
                       + '/'.join(diag[winner]['hard']))
        # 其他「BIC 明显优于采纳者、却被硬门剔除」的候选也点名。
        # 只报全局最优那一个时，用户看到采纳模型的残差差一大截、却不知道
        # 更好的那个为什么没选上（典型：V-K2-ZARC-Wo 的 RMSE 好 40%，但
        # max_corr=1.0、多起点只有 17% 收敛 —— 是数值病态，不是更优的
        # 物理模型；NUTS 有先验正则，同拓扑反而能稳住，两边结论不同属正常）。
        _rej = [m for m in order
                if m != chosen and m != winner and diag[m]['hard']
                and np.isfinite(fits[m]['bic'])
                and fits[m]['bic'] < fits[chosen]['bic'] - 6]
        if _rej:
            _rej = sorted(_rej, key=lambda m: fits[m]['bic'])[:3]
            reason += '；更优但被剔除：' + '；'.join(
                f'{m}（' + '/'.join(diag[m]['hard']) + '）' for m in _rej)
        if diag[chosen]['peak_out']:
            reason += '；' + '；'.join(diag[chosen]['peak_out'])

    # ---- ZARC→RC 降维检查（2026-12-13 新增）----
    # 当 chosen 是 ZARC 模型且 n 值接近上界时，尝试降维为 RC。
    # 降维条件：
    #   1. chosen 是 V-K*-ZARC* 模型（不含扩散/感抗）
    #   2. 所有 CPE 指数 n > 0.97（接近理想电容）
    #   3. 对应的 RC 模型在候选池中存在
    #   4. RC 模型的 BIC 不差于 ZARC（ΔBIC < 6）
    # 如果满足条件，用 RC 替代 ZARC，并在 reason 中说明。
    if chosen is not None and chosen.startswith('V-K') and 'ZARC' in chosen:
        # 检查是否是 ZARC 模型（不含扩散/感抗）
        md_chosen = MODELS.get(chosen, {})
        if not md_chosen.get('diffusion') and not md_chosen.get('with_L'):
            # 提取 n 值
            p_chosen = fits[chosen].get('params', {})
            ns = [v for kk, v in p_chosen.items() if _cpe_index_name(kk)]
            if ns and all(n > 0.97 for n in ns):
                # 检查对应的 RC 模型是否存在
                K = _k_of(chosen)
                rc_name = _vk_name(K, 'RC') if K else None
                if rc_name and rc_name in fits:
                    # 比较 BIC
                    bic_rc = fits[rc_name].get('bic')
                    bic_zarc = fits[chosen].get('bic')
                    if (bic_rc is not None and bic_zarc is not None
                            and np.isfinite(bic_rc) and np.isfinite(bic_zarc)
                            and bic_rc - bic_zarc < 6):
                        # RC 模型的 BIC 不差于 ZARC，降维
                        old_chosen = chosen
                        chosen = rc_name
                        reason = (f'ZARC→RC 降维（n={min(ns):.4f}>{0.97}，'
                                  f'ΔBIC={bic_rc-bic_zarc:.1f}<6）；' + reason)
                        # 更新 diag 中的 warn
                        if 'warn' not in diag[rc_name]:
                            diag[rc_name]['warn'] = []
                        diag[rc_name]['warn'].append(
                            f'从 {old_chosen} 降维（n={min(ns):.4f}）')

    # ZARC→RC 简化：在 decide() 返回前调用
    # 使用两层决策机制 + 真重拟合 + 支持 per-arc 简化
    try:
        from zarc_rc_reduction_integration import try_zarc_to_rc_reduction
        
        # 尝试降维
        reduction_result = try_zarc_to_rc_reduction(chosen, fits, f, z)
        
        if reduction_result and reduction_result['accepted']:
            # 降维被接受，更新 chosen 和 reason
            old_chosen = chosen
            chosen = reduction_result['target_model']
            reason = (f'ZARC→RC 降维（{reduction_result["decision"]["reason"]}）；' + reason)
            
            # 记录降维信息到诊断
            if 'zarc_rc_reduction' not in diag:
                diag['zarc_rc_reduction'] = []
            diag['zarc_rc_reduction'].append({
                'original_model': old_chosen,
                'target_model': chosen,
                'arcs_to_reduce': reduction_result['arcs_to_reduce'],
                'decision': reduction_result['decision'],
            })
            
            print(f'[ZARC→RC 简化] 接受：{old_chosen} → {chosen}')
        elif reduction_result:
            # 降维被拒绝，记录原因
            print(f'[ZARC→RC 简化] 拒绝：{reduction_result["decision"]["reason"]}')
        else:
            # 不适用降维（非 ZARC 模型等）
            pass
            
    except Exception as e:
        # 简化失败不影响主流程
        print(f'[ZARC→RC 简化] 跳过（异常: {e}）')
        import traceback
        traceback.print_exc()

    # ---- 弧尾复核：按 chosen 自己的最慢过程再判一次 ----    # 候选级门（弧尾外推）已经剔掉了「慢弧峰位 < f_min/2」的候选，这里兜住
    # 两种情况：① 全部候选都不过门、只剩 fallback；② chosen 的慢弧刚好卡在
    # 2 倍线上。另外要区分「弧没闭合」与「低频端本来就只有扩散尾」——
    # 后者（如 1.3V 的 K1-W：慢弧 659 Hz，低频抬升来自 σ）不该按弧尾判。
    if chosen is not None and not arc_closed:
        _t = _slow_tau(fits[chosen].get('params') or {}, chosen)
        _fa = (1.0/(2*np.pi*_t)) if _t else None
        if allow_extrapolate:
            reason = '弧尾超窗（已勾选允许外推，τ/Rct 谨慎引用）；' + reason
        elif _fa is None or (f_lo and _fa >= f_lo):
            reason = ('低频端未见弧闭合（-Z" 峰贴 f_min，尾部由扩散承担，'
                      '不按弧尾判）；' + reason)
        elif f_lo and _fa >= f_lo/2.0:
            reason = (f'弧尾轻度超窗（最慢过程峰位 {_fa:.3g} Hz ≈ '
                      f'f_min {f_lo:.3g} Hz 的 1/{f_lo/_fa:.1f}，'
                      'R/τ 含外推）；' + reason)
        else:
            chosen = None
            reason = ('弧尾超窗，τ/Rct 不可辨（最慢过程峰位 '
                      + (f'{_fa:.3g} Hz' if _fa else '未知')
                      + f'，f_min={f_lo:.3g} Hz）')

    # ---- 采纳门槛：唯一幸存者 ≠ 能描述这条谱 ----
    # chosen 是「过了数值门里最好的」，但若它比全池最优（含被剔除的）差一大截，
    # 说明真正贴合这条谱的结构在数值上不可辨识（n 贴界 / max_corr≈1 / 多起点
    # 只 25% 收敛）。这时不能把 K1 的 Rct、τ 当结论引用，必须显式标出来。
    # 采纳门槛的"全池最优"只算**收敛候选**。新放行的 grade=0 对照曲线
    # 虽然显示，但它的 Rwp 不能拉低基准——否则原本可采纳的 chosen 会被
    # 一个未收敛链的假性小残差连累成"不可采纳"，那是改判据，不是放宽显示。
    adopt_pool = [m for m in order
                  if not (fits[m].get('params') or {}).get('unconverged')]
    # 中段残差（结构证据）一并送进去：全谱 Rwp 打平时，中段仍可能被侧翼碾压，
    # 那同样是「结构缺失」而不是「刚好够用」（见 adopt_gate docstring）。
    adopt = adopt_gate(chosen,
                       {m: fits[m].get('rwp_w') for m in adopt_pool},
                       band_by_model={m: fits[m].get('band')
                                      for m in adopt_pool})
    if adopt is not None:
        reason = adopt_note(adopt) + reason
        if adopt.get('mid_flank'):
            reason = reason + '；中段对照：' + mid_flank_note(adopt['mid_flank'])

    # ---- 候选排序（多输出）----
    # 中段（结构证据）基准：按中段残差升序取前 3 名。verdict 里给「中段比
    # 采纳者好多少倍」一个出口——全谱 BIC 说话时，这一列常常是唯一能解释
    # 「为什么高 K 的 BIC 更好却没被采纳」的信息（中段已经追平/更好）。
    _mids = sorted(((float((fits[m].get('band') or {}).get('mid') or np.inf), m)
                    for m in order if fits[m].get('band')), key=lambda x: x[0])
    _mid_set = {m for _, m in _mids[:3]}
    _mid_ch = ((fits[chosen].get('band') or {}).get('mid')
               if chosen in fits else None)
    _mid_best = _mids[0][0] if _mids else np.inf

    def _mid_tag(m):
        mv = (fits[m].get('band') or {}).get('mid')
        if mv is None:
            return ''
        if m == chosen:
            return '' if (not _mid_ch or _mid_ch <= _mid_best*1.15) \
                else f'｜中段 {mv:.2f}% 为池内最优 {_mid_best:.2f}% 的 {_mid_ch/_mid_best:.1f}×'
        if m in _mid_set and _mid_ch:
            if mv > 0 and _mid_ch/mv >= MID_FLANK_MIN_RATIO \
                    and _mid_ch - mv >= MID_FLANK_MIN_GAP:
                return f'｜中段 {mv:.2f}%（采纳者 {_mid_ch:.2f}%，差 {_mid_ch/mv:.1f}×）'
        return ''

    def _verdict(m):
        if m == chosen:
            _unc = bool((fits[m].get('params') or {}).get('unconverged'))
            _base = '采纳（残差超门槛）' if adopt else '采纳'
            return _base + ('（未收敛）' if _unc else '') + _mid_tag(m)
        if m == fallback:
            return '回退'
        if diag[m]['hard']:
            return '剔除：' + '/'.join(diag[m]['hard'])
        d = fits[m]['bic'] - fits[winner]['bic']
        if d < 2:
            return '与最优难以区分' + _mid_tag(m)
        if d < 6:
            return '稍弱' + _mid_tag(m)
        if d < 10:
            return '明显更差' + _mid_tag(m)
        return '基本无支持' + _mid_tag(m)
    # 门槛与拟合目标同源：一律用加权 Rwp（见 _resid_quality 的说明）。
    # 不加权 Rwp 只作展示——用它当门槛会与 BIC 打架（加权更优、不加权更差
    # 的模型会被误剔除）。
    # 候选排序：把**所有真跑过的**候选都列出来（含被硬门剔除的），采纳者置顶。
    # 以前只留 chosen/回退/winner 加上「rwp 在最优 1.5 倍内」的少数几个，结果
    # 中段被剔除的候选（K2-W、K2-Wo…）连行都没有：用户既看不到它的 Rwp/± 值，
    # 也没法在「逐条样式 → 模型」里选它出图，只能反复问「为什么它不能输出」。
    # 现在整池都在，verdict 里写明每一条为什么被剔。
    keep = ([chosen] if chosen else []) + [m for m in order
                                          if m != chosen
                                          and not fits[m].get('skipped', False)]
    keep = list(dict.fromkeys(keep))
    # ---- 排序键说明（挂在 ranking 第 0 行上，前端表格标题直接引用）----
    # 用户最容易踩的坑：表里 `rmse` 列不加权、`rwp_w` 列加权、排序却按 BIC
    # （=加权残差 + 参数惩罚）。三者可以合法地给出相反的先后——实测
    # MoO3-OER-0.9V 的 K1-W（rmse 1.82%，Rwp_w 3.42%）vs K1-Ws（rmse 3.51%，
    # Rwp_w 2.22%）：不加权看 W 好一倍，加权看 Ws 好一档，BIC 跟加权站一起。
    # 不是 bug，是两个量回答不同的问题（低频大弧 vs 全频段按比例）。所以
    # 表里同时给 `bic`/`rwp_w`/`rmse` 三列，并在 metric_note 里写清口径。
    _metric_note = ('按加权 BIC 升序（采纳者置顶）：BIC 由模量加权残差 '
                    'Σ|Zm−Z|²/|Z|² 计算，与 rwp_w 同源；rmse 列不加权，'
                    '两者可能给出相反次序')
    ranking = [dict(model=m, metric='BIC',
                    value=(round(float(fits[m]['bic']), 2)
                           if np.isfinite(fits[m]['bic']) else None),
                    delta=(round(float(fits[m]['bic']-fits[winner]['bic']), 2)
                           if np.isfinite(fits[m]['bic']) else None),
                    rmse=round(float(fits[m]['rmse']), 5),
                    rwp=(round(float(fits[m]['rwp']), 3)
                         if np.isfinite(fits[m].get('rwp', np.nan)) else None),
                    rwp_w=(round(float(fits[m]['rwp_w']), 3)
                           if np.isfinite(fits[m].get('rwp_w', np.nan)) else None),
                    acf=(round(float(fits[m]['acf']), 3)
                         if np.isfinite(fits[m].get('acf', np.nan)) else None),
                   alarm=_acf_note(fits[m].get('acf')),
                   K=_k_of(m),
                   mid=((fits[m].get('band') or {}).get('mid')),
                   verdict=_verdict(m)) for m in keep]
    if ranking:
        # 存在第一行（前端读 ranking[0].metric / metric_note 填表头与 tooltip）
        ranking[0]['metric_note'] = _metric_note
        _bw = min((r['value'] for r in ranking if r['value'] is not None),
                  default=None)
        if _bw is not None:
            ranking[0]['metric_best'] = _bw
    cd = diag.get(chosen) or diag.get(fallback) or dict(tau_sep=np.nan, rs_dev=np.nan)
    pruned = [m for m in order if fits[m].get('skipped', False)]
    # 返回里带 gates=diag（逐候选的 hard/warn/peak_out/tau_sep）：决策过程是
    # 「哪道门拦了谁」，只给一句 reason 说不清 16 个候选的全貌；诊断脚本和以后
    # 的候选明细面板都从这里取，不进 state（server 只挑固定字段落盘）。
    # 低频可靠性记账（2026-12-09）：用 chosen 最慢过程的峰位相对 f_min 的
    # 距离作只读指标，不做额外拟合。已完成的全谱窗口扫描见 ls_diagnostics/
    # （14 谱验证：7 条从一开始低频不可信，与 DRT 边缘峰互证）。
    _lfr = 'unknown'
    if f_lo is not None and chosen in fits:
        _chosen_params = fits[chosen].get('params') or {}
        _ts = _slow_tau(_chosen_params, chosen)
        if _ts:
            _fa = 1.0 / (2 * np.pi * _ts)
            _ratio = _fa / f_lo
            _lfr = ('reliable' if _ratio >= 1.0 else
                    ('near_edge' if _ratio >= 0.5 else 'extrapolated'))
    dbic_chosen = (float(fits[chosen]['bic']-fits[winner]['bic'])
                   if chosen in fits else None)
    return dict(chosen=chosen, reason=reason, winner=winner, dbic=dbic,
                dbic_chosen=dbic_chosen,
                tau_sep=cd['tau_sep'], tau_ok=True,
                stab_ok=not diag[winner]['hard'], arc_closed=arc_closed,
                rs_dev_pct=cd['rs_dev'], ranking=ranking, keep=keep,
                pruned=pruned, adopt=adopt, gates=diag, style='bmdrt',
                low_f_reliability=_lfr)


def _decide_classic(fits, z, rs_hf, f_peak, fallback, allow_extrapolate):
    """旧四门决策（与 moo3_analysis/fit_models.py 同构），向后兼容。"""
    fallback = fallback if fallback in fits else FALLBACK
    order = sorted(fits, key=lambda m: fits[m]['bic'])
    winner = order[0]
    dbic = fits[order[1]]['bic']-fits[winner]['bic'] if len(order)>1 else np.nan
    if rs_hf is None:
        rs_hf = float(np.median(z.real[-3:]))
    p = fits[winner]['params']; dg = fits[winner]
    rs = p.get('Rs', np.nan)
    rs_dev = 100*(rs-rs_hf)/rs_hf if rs_hf else np.nan
    rs_ok = abs(rs_dev) < 10
    ns = [v for kk, v in p.items() if _cpe_index_name(kk)]   # 含 n_b
    n_ok = all(0.32 < v < 0.98 for v in ns) if ns else True
    q_ok = not dg.get('q_bound', False)
    stab_ok = (dg.get('frac_best', 1.0) >= 0.8) and (dg.get('max_corr', 0.0) < 0.99)
    arc_ids = sorted({int(k[1:]) for k in p if re.fullmatch(r'R\d+', k)
                      and f'Q{k[1:]}' in p and f'n{k[1:]}' in p})
    tau_sep = np.nan; tau_ok = True
    if len(arc_ids) >= 2:
        taus = [(p[f'R{i}']*p[f'Q{i}'])**(1.0/p[f'n{i}']) for i in arc_ids]
        tau_sep = max(np.log10(max(taus)/min(taus)) if min(taus)>0 else np.inf, 0)
        tau_ok = 1.0 < tau_sep < 3.0
    arc_closed = (f_peak is None) or (f_peak > 0.15)
    if not arc_closed and not allow_extrapolate:
        chosen, reason = None, '弧尾超窗，τ/Rct 不可辨'
    elif not arc_closed and allow_extrapolate:
        if rs_ok and n_ok and q_ok and tau_ok and stab_ok:
            chosen = winner
            reason = '弧尾超窗，按 BIC 强制采纳（τ/Rct 为外推，谨慎引用）'
        else:
            chosen = fallback
            reason = '弧尾超窗，强制采纳回退模型（τ/Rct 为外推，谨慎引用）'
    elif not rs_ok:
        chosen, reason = fallback, f'Rs 偏差 {rs_dev:+.1f}% >10%'
    elif not n_ok:
        chosen, reason = fallback, 'CPE 指数贴界'
    elif not q_ok:
        chosen, reason = fallback, 'Q 贴界（对数空间）'
    elif not tau_ok:
        chosen, reason = fallback, f'多弧 τ 间距 {tau_sep:.1f} dec 退化'
    elif not stab_ok:
        chosen, reason = fallback, '多起点不稳/参数强相关'
    else:
        chosen, reason = winner, 'BIC 最优且通过全部门'
    def _verdict(m):
        if m == chosen:
            return '采纳'
        if m == fallback:
            return '回退'
        d = fits[m]['bic'] - fits[winner]['bic']
        if d < 2:
            return '与最优难以区分'
        if d < 6:
            return '稍弱'
        if d < 10:
            return '明显更差'
        return '基本无支持'
    # 门槛与拟合目标同源：一律用加权 Rwp（见 _resid_quality 的说明）。
    # 不加权 Rwp 只作展示——用它当门槛会与 BIC 打架（加权更优、不加权更差
    # 的模型会被误剔除）。
    rwps = [fits[m].get('rwp_w', np.inf) for m in order]
    min_rwp = min([v for v in rwps if np.isfinite(v)], default=np.inf)
    keep = []
    for m in order:
        d = fits[m]
        rwp = d.get('rwp_w', np.inf)
        acf = d.get('acf', np.nan)
        if m in (chosen, fallback):
            keep.append(m)
        elif (np.isfinite(rwp) and rwp <= max(min_rwp*1.5, min_rwp+0.3)):
            keep.append(m)
        if len(keep) >= 3:
            break
    for m in (chosen, fallback):
        if m and m not in keep:
            keep.append(m)
    if winner not in keep:
        keep.insert(min(1, len(keep)), winner)
    keep = list(dict.fromkeys(keep))[:4]
    ranking = [dict(model=m, metric='BIC',
                    value=(round(float(fits[m]['bic']), 2)
                           if np.isfinite(fits[m]['bic']) else None),
                    delta=(round(float(fits[m]['bic']-fits[winner]['bic']), 2)
                           if np.isfinite(fits[m]['bic']) else None),
                    rmse=round(float(fits[m]['rmse']), 5),
                    rwp=(round(float(fits[m]['rwp']), 3)
                         if np.isfinite(fits[m].get('rwp', np.nan)) else None),
                    rwp_w=(round(float(fits[m]['rwp_w']), 3)
                           if np.isfinite(fits[m].get('rwp_w', np.nan)) else None),
                    acf=(round(float(fits[m]['acf']), 3)
                         if np.isfinite(fits[m].get('acf', np.nan)) else None),
                    alarm=_acf_note(fits[m].get('acf')),
                    verdict=_verdict(m)) for m in keep]
    return dict(chosen=chosen, reason=reason, winner=winner, dbic=dbic,
                tau_sep=tau_sep, tau_ok=tau_ok, stab_ok=stab_ok,
                arc_closed=arc_closed, rs_dev_pct=rs_dev, ranking=ranking,
                keep=keep, style='classic')



def _arc_layout(names):
    """param_names 是不是 V 族的「[Rs] + K×(R,Q,n) + [sigma][L]」布局。

    热启动池是按 diffusion 档（key = md['diffusion']）共享的，V / N / P 三族
    在「无扩散」这一档会落进同一个 key。而 `_warm_split` 原来只校验「目标比
    源多 3 个参数」，于是 P-3branch（9 参）会去接 V-K1-ZARC-W（6 参）的解，
    把最后一个弧的 R 对半分硬凑成 9 个初值——对并列骨架毫无意义。实测 L4 三支路
    在全池里 P-3branch 只到 11.0%，单独拟合却是 0.315%。除了初值坏，`p0x`
    非空还会让起点数从 9 砍到 5，双重打击。这里按布局把跨族的拆解挡掉。
    """
    if not names:
        return False
    body = list(names[1:])
    if body and re.fullmatch(r'L\d+', body[-1]):
        body = body[:-1]
    if body and body[-1] == 'sigma1':
        body = body[:-1]
    if not body or len(body) % 3:
        return False
    for i in range(0, len(body), 3):
        if not (body[i].startswith('R') and body[i + 1].startswith('Q')
                and body[i + 2].startswith('n')):
            return False
    return True


def _warm_split(model_from, model_to, p):
    """把一个 K 弧解拆成 K+1 弧的起点（warm start）。

    参数布局（V-K* 族）：[Rs] + K×(R,Q,n) + [sigma]。
    拆法：最后一个弧的 R 对半分，τ 上下各偏 0.6 dec，n 沿用。新 K 的起点
    已落在数据附近，不必靠随机初值重新摸索——K≥2 的收敛次数明显下降。
    """
    mf, mt = MODELS.get(model_from), MODELS.get(model_to)
    if not mf or not mt or p is None:
        return None
    pf, pt = mf.get('param_names') or [], mt.get('param_names') or []
    if len(pt) != len(pf) + 3:
        return None
    # 跨族不许拆：N / P 族的参数不是 (R,Q,n) 三元组，拆出来的初值是垃圾。
    if not (_arc_layout(pf) and _arc_layout(pt)):
        return None
    wf = bool(pf) and pf[-1] == 'sigma1'
    wt_ = bool(pt) and pt[-1] == 'sigma1'
    if wf != wt_:
        return None
    k = (len(pf) - 1 - (1 if wf else 0)) // 3
    if k < 1:
        return None
    arcs = [tuple(p[1 + 3*i: 4 + 3*i]) for i in range(k)]
    tail = list(p[1 + 3*k:])
    R, Q, nn = arcs[-1]
    nn = float(min(max(nn, 0.2), 1.0))
    tau = (max(R*Q, 1e-300)) ** (1.0/nn)
    splits = []
    for fac, share in ((10**-0.6, 0.5), (10**0.6, 0.5)):
        Ri = max(R*share, 1e-12)
        ti = max(tau*fac, 1e-12)
        splits.append((Ri, ti**nn/Ri, nn))
    q = [p[0]]
    for a in arcs[:-1] + splits:
        q.extend(a)
    q.extend(tail)
    return np.array(q, float)


def _drt_peaks(f, z):
    """面板 Gaussian-RBF DRT 的峰表 → [(tau, R_ohm), ...]，按阻力降序。

    **只用来给 LS 生成初值，不用来定 K**：DRT 的峰数对 λ 很敏感（λ 偏小会
    碎化出 5–6 个峰，λ 偏大会并峰），拿它定 K 就是 EISBatteryIntelligence 那
    种过拟合。峰位/峰幅却比随机初值准得多——实测用峰位起步，单条谱从 28.7s
    降到 2.3s，Rwp 持平或更好。

    失败（未装 scipy.signal / DRT 奇异）返回 None，调用方退回盲扫。
    """
    try:
        from drt_gaussian import analyze_peaks
    except Exception:
        return None
    try:
        r = analyze_peaks(f, z, lam=1e-3, mode='pyDRTtools',
                          lambda_method='manual', derivative_order=1,
                          shape_coeff=0.5)
    except Exception:
        return None
    pk = []
    for p in (r.get('peaks') or []):
        try:
            tau = float(p['tau']); R = float(p['resistance'])
        except Exception:
            continue
        if tau > 0 and R > 0:
            pk.append((tau, R))
    if not pk:
        return None
    pk.sort(key=lambda p: -p[1])
    return pk


def _drt_p0(model, f, z, peaks):
    """按 DRT 峰表构造 V-K* 模型初值（参数布局 [Rs] + K×(R,Q,n) + [sigma]）。

    取阻力最大的 K 个峰（一个峰的积分电阻就是它那条弧的 R），按 τ 升序排
    （高频弧在前，与 `_vk_circuit` 的书写顺序一致），Q 由 τ^n/R 反解。
    """
    m = MODELS.get(model)
    pn = (m or {}).get('param_names') or []
    if not pn or not pn[0].startswith('R') or not peaks:
        return None
    has_sig = 'sigma1' in pn
    # 只认 V-K* 的布局 [Rs] + K×(R,Q,n) + [sigma] + [L]。n/a 与 P 族的参数
    # 顺序不是这个（如 Rs,R1,Q1,n1,R_ad,tau_ad,Aw 或 Rs,Q1,n1,R1,Q2,n2,R2,
    # R3,L1），按位置硬填会把 R_ad 塞进 R2、Aw 塞进 n，起点全错——实测 29 条
    # 全池里光这一条就让 N 族的弧内扩散候选全部落到坏局部极小（L5/L6/L7 从
    # 0.29% 掉到 1.2%–7.8%）。所以先剥掉尾部的 sigma/L，再逐组校验 (R,Q,n)。
    body = list(pn[1:])
    if body and re.fullmatch(r'L\d+', body[-1]):
        body = body[:-1]
    if body and body[-1] == 'sigma1':
        body = body[:-1]
    if len(body) % 3:
        return None
    for _i in range(0, len(body), 3):
        if not (body[_i].startswith('R') and body[_i+1].startswith('Q')
                and body[_i+2].startswith('n')):
            return None
    n_arc = len(body) // 3
    if n_arc < 1:
        return None
    sel = sorted(peaks, key=lambda p: -p[1])[:n_arc]
    sel.sort(key=lambda p: p[0])
    if len(sel) < n_arc:                      # 峰不足：用中频占位
        mid_tau = float(np.exp(np.mean(np.log(np.maximum(f, 1e-12)))))
        mid_r = 0.1*float(np.ptp(np.real(z)))
        sel += [(mid_tau/(2*np.pi), max(mid_r, 1e-6))]*(n_arc - len(sel))
    rs = float(np.median(np.real(z[-3:])))
    q = [max(rs, 1e-9)]
    tot = 0.0
    for tau, R in sel:
        nn = 0.85
        R = max(float(R), 1e-9); tau = max(float(tau), 1e-12)
        q.extend([R, tau**nn/R, nn])
        tot += R
    if has_sig:
        q.append(max(0.1*tot, 1.0))
    return np.array(q, float)


def _apply_mask(f, z, mask):
    """坏点屏蔽：mask 是**导入序**的 0 基下标列表，与 rec['f'] 对齐。

    屏蔽在排序之前做——谱表里输入的下标和图上看到的点一一对应，不受
    内部按频率排序的影响。返回过滤后的 f/z。
    """
    f = np.asarray(f, float)
    z = np.asarray(z, complex)
    if mask:
        idx = np.asarray(sorted({int(i) for i in mask}), int)
        if idx.size and (idx.min() < 0 or idx.max() >= f.size):
            raise ValueError(f'坏点下标越界：{idx.min()}–{idx.max()}，'
                             f'谱只有 {f.size} 个点')
        keep = np.ones(f.size, bool)
        keep[idx] = False
        f, z = f[keep], z[keep]
        if f.size < 4:
            raise ValueError(f'屏蔽后只剩 {f.size} 个点，至少要留 4 个')
    # T13 兜底：正常入口（导入 / 快照 / 启动恢复）都已把重复频率点合并并写进
    # notes。这里若还能看到重复，说明数据绕过了那些入口——直接报错，不能让
    # 同一个频点按两次权重静默进残差（bm_real / fit_store 都是取平均的）。
    if np.unique(f).size != f.size:
        raise ValueError(f'该谱含 {f.size - np.unique(f).size} 个重复频率点，'
                         f'请重新导入（导入时会按 bm_real 同口径取平均）')
    return f, z


def _de_check_top(f, fits, w, z, max_models=2):
    """对 BIC 前 N 的候选做争议复核：DE 全局找更优解，仅更优才替换。

    触发口径（2026-12-11）：BIC 最优与次优差距 <6 时，说明候选池内部竞争
    接近；2–6 之间只在 max_corr>0.99 或 rel_se>0.5 时复核，避免把普通近优
    谱也拖慢。
    DE 预算：popsize=5、maxiter=45、tol=1e-6、polish=False、围绕 best 收窄，
    与 EIS Battery Intelligence 深度档一致。DE 结果只用于替换 p/params/zmodel
    与相关诊断，不改 BIC 排名来源（替换后 BIC 会重算）。
    """
    cand = [m for m in fits
            if fits[m].get('p') is not None and np.isfinite(fits[m]['bic'])]
    # 只有 1 个候选时不存在「争议」——DE 是给两个近优模型分胜负用的，
    # 单候选还跑一遍纯属白花 1–2 s（只填了一条自定义电路时就会踩到）。
    if len(cand) < 2 or not DE_GLOBAL_CHECK:
        return
    cand.sort(key=lambda m: fits[m]['bic'])
    if len(cand) > 1:
        gap = float(fits[cand[1]]['bic'] - fits[cand[0]]['bic'])
        if gap >= 6.0:
            return
        if gap >= 2.0:
            # 2–6 之间只在诊断真的冲突时才复核，避免把普通近优谱也拖慢
            r0 = fits[cand[0]]
            mc = r0.get('max_corr', np.nan)
            rel = r0.get('rel_se') or {}
            conflict = (np.isfinite(mc) and mc > 0.99) or any(
                np.isfinite(v) and v > 0.5 for v in rel.values())
            if not conflict:
                return
    for m in cand[:max_models]:
        r = fits[m]
        md = MODELS[m]
        b = md['bounds'](w, z) if callable(md['bounds']) else md['bounds']
        lo = np.array(b[0]); hi = np.array(b[1])
        tf = _param_transform(md, lo, hi, enabled=LOGSPACE_FIT)
        lo_e, hi_e = tf['lo_e'], tf['hi_e']
        wt = _weights_for_z(z)
        def objective(y):
            try:
                p = tf['decode'](y)
                with np.errstate(all='ignore'):
                    zm = md['z'](w, p)
                    rr = (zm-z)*wt
                    rr = np.concatenate([rr.real, rr.imag])
                if not np.all(np.isfinite(rr)):
                    return 1e100
                return float(np.dot(rr, rr))
            except Exception:
                return 1e100
        center = tf['encode'](np.asarray(r['p'], float))
        # 围绕 best 收窄：每维 ±min(0.5×全局跨度, max(0.2, |center|×0.5))
        de_lo, de_hi = [], []
        for i in range(len(center)):
            span = max(0.0, hi_e[i] - lo_e[i])
            half = min(0.5*span, max(0.2, abs(center[i])*0.5))
            de_lo.append(max(lo_e[i], center[i]-half))
            de_hi.append(min(hi_e[i], center[i]+half))
        try:
            de = differential_evolution(objective, list(zip(de_lo, de_hi)),
                                        seed=431, popsize=5, maxiter=45,
                                        tol=1e-6, polish=False, workers=1,
                                        x0=center, init='sobol')
            y_new = np.clip(de.x, lo_e, hi_e)
            # 局部抛光（与软件一致：DE 后再跑一次 bounded LS）
            def resid_loc(y):
                with np.errstate(all='ignore'):
                    rr = (md['z'](w, tf['decode'](y))-z)*wt
                rr = np.concatenate([rr.real, rr.imag])
                if not np.all(np.isfinite(rr)):
                    raise FloatingPointError
                return rr
            nfev_cap = int(min(3000, max(800, 160*md['nparam'])))
            loc = least_squares(resid_loc, y_new, bounds=(lo_e, hi_e),
                                max_nfev=nfev_cap, xtol=1e-9, ftol=1e-9,
                                gtol=1e-9, x_scale='jac')
            # 与当前 best 同口径比较：只有 cost 更小才替换
            old_rss = float(r.get('rss_w', np.inf))
            if loc.cost >= 0.5*old_rss:
                continue
            # 替换结果（与 fit_one 同口径：存解码后的物理参数）
            _spec = (r.get('params') or {}).get('spec')
            r['p'] = tf['decode'](loc.x).copy()
            r['params'] = md['unpack'](r['p'])
            if _spec:
                r['params']['spec'] = _spec
            r['zmodel'] = md['z'](w, r['p'])
            r['rmse'] = float(np.sqrt(np.mean(np.abs(r['zmodel']-z)**2)/np.mean(np.abs(z)**2)))
            n = 2*len(z); k = md['nparam']
            r['rss_w'] = 2.0*float(loc.cost)
            r['bic'] = float(n*np.log(max(r['rss_w']/n, 1e-30))+k*np.log(n))
            r['rwp'], r['rwp_w'], r['acf'] = _resid_quality(r['zmodel'], z)
            r['band'] = _band_resid(f, r['zmodel'], z)
            # 2026-12-12：诊断必须跟着新解重算。此前只重算 BIC/Rwp/band，
            # rel_se/max_corr/q_bound/arc_at_lo/ci95 还是旧解的——硬门（R 标准误
            # ±50%、CPE 贴界、弧贴界）等于拿旧标尺判新解，可能把更优解误杀、
            # 也可能放过一个其实已贴界的解。
            r.update(_diag_from_p(md, r['p'], w, z, lo, hi,
                                  float(loc.cost), n, k))
            r['rmse_w'] = float(np.sqrt(max(2.0*r['rss_w'], 0.0)/n))
            r['de_checked'] = True
            _o = r.get('opt') or {}
            _o['de_checked'] = True
            _o['de_nfev'] = int(getattr(de, 'nfev', 0))
            _o['nfev'] = int(_o.get('nfev', 0)) + int(getattr(de, 'nfev', 0)) \
                + int(getattr(loc, 'nfev', 0))
            r['opt'] = _o
        except Exception:
            continue


def fit_spectrum(f, zre, zim, models=None, n_starts=None, auto=True,
                 zim_sign=1, f_phase_deg=False, engine='ls', bayes=None,
                 allow_extrapolate=False, auto_L=True, custom=None, mask=None,
                 progress=None):
    """一条谱拟合。zim_sign=-1 表示原表虚部列是 −Z''（绘图量），需还原。

    engine='ls' → 本文件的加权最小二乘；'bayes' → bmdrt NUTS 后验（见下）。
    `custom`：自定义电路串。最小二乘走 MODELS['CUSTOM']（由调用方注册），
      贝叶斯走 `bm_top.fit_topo`（任意 spec），此时忽略 models。
    `mask`：坏点下标（导入序，0 基），这些点不进目标函数、不进 Rwp。
    auto_L=True：候选池是「无 L 的 V-K*」时，先用 bmdrt 的 detect_L 判感抗，
    命中才补 V-K*-L（见下方注释）。
    `progress(frac, model, k, kt)`：谱内进度回调。frac 是本条谱的完成比例
      （0–1），model/k/kt 是当前模型名与已跑/计划起点数。候选池会被 C4 剪枝
      和 BIC 前瞻动态缩短，所以 frac 的分母取「排好序的候选总数」；剪枝掉的
      候选不跑，frac 会跳一格，这是对的——它确实没花时间。
      贝叶斯/bmdrt 全自动档没有起点循环可挂，不转发（前端退回按时间兜底）。
    """
    if engine == 'bayes':
        return fit_spectrum_bayes(f, zre, zim, models=models,
                                  zim_sign=zim_sign, cfg=bayes or {},
                                  custom=custom, mask=mask)
    if engine == 'bmdrt_auto':
        return fit_spectrum_bmdrt_auto(f, zre, zim, models=models,
                                       zim_sign=zim_sign, cfg=bayes or {},
                                       mask=mask)
    z = np.asarray(zre, float) + 1j*np.asarray(zim, float)*zim_sign
    f, z = _apply_mask(f, z, mask)
    o = np.argsort(f); f, z = f[o], z[o]
    w = 2*np.pi*f
    # 默认 = bmdrt 同款 K 扫描（V 族：K=1..4 ZARC ± W）；旧模板走 V:legacy
    base = expand_models(models or ['V'])
    # --- 自动 L（对齐 bmdrt 的 detect_L）------------------------------------
    # 没有 L 时，含感抗尾的谱（电池/大电流）会被 Rs 硬吃高频点：实测 2EMC1-1
    # 止步 Rwp 20.6%，同池加上 V-K1-L 后降到 4.6%。但全池常备 L 会让每条谱
    # 固定慢一倍，所以只在 detect_L 命中时补——判据是 bm_real 的那两条
    # （高频 3 点 Im Z>0 过半；或 Lin-KK 自由拟合的 L_fit 在 f_max 处 ωL≥2% |Z|）。
    # 只补「无扩散档」的 -L（V-K*-ZARC-L），不补 -W-L：串联 L 已够吃掉高频，
    # 再叠扩散对 BIC 无益，且候选数从 4 涨到 8。
    auto_L_hit = False
    if auto_L and base and all(m in VK_NO_L for m in base):
        auto_L_hit = _detect_L(f, z)
        if auto_L_hit:
            extra = [m + '-L' for m in base
                     if not MODELS.get(m, {}).get('diffusion')
                     and (m + '-L') in MODELS]
            base = list(dict.fromkeys(base + extra))
    fb = _fallback_for(base)
    # bmdrt 口径：候选池全是 V-K* 时回退用 K 最小的那个（V-K1-ZARC），
    # 不再硬指向旧 M3_arc_W
    if fb == FALLBACK and all(m.startswith('V-K') for m in base):
        fb = min(base, key=lambda m: (_k_of(m) or 99, len(m)))
    models = list(dict.fromkeys(base + [fb]))
    style = ('classic' if all(m in V_LEGACY for m in base) and base
             and not any(m.startswith('V-K') for m in base) else 'bmdrt')
    # 按 (扩散档, K) 升序跑：同一扩散档的 K 递增链可以 warm start——
    # 用上一个 K 的解分裂出起点，K≥2 的收敛次数明显下降。
    def _order(m):
        # V-K*-RC（理想 RC 弧）排在同 K 的 ZARC 之后：它只有 3–5 个参数、却在
        # 结构不匹配的谱上永远收敛不到最优（early-stop 不触发，12 个起点各跑到
        # max_nfev），2026-12-12 实测 case27 单谱 5.1 s → 19.6 s，两条 RC 各占 7 s；
        # 而且它们跑在最前面会把 warm start 的最优解带偏，连带 ZARC 也要多迭代。
        return (1 if str(m).endswith('-RC') else 0,
                0 if _k_of(m) is not None else 1,
                str(MODELS.get(m, {}).get('diffusion')),
                _k_of(m) or 0, m)
    seq = sorted(models, key=_order)
    # 起点 seed 必须只由模型本身决定：VX 池里 V 模型的排序位置会被 X 插队改变，
    # 若继续用循环下标当 seed，同一 V 模型在 V-only / VX 里会跑出不同结果，
    # 看起来像「X 注册导致 V 回归」。V 模型按 V-only 的顺序重编号，保持与
    # 历史结果逐位一致；其余模型（X/NA/P）仍用当前池内位置，避免改动旧路径。
    _vseq = sorted([m for m in seq if m in VK_SCAN], key=_order)
    _seed_of = {m: 100 + i for i, m in enumerate(_vseq)}
    _nseq = max(len(seq), 1)       # 谱内进度的分母（候选总数，剪枝前）
    _nskip = 0                     # 已被剪枝跳过、不会真跑的候选数
    fits = {}
    warm = {}                      # diff 档 → (model, p)，供下一 K 分裂
    # C4 剪枝：同一扩散档内 K 递增，参数的相关系数只会更高。某个 K 的
    # max_corr 已达「完全共线」阈值时，更大的 K 不可能回到可辨识区，
    # 直接跳过——省掉最贵的那几个 K4（14 参数）。
    # 阈值取 PRUNE_CORR=0.995：实测各电位 K=2/3 的 max_corr 一旦破 0.995，
    # 同档更大的 K 必然 ≥0.999（1.0V 0.9959→0.99995、1.1V 0.99996→0.99995、
    # 1.2V 0.99991→0.99991）。注意这里和硬门的 0.99 不是同一个数：剪枝是
    # 「连跑都不必跑」，硬门是「跑了也不采纳」，前者更保守。
    skip_after = {}                # diff 档 → (触发 K, max_corr, 触发模型名)
    prune_notes = []

    def _prune_group(_m):
        """X 的剪枝键 = (X, topology, diffusion)，其余模型沿用旧的全局口径。"""
        _md = MODELS.get(_m) or {}
        if _md.get('family') == 'X':
            return ('X', str(_md.get('topology')), str(_md.get('diffusion')))
        return None

    x_pool = any(_prune_group(_m) is not None for _m in seq)
    skip_after_x = {}              # X 分组 → (触发 K, max_corr, 触发模型名)
    skip_k_after_x = {}            # X 分组 → 该组要跳过的最大 K
    look_note_x = {}               # X 分组 → 对应的前瞻说明
    # DRT 引导：峰表算一次，所有 V-K* 模型共用（面板同款 Gaussian-RBF DRT）
    peaks = None
    if any(m.startswith('V-K') for m in seq):
        peaks = _drt_peaks(f, z)
    # DRT 成功时省掉一部分随机起点——好初值在手，盲目撒点收益很低。
    # 实测 1 个 DRT 起点即可达盲扫最优，这里留 4–8 个兜底。
    ns_use = n_starts if n_starts not in (0, '') else None   # 0/'' 统一按"自动"
    if ns_use is None and peaks:
        ns_use = 'drt'
    # BIC 前瞻剪枝：见 _lookahead_stop 注释。当一个 K 档的变体全部跑完时判一次，
    # 结论存 skip_k_after —— 该值以上的 K 档不再拟合（仍写进 fits，标 skipped）。
    skip_k_after = None
    look_note = ''
    n_pts = 2*len(f)                 # BIC 的 n（实部、虚部各 len(f) 个残差）
    _k_left = {}                     # K 档 → 还没跑的变体数（非 X，旧口径）
    _k_left_x = {}                   # (X 分组, K) → 还没跑的变体数
    for _m in seq:
        _k = _k_of(_m)
        if _k is None:
            continue
        _g = _prune_group(_m)
        if _g is not None:
            _lk = (_g, _k)
            _k_left_x[_lk] = _k_left_x.get(_lk, 0) + 1
        else:
            _k_left[_k] = _k_left.get(_k, 0) + 1
    for i, m in enumerate(seq):
        p0x = []
        md = MODELS.get(m, {})
        key = str(md.get('diffusion'))
        kk = _k_of(m) or 0
        _grp = _prune_group(m)
        _pkey = _grp if _grp is not None else key
        _lk = (_grp, kk) if _grp is not None else kk
        _tag = (f'{_grp[1]}·{key}' if _grp is not None
                else (key if key != 'None' else '无扩散'))
        # --- BIC 前瞻拦截：更高 K 已判「数学上追不上」（见 _lookahead_stop） ---
        _skip_k = (skip_k_after_x.get(_grp) if _grp is not None
                   else skip_k_after)
        if _skip_k is not None and kk > _skip_k:
            fits[m] = dict(model=m, params={}, p=None, rmse=np.inf, bic=np.inf,
                           zmodel=None, rwp=np.inf, rwp_w=np.inf, acf=np.nan,
                           frac_best=1.0, max_corr=np.nan, q_bound=False,
                           rs_at_lo=False, skipped=True,
                           skip_reason=('BIC 前瞻剪枝：%s，K%d 不再拟合'
                                        % (look_note_x.get(_grp, look_note)
                                           if _grp is not None else look_note,
                                           kk)))
            prune_notes.append(f'K{kk}（{_tag}·前瞻）')
            _nskip += 1
            continue
        # --- C4 剪枝拦截：本档更大的 K 已判不可辨识 ---
        _sa = skip_after_x if _grp is not None else skip_after
        if kk >= 2 and _pkey in _sa:
            tK, tcorr, tsrc = _sa[_pkey]
            fits[m] = dict(model=m, params={}, p=None, rmse=np.inf, bic=np.inf,
                           zmodel=None, rwp=np.inf, rwp_w=np.inf, acf=np.nan,
                           frac_best=1.0, max_corr=np.nan, q_bound=False,
                           rs_at_lo=False, skipped=True,
                           skip_reason=('C4 剪枝：%s 的 max_corr=%.4f≥%.3f 已共线，'
                                        'K%d 不再单独拟合' % (tsrc, tcorr,
                                                             PRUNE_CORR, kk)))
            prune_notes.append(f'K{kk}（{_tag}）')
            _nskip += 1
            continue
        if peaks:
            dp = _drt_p0(m, f, z, peaks)
            if dp is not None:
                p0x.append(dp)
        if _pkey in warm:
            src, psrc = warm[_pkey]
            sp = _warm_split(src, m, psrc)
            if sp is not None:
                p0x.append(sp)
                p0x.append(sp * np.exp(0.25))          # 轻微扰动版
        nsi = ns_use
        if nsi == 'drt':
            # 「DRT 好初值在手，盲目撒点收益低」这条只对拿到 DRT 起点的候选成立。
            # n/a 与 P 族拿不到（_drt_p0 的三元组校验会拒掉），不能跟着打折——
            # 否则它们既没初值又少起点，实测直接落到坏局部极小。
            nsi = (int(max(4, _auto_starts(md.get('nparam', 6)) - 4))
                   if p0x else _auto_starts(md.get('nparam', 6)))
        # 子进度：把「第 i 个候选 × 起点比例」折算成谱内 0–1 比例。
        # 用默认参数把 i/_m 绑住，避免闭包在循环里被后续迭代改写；_nskip 故意
        # 不绑——它要在运行时读最新值：剪枝越多，真正要跑的候选越少，分母跟着
        # 缩小，进度才不会跑完 3 个候选就停在 30% 然后一步跳到 100%。
        # 上限压到 0.95，给 decide / 协方差 / DE 复核留出尾巴。
        _cb = None
        if progress is not None:
            def _cb(k, kt, _i=i, _m=m):
                try:
                    left = max(_nseq - _nskip, 1)
                    frac = ((_i - _nskip) + (k/kt if kt else 0.0))/left
                    progress(min(max(frac, 0.0), 0.95), _m, k, kt)
                except Exception:
                    pass
        try:
            fits[m] = fit_one(w, z, m, n_starts=nsi,
                              seed=_seed_of.get(m, 100+i),
                              p0_extra=p0x, progress=_cb)
            if m == 'CUSTOM' and custom:
                # 自定义电路串必须随结果落盘：circuit_draw 靠 params['spec']
                # 走通用画法；没有它 CUSTOM 会被当成「1 个弧 + W」硬画，
                # 并联支路里的 R+CPE/W 整个画错。
                fits[m]['params']['spec'] = str(custom).strip()
            if fits[m].get('p') is not None:
                warm[_pkey] = (m, fits[m]['p'])
                # 本档 K 已完全共线 → 更大的 K 直接剪掉（见 skip_after 注释）
                mc = fits[m].get('max_corr', np.nan)
                _sa2 = skip_after_x if _grp is not None else skip_after
                if (kk >= 2 and _pkey not in _sa2
                        and np.isfinite(mc) and mc >= PRUNE_CORR):
                    _sa2[_pkey] = (kk, float(mc), m)
        except Exception as e:
            fits[m] = dict(model=m, params={}, p=None, rmse=np.inf, bic=np.inf,
                           zmodel=None, rwp=np.inf, rwp_w=np.inf, acf=np.nan,
                           frac_best=0.0, max_corr=np.nan, q_bound=False,
                           error=f'{type(e).__name__}: {str(e)[:80]}')
        # --- BIC 前瞻：本档最后一个变体跑完时判一次 ---
        # X 按 (topology, diffusion, K) 分组判，不能用别的拓扑或 V 的 K 档
        # 来决定 X 某档要不要剪；非 X 保留原来的全局口径，避免 V 回归。
        if kk:
            if _grp is not None:
                _k_left_x[_lk] = _k_left_x.get(_lk, 1) - 1
                if _k_left_x[_lk] <= 0 and _grp not in skip_k_after_x:
                    _sub = {mm: ff for mm, ff in fits.items()
                            if _prune_group(mm) == _grp}
                    _sk, _nt = _lookahead_stop(_sub, n_pts, peaks)
                    if _sk is not None:
                        skip_k_after_x[_grp] = _sk
                        look_note_x[_grp] = _nt
            else:
                _k_left[kk] = _k_left.get(kk, 1) - 1
                if _k_left[kk] <= 0 and skip_k_after is None:
                    _sk, _nt = _lookahead_stop(fits, n_pts, peaks)
                    if _sk is not None:
                        skip_k_after = _sk
                        look_note = _nt
    for r in fits.values():
        zm = r.get('zmodel')
        if zm is not None:
            r['rwp'], r['rwp_w'], r['acf'] = _resid_quality(zm, z)
            r['band'] = _band_resid(f, zm, z)
    # 2026-12-11：争议谱 DE 复核（见 _de_check_top 注释）。只在 BIC top2
    # 打平时触发，替换后重算 BIC/Rwp/band，并记录 de_checked 标记。
    try:
        _de_check_top(f, fits, w, z)
        # 复核可能改了 top 候选，重跑一次 rwp/band（_de_check_top 内已重算
        # 被替换项，这里兜底所有未触发 DE 的候选）
        for r in fits.values():
            zm = r.get('zmodel')
            if zm is not None and not r.get('de_checked'):
                r['rwp'], r['rwp_w'], r['acf'] = _resid_quality(zm, z)
                r['band'] = _band_resid(f, zm, z)
    except Exception:
        pass
    f_peak = float(f[np.argmax(-z.imag)])
    dec = decide(fits, z, f_peak=f_peak, fallback=fb, f=f,
                 allow_extrapolate=allow_extrapolate,
                 style=style) if auto else dict(
        chosen=models[0], reason='用户指定', winner=models[0], dbic=np.nan,
        keep=[models[0]], ranking=[], style=style)
    chosen = dec['chosen']
    if any(r.get('de_checked') for r in fits.values()):
        dec['de_checked'] = True
        if dec.get('reason'):
            dec['reason'] += '；争议谱已做 DE 全局复核'
    if auto_L_hit:
        dec['auto_L'] = True
        if dec.get('reason'):
            dec['reason'] += '；detect_L 判含感抗，候选已补 V-K*-L'
    if prune_notes and dec.get('reason'):
        # 让结果表的 reason 列能看出「哪些 K 是被剪掉的」而不是「没跑」
        dec['reason'] += '；C4 剪枝跳过 ' + '、'.join(prune_notes)
        # 扩散顶替弧的告警（2026-12-09，probe_usurp.py 证实）：
        # 真值 K3、τ 间距 0.7–1.0 dec 时，K2 的参数相关会触发 C4 剪枝，
        # 更高 K 的「无扩散」档没机会参赛，K2+W 常以 BIC 最优胜出——
        # 此时 W 顶替了被剪掉的第三个弧，不是真扩散。只告警不改判型。
        _ch_k = _k_of(dec.get('chosen') or '')
        _ch_d = MODELS.get(dec.get('chosen'), {}).get('diffusion')
        if _ch_k and _ch_d and any(f'K{_ch_k+1}' in s for s in prune_notes):
            dec['reason'] += ('；注意：采纳的是 K%d+扩散而 K%d 被剪枝，'
                              '扩散可能顶替一个未被拟合的弧（参数不可信）'
                              % (_ch_k, _ch_k + 1))
    if look_note and dec.get('reason'):
        # 前瞻剪枝的口径单独说一句：它是「按 BIC 打平线算出来的」，不是经验阈值
        dec['reason'] += '；' + look_note
    # P2：把判决结果回填到每个候选的权威元数据；下游只读 result_meta。
    for _nm, _r in fits.items():
        if isinstance(_r.get('result_meta'), dict):
            _r['result_meta']['decision'] = dict(
                chosen=dec.get('chosen'), winner=dec.get('winner'),
                adopt=bool(dec.get('adopt')),
                keep=_nm in set(dec.get('keep') or []),
                gates=(dec.get('gates') or {}).get(_nm))
    _chosen_md = MODELS.get(chosen) or {}
    # ns_use 可能是 'drt' 哨兵（自动起点 + DRT 好初值时按候选解析起点数），
    # 不是整数；不能原样塞进 fitting_config.n_starts（int('drt') 会炸）。
    # 真实起点数记在各候选 result_meta.fitting_config.n_starts，这里记 0。
    _top_ns = int(ns_use) if isinstance(ns_use, (int, float)) else 0
    top_meta = _result_meta(str(chosen or ''), _chosen_md,
                            n_starts=_top_ns, decision=dec)
    # 顶层 convergence 继承 chosen 候选的 convergence：顶层与候选级必须
    # 一致，下游（导出/面板）读顶层元数据时不再另算收敛状态。
    _ch_fit = fits.get(chosen) or {}
    _ch_meta = _ch_fit.get('result_meta') or {}
    top_meta['convergence'] = _ch_meta.get('convergence')
    # 收尾报 1.0：最后一条谱跑完时前端拿到的 sub 是 1，紧接着 done 自增、
    # sub 归零，总进度 (done+sub)/total 才不会往回跳一格。
    if progress is not None:
        try:
            progress(1.0, '', 0, 0)
        except Exception:
            pass
    return dict(f=f, z=z, fits=fits, dec=dec, chosen=chosen,
                result_meta=top_meta,
                Rs_hf=float(np.median(z.real[-3:])),
                Rpol=float(z.real[0]-np.median(z.real[-3:])),
                f_peak=float(f[np.argmax(-z.imag)]))


# ---------------------------------------------------------------------------
# 贝叶斯引擎：直接调用 bmdrt 的 NUTS（只读，不修改 bm_*.py）
#   n/a 族 → bm_top.fit_adr / fit_top；V 族 → bm_core.fit（K 分量 voigt）
# 后验曲线按样本逐条算 Z 再取中位，不用“中位参数拼一条曲线”。
# ---------------------------------------------------------------------------
def _ensure_bmd_root():
    """贝叶斯路径要只读调用 bmdrt 的 bm_top/bm_core（不改任何 bm_*.py）。"""
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)


# ---------------------------------------------------------------------------
# 扩散命名：面板与 bmdrt 内核**同名不同物**，必须显式翻译
#   面板（impedance.py / Bisquert 口径）：
#       W  = 半无限      Z = A_W (jω)^(-1/2)
#       Ws = 有限长透射  Z = R_W tanh(√(jωτ_D))/√(jωτ_D)
#       Wo = 有限长阻挡  Z = R_W coth(√(jωτ_D))/√(jωτ_D)
#   bmdrt（bm_core.make_model / bm_top）：
#       "Winf"   = 半无限（调 bm_diff.j_z_winf）——旧名 "Ws"，2026-12 起统一，
#                  与 impedance.py / bm_topo 的 Ws（透射）不再撞名
#       "Wo"     = 有限长阻挡（j_z_wopen）
#       "Wshort" = 有限长透射（j_z_wshort）
# 所以面板 W → bmdrt Winf、面板 Ws → bmdrt Wshort、面板 Wo → bmdrt Wo。
# 早先面板把 'Ws' 原样传给 bm_core，物理上是半无限、名字按透射讲，是错的。
# ---------------------------------------------------------------------------
_DIFF_TO_BMD = {None: None, 'W': 'Winf', 'Ws': 'Wshort', 'Wo': 'Wo'}
_DIFF_FROM_BMD = {None: None, 'Winf': 'W', 'Ws': 'W', 'Wshort': 'Ws', 'Wo': 'Wo'}
# 注：_DIFF_FROM_BMD 里 'Ws'→'W' 是给**旧持久化数据**用的——2026-12 之前
# 快照 params.diffusion_bmd 存的是内核旧名 "Ws"（半无限）；新数据一律写 "Winf"。


def _to_bmd_diff(d):
    """面板扩散名 → bmdrt 内核名（未知值原样传，让内核自己报错）。"""
    d = d or None
    return _DIFF_TO_BMD.get(d, d)


def _from_bmd_diff(d):
    """bmdrt 内核名 → 面板扩散名。"""
    return _DIFF_FROM_BMD.get(d or None, d)


def _detect_L(f, z):
    """要不要串联 L：只读调用 bmdrt 的 bm_real.detect_L（KK 的 L_fit + 高频
    Im Z>0 两条判据）。任何异常都按 False——没有 L 只是拟合略差，不能因判据
    崩掉整条谱。LS 路径与贝叶斯路径共用这一个入口。"""
    _ensure_bmd_root()
    try:
        import bm_real
        return bool(bm_real.detect_L(f, z))
    except Exception:
        return False


def _resolve_include_L(f, z, cfg):
    """include_L='auto' 时调用 bmdrt 的 bm_real.detect_L 自动判 L。"""
    v = cfg.get('include_L', 'auto')
    if v in ('auto', '', None):
        return _detect_L(f, z), 'detect_L'
    return bool(v), 'manual'


def _rmse(zpost, z):
    return float(np.sqrt(np.mean(np.abs(zpost-z)**2)/np.mean(np.abs(z)**2)))


def _median_z(zs):
    """后验曲线逐点中位：实部、虚部分别取中位。

    不能直接对复数数组做 np.median —— NumPy 对复数按字典序（先实部后虚部）
    排序，中位样本会随频率频繁跳变，画出来就是锯齿/台阶，且与采样预算无关。
    """
    zs = np.asarray(zs)
    return np.median(zs.real, axis=0) + 1j * np.median(zs.imag, axis=0)


def _dense_freq(f, per_interval=8):
    """绘图用密频率网格：每两个实测频点间再插 per_interval 个等比点。

    只用于把后验中位曲线画顺；拟合、RMSE/Rwp/ACF、K 门禁仍用原始 f。
    """
    f = np.asarray(f, float)
    if f.size < 2:
        return f.copy()
    chunks = [np.geomspace(f[i], f[i+1], per_interval + 1)[:-1]
              for i in range(f.size - 1)]
    return np.concatenate(chunks + [f[-1:]])


def _parse_ks(raw):
    """K 选择器：单值 / 列表 / "1,2,3" / 'auto'（扫 1,2,3）。"""
    if not isinstance(raw, (list, tuple, set, np.ndarray)):
        txt = str(raw).strip().lower()
        if txt in ('auto', 'all', '*'):
            return [1, 2, 3]
    if isinstance(raw, (list, tuple, set, np.ndarray)):
        vals = list(raw)
    else:
        txt = str(raw)
        vals = txt.split(',') if ',' in txt else [txt]
    ks = []
    for v in vals:
        try:
            k = int(v)
        except (TypeError, ValueError):
            continue
        k = max(1, min(4, k))
        if k not in ks:
            ks.append(k)
    return sorted(ks) or [1]


def _bayes_sample_keys(s, keys):
    params = {}
    for k in keys:
        arr = np.asarray(s[k])
        if arr.ndim == 1 and len(arr):
            params[k] = float(np.median(arr))
    return params


_DIFF_LABEL = {None: '无', 'W': 'W 半无限', 'Ws': 'Ws 透射', 'Wo': 'Wo 阻挡'}


def _diff_label(d):
    """面板口径的扩散名。

    必须把内核名一起认掉：`_bayes_na` 的逐档循环传下来的是面板名
    （None/'W'/'Ws'/'Wo'），但 `_bayes_na_one` 的失败信息、以及
    `bm_top`/`bm_core` 抛出的异常文本里出现的是**内核名**
    （None/'Winf'/'Wshort'/'Wo'）。以前只认面板名，`_DIFF_LABEL.get('Winf')`
    落到默认分支，于是 reason 里冒出「Winf: ValueError: ...」——用户按面板
    的「W 半无限 / Ws 透射 / Wo 阻挡」根本对不上号。两套名字都映射到同一个
    中文标签，异常原文本仍原样保留在冒号后面，不丢信息。
    """
    if d is None or str(d).strip() == '':
        return _DIFF_LABEL[None]
    k = str(d).strip()
    # 注意 'Ws' 和 'Wshort' 是两个不同口径下的**同一个模型**（tanh 透射）：
    # 面板叫 Ws、bm_top/bm_core 叫 Wshort，两者都要映到「Ws 透射」。
    # 'Winf' 才是半无限（面板 'W'）。这里不能写成 {'Ws':'W'} 那种简写，
    # 否则面板选 Ws 会被显示成 W 半无限——正好把两个模型对调。
    alias = {'Winf': 'W', 'Wshort': 'Ws', 'Ws': 'Ws', 'Wo': 'Wo'}.get(k, k)
    return _DIFF_LABEL.get(alias, k)


def _diff_candidates(raw):
    """面板扩散下拉值 → (要逐档跑的扩散列表, 档位模式)。

    面板默认值就是 'auto'，而 bmdrt 内核只认 ['Wo','Winf','Wshort'] 或 None：
    'auto' 若原样透传，内核直接 ValueError，三个 n/a 模型会一起失败。
    自动档口径与 V 族一致——只比 无 vs W(半无限)，Ws(透射) 必须显式选；
    'auto_wo' 额外把 Wo 拉进来一起按 RMSE 比。
    """
    txt = str(raw if raw is not None else '').strip().lower()
    if txt in ('auto', 'auto_ws', 'none/ws'):
        return [None, 'W'], 'auto'
    if txt in ('auto_wo', 'auto-all', 'autoall', 'auto_all'):
        return [None, 'W', 'Wo'], 'auto_wo'
    return [raw or None], 'fixed'


def _bayes_na(f, z, model, cfg, f_plot=None):
    """n/a 族（T15/T16/T17）NUTS 后验；扩散为自动档时逐档跑、按 RMSE 取本模型最优。

    逐档取优而不是把每个扩散档都摆成独立候选行：n/a 族的模型名是固定拓扑名
    （T15/T16/T17），挂 _W/_Wo 后缀会和结果表的模型识别、以及 T18 的提示文案
    打架；候选行的做法留给 V 族（名字本来就是 BAYES_V_K1_W 这种拼出来的）。
    代价是被淘汰档的 RMSE 只能写进 params.diffusion_scan 备查。
    """
    diffs, dmode = _diff_candidates(cfg.get('diffusion'))
    if len(diffs) == 1:
        return _bayes_na_one(f, z, model, cfg, f_plot=f_plot,
                             diff_panel=diffs[0], diff_mode=dmode)
    cands, errs = [], []
    for d in diffs:
        try:
            cands.append(_bayes_na_one(f, z, model, cfg, f_plot=f_plot,
                                       diff_panel=d, diff_mode=dmode))
        except Exception as e:
            errs.append(f'{_diff_label(d)}: {type(e).__name__}: {str(e)[:60]}')
    if not cands:
        raise RuntimeError('扩散各档全部失败：' + ' | '.join(errs))
    best = min(cands, key=lambda r: r['rmse'])
    best['params']['diffusion_scan'] = '; '.join(
        f"{_diff_label(c['params'].get('diffusion'))} RMSE={c['rmse']:.4f}"
        for c in cands)
    if errs:
        best['params']['diffusion_scan'] += '；失败：' + ' | '.join(errs)
    return best


def _bayes_na_one(f, z, model, cfg, f_plot=None, diff_panel=None,
                  diff_mode='fixed'):
    _ensure_bmd_root()
    import bm_top
    diffusion = _to_bmd_diff(diff_panel)               # 面板名 → 内核名
    include_L, l_source = _resolve_include_L(f, z, cfg)
    kw = dict(n_warmup=int(cfg.get('n_warmup', 100)),
              n_samples=int(cfg.get('n_samples', 160)),
              num_chains=max(1, int(cfg.get('num_chains', 2))),
              seed=int(cfg.get('seed', 0)), progress=False,
              diffusion=diffusion, include_L=include_L,
              sigma=('modulus' if str(cfg.get('sigma', 'free')).lower()
                     == 'modulus' else None))

    if model == 'T15_bmdrt_adr':
        keys = bm_top.adr_sampled_keys(diffusion, include_L)
        res = bm_top.fit_adr(f, z, **kw)
        kind = 'adr'
    elif model in ('T16_bmdrt_nested2', 'T17_bmdrt_nested1'):
        branch, layers = 'parallel', (2 if model.endswith('2') else 1)
        keys = bm_top.sampled_keys(branch, layers, diffusion, include_L)
        res = bm_top.fit_top(f, z, branch=branch, layers=layers, **kw)
        kind = 'nested'
    else:
        raise ValueError('bmdrt NUTS 只支持 T15/T16/T17；T18 三层请用最小二乘')

    s = res['s']
    n = len(np.asarray(s[keys[0]]))
    idx = np.linspace(0, n-1, min(n, 400)).astype(int)
    f_plot = _dense_freq(f) if f_plot is None else f_plot

    def _curves(ff):
        out = []
        for i in idx:
            p = {k: float(np.asarray(s[k])[i]) for k in keys}
            if kind == 'adr':
                out.append(bm_top.z_adr(ff, p, diffusion=diffusion,
                                        include_L=include_L))
            else:
                out.append(bm_top.z_nested(ff, p, branch=branch, layers=layers,
                                           diffusion=diffusion, include_L=include_L))
        return _median_z(out)

    zpost = _curves(f)
    zpost_plot = _curves(f_plot)
    params = _bayes_sample_keys(s, keys)
    params['include_L'] = include_L
    params['include_L_source'] = l_source
    params['diffusion'] = diff_panel
    params['diffusion_bmd'] = diffusion
    params['diffusion_mode'] = diff_mode
    params['sigma_mode'] = ('modulus' if str(cfg.get('sigma', 'free')).lower()
                            == 'modulus' else 'free')
    if kind == 'adr':
        params['G'] = 1.0/params['Rct'] + 1.0/params['R_ad']
        params['L_ad'] = params['R_ad']*params['tau_ad']
    # T03：内核原生采样诊断透传（此前只留 elpd，rhat/ESS/发散次数在引擎层
    # 就被丢掉，界面/快照/导出全链路看不到，诊断缺失被当成诊断通过）。
    # ELPD 与 V 族同口径写进 params（排序/表/导出都读 params['elpd']），
    # 同时保留顶层 elpd 键：LOO 不可用时两个位置一律 None，不编造 nan 冒充真值。
    _elpd = res.get('elpd')
    _elpd = None if _elpd is None else float(_elpd)
    _se = res.get('elpd_se')
    params['elpd'] = _elpd
    params['elpd_se'] = None if _se is None else float(_se)
    _pk = res.get('pareto_k')
    params['pareto_k_bad'] = (None if _pk is None
                              else float(np.mean(np.asarray(_pk) > 0.7)))
    _notes = [str(x) for x in (res.get('notes') or [])]
    if _elpd is None:
        _notes.append('ELPD 未算出（LOO 不可用），候选比较按 RMSE')
    # ELPD 两个位置都要给：顶层 `elpd` 是历史契约（老调用方按 r['elpd'] 取，
    # 给了 None 后必须继续存在，否则 KeyError）；params['elpd'] 是新口径。
    diag = dict(rhat_max=res.get('rhat_max'), ess_min=res.get('ess_min'),
                divergences=res.get('divergences'), elpd=_elpd,
                bayes_notes=_notes[:6])
    return dict(model=model, params=params, p=None, rmse=_rmse(zpost, z),
                bic=None, zmodel=zpost, zmodel_plot=zpost_plot, **diag)


def _nutz_diag(s_ch, mc):
    """T03：从链级样本算 R̂/ESS/发散次数（与 bm_top 内核同口径：
    numpyro.diagnostics.summary(group_by_chain=True)）。算不出返回 None，
    不阻断拟合。"""
    try:
        from numpyro.diagnostics import summary
        st = summary(s_ch, prob=0.9, group_by_chain=True)
        rhat = [float(np.nanmax(np.asarray(v["r_hat"]))) for v in st.values()]
        ess = [float(np.nanmin(np.asarray(v["n_eff"]))) for v in st.values()]
        div = None
        try:
            d = mc.get_extra_fields().get("diverging")
            div = int(np.sum(d)) if d is not None else None
        except Exception:
            pass
        return dict(rhat_max=(max(rhat) if rhat else None),
                    ess_min=(min(ess) if ess else None),
                    divergences=div)
    except Exception:
        return {}


def _bayes_voigt(f, z, cfg, f_plot=None):
    _ensure_bmd_root()
    import bm_core
    K = _parse_ks(cfg.get('K', 1))[0]
    diff_panel = cfg.get('diffusion') or None
    # 自动档由 _bayes_fit 展开成 [None, 'W', ('Wo')] 后逐个调用本函数；万一别处
    # 直接把 'auto' 塞进来，退到「无」而不是让内核抛 ValueError。
    if str(diff_panel).strip().lower().startswith('auto'):
        diff_panel = None
    diffusion = _to_bmd_diff(diff_panel)               # 面板名 → 内核名
    include_L, l_source = _resolve_include_L(f, z, cfg)
    # 噪声口径：'modulus' = 采相对噪声 k、σ_i=k·|Z_i|（与 LS 目标同构）；
    # 其它值沿用 bm_core 默认的自由 s_re/s_im。口径必须随结果落盘。
    sig_mode = ('modulus' if str(cfg.get('sigma', 'free')).lower() == 'modulus'
                else 'free')
    s, mc = bm_core.fit(f, z, K=K, include_L=include_L, diffusion=diffusion,
                        sigma=('modulus' if sig_mode == 'modulus' else None),
                        n_warmup=int(cfg.get('n_warmup', 100)),
                        n_samples=int(cfg.get('n_samples', 160)),
                        num_chains=max(1, int(cfg.get('num_chains', 2))),
                        seed=int(cfg.get('seed', 0)), progress=False,
                        extra_fields=("diverging",))
    # ---- 逐点对数似然 → PSIS-LOO（ELPD）----
    # 面板结果表 / 候选排名里的 ELPD 来自 `params['elpd']`；V 族此前根本不
    # 算这一项，于是贝叶斯行恒为「—」，而用户看到的是"拟合成功但没 ELPD"。
    # 口径与 bm_top._loglik_generic 一致：同一频率的 (Re, Im) 联合成一个观测。
    # LOO 失败只降级为 None（不编数、不中断），原因写进 notes 供排查。
    _elpd = _elpd_se = _pk_bad = None
    _loo_note = ''
    try:
        import bm_real as _BR
        # loglik_matrix 要的是扁平样本 dict（与 s 同构），不是链轴版本；
        # σ 在 V 族是自由采样参数，样本里有 s_re/s_im，无需显式传。
        _ll = _BR.loglik_matrix(s, f, z, include_L)
        _, _elpd, _elpd_se, _pk_bad, _, _ = _BR.loo_pointwise(_ll)
    except Exception as _e:                       # noqa: BLE001
        _loo_note = f'LOO 不可用：{type(_e).__name__}: {_e}'
    # T03：Voigt 链此前完全没算诊断，这里按内核同口径补算。
    try:
        _sc = {k: np.asarray(v)
               for k, v in mc.get_samples(group_by_chain=True).items()}
        _dg = _nutz_diag(_sc, mc)
    except Exception:
        _dg = {}
    n = len(s['pi'])
    idx = np.linspace(0, n-1, min(n, 400)).astype(int)
    f_plot = _dense_freq(f) if f_plot is None else f_plot

    def _curves(ff):
        zz = np.array([bm_core.model_z(ff, bm_core.sample_params(s, int(i), include_L),
                                       include_L=include_L) for i in idx])
        return _median_z(zz)

    zpost = _curves(f)
    zpost_plot = _curves(f_plot)
    params = {'K': K, 'diffusion': str(diff_panel),
              'diffusion_bmd': str(diffusion),
              'include_L': include_L, 'include_L_source': l_source,
              'sigma_mode': sig_mode}
    for k, v in s.items():
        arr = np.asarray(v)
        if arr.ndim == 1 and len(arr) == n and arr.dtype.kind in 'fiu':
            params[k] = float(np.median(arr))
    # ---- 面板口径的逐弧参数（R_i‖CPE_i）----
    # bm_core 的 V 族参数化是 (R_inf, W, π_i, τ_i, φ_i, ζ_i)：单个 W 乘权重
    # π_i 才是第 i 个弧的电阻，CPE 指数是 φ_i·ζ_i、幅值 Q_i=τ_i^n/R_i。
    # 图上的电路数值行、CSV 参数表都按 Rs/R1/Q1/n1 这套名字取值，不换算
    # 就只有 R_inf/W 这类名字，元件数值整行为空（实测过的现象）。
    # 逐样本换算再取中位，别把「中位数的乘积」当「乘积的中位数」。
    try:
        _pi = np.asarray(s['pi'], float)
        _tau = np.asarray(s['tau'], float)
        _phi = np.asarray(s['phi'], float)
        _zeta = np.asarray(s['zeta'], float)
        _w = np.asarray(s['W'], float).reshape(-1, 1) * _pi     # (n, K) 弧电阻
        _nn = _phi * _zeta                                     # (n, K) 等效 n
        _qq = (np.clip(_tau, 1e-300, None) ** _nn
               / np.clip(_w, 1e-300, None))                     # (n, K) 等效 Q
        for i in range(_w.shape[1]):
            params[f'R{i+1}'] = float(np.median(_w[:, i]))
            params[f'n{i+1}'] = float(np.median(_nn[:, i]))
            params[f'Q{i+1}'] = float(np.median(_qq[:, i]))
        if 'R_inf' in s:
            params['Rs'] = float(np.median(np.asarray(s['R_inf'], float)))
    except Exception:
        pass
    params['elpd'] = None if _elpd is None else float(_elpd)
    params['elpd_se'] = None if _elpd_se is None else float(_elpd_se)
    params['pareto_k_bad'] = _pk_bad
    if _loo_note:
        _dg = dict(_dg or {})
        _dg['bayes_notes'] = list(_dg.get('bayes_notes') or []) + [_loo_note]
    return dict(model=f'BAYES_V_K{K}', params=params, p=None,
                rmse=_rmse(zpost, z), bic=None, zmodel=zpost,
                zmodel_plot=zpost_plot, **_dg)


def _bayes_topo(f, z, spec, cfg, f_plot=None):
    """自定义电路（任意 spec）的 NUTS 后验。

    与 `_bayes_na` 同构返回，只是正演来自 `bm_topo` 的拓扑编译器，参数名就是
    spec 里的 R1/Qw1/nw1…；先验由 `bm_top.topo_prior_table` 按角色给。
    """
    _ensure_bmd_root()
    import bm_top
    m = bm_top.TOPO.compile_spec(spec)
    # 噪声模型：'free'=采样全局 s_re/s_im（默认）；'modulus'=逐点 |Z| 加权
    # （σ_i = k·|Z_i|，只采一个相对噪声 k，与最小二乘的目标同构）。
    sig = 'modulus' if str(cfg.get('sigma', 'free')).lower() == 'modulus' else None
    res = bm_top.fit_topo(
        f, z, spec, model=m,
        n_warmup=int(cfg.get('n_warmup', 100)),
        n_samples=int(cfg.get('n_samples', 160)),
        num_chains=max(1, int(cfg.get('num_chains', 2))),
        seed=int(cfg.get('seed', 0)), progress=False,
        sigma=sig)
    s, keys = res['s'], tuple(m.names)
    n = len(np.asarray(s[keys[0]]))
    idx = np.linspace(0, n-1, min(n, 400)).astype(int)
    f_plot = _dense_freq(f) if f_plot is None else f_plot
    w_ref = float(2*np.pi*np.sqrt(f.min()*f.max()))

    def _curves(ff):
        w = 2*np.pi*np.asarray(ff, float)
        return _median_z([m.z_np(w, {k: float(np.asarray(s[k])[i]) for k in keys},
                                   w_ref=w_ref) for i in idx])

    zpost, zpost_plot = _curves(f), _curves(f_plot)
    params = {k: float(np.median(np.asarray(s[k]))) for k in keys}
    params['spec'] = spec
    params['sigma_mode'] = sig or 'free'
    _elpd = res.get('elpd')
    _elpd = None if _elpd is None else float(_elpd)
    _se = res.get('elpd_se')
    params['elpd'] = _elpd
    params['elpd_se'] = None if _se is None else float(_se)
    _pk = res.get('pareto_k')
    params['pareto_k_bad'] = (None if _pk is None
                              else float(np.mean(np.asarray(_pk) > 0.7)))
    return dict(model='CUSTOM', params=params, p=None, rmse=_rmse(zpost, z),
                bic=None, zmodel=zpost, zmodel_plot=zpost_plot,
                elpd=_elpd,
                bayes_notes=list(res.get('notes') or []),
                rhat_max=res.get('rhat_max'),
                divergences=res.get('divergences'))



def _bayes_context_notes(f, z, cfg, ks, na_models, v_has):
    """贝叶斯手动档的只读标注：结构预检 / DRT 峰数 / KK 自洽性。

    全部只写 reason，不改 chosen、不设门禁——手动档的价值就是让用户
    自己指定假设；这里只把"已知但此前没摆出来"的信息补到说明里。
    """
    notes = []
    try:
        fam = detect_spectrum_family(f, z)
        if fam.get('family') == 'NA' and v_has:
            notes.append('结构预检：低频感抗 %s Hz（%s 点）⇒ V 族纯串联结构上'
                         '造不出低频 R∥L 环；V 曲线只作对照，参数不宜引用'
                         % (fam['stats'].get('f_ind_lo'),
                            fam['stats'].get('n_ind_lo')))
        elif fam.get('family') == 'V+L':
            notes.append('结构预检：只有高频感抗，V 挂 include_L 即可表达')
    except Exception:
        pass
    if v_has and ks:
        try:
            pk = _drt_peaks(f, z)
            if pk:
                notes.append('DRT 峰数=%d（λ=1e-3，对 λ 敏感，只作参考）；'
                             '当前手动 K=%s' % (len(pk), ','.join(str(k) for k in ks)))
        except Exception:
            pass
    try:
        import bm_kk
        kk = bm_kk.kk_check(f, z)
        st = str(kk.get('status') or '').lower()
        # unavailable（如本机没装 impedance）不写进每条 reason，避免刷屏；
        # 真有 warn/fail 才提示，且把长原因截短。
        if st in ('warn', 'fail'):
            notes.append('Lin-KK=%s%s' % (st, ('（%s）' % str(kk.get('reason'))[:40])
                                          if kk.get('reason') else ''))
    except Exception:
        pass
    return notes

def fit_spectrum_bayes(f, zre, zim, models=None, zim_sign=1, cfg=None,
                       custom=None, mask=None):
    """一条谱的贝叶斯拟合；与最小二乘返回同构，便于面板结果表/绘图复用。"""
    f = np.asarray(f, float)
    z = np.asarray(zre, float) + 1j*np.asarray(zim, float)*zim_sign
    f, z = _apply_mask(f, z, mask)
    o = np.argsort(f); f, z = f[o], z[o]
    cfg = cfg or {}
    spec = str(custom or '').strip()
    # 自定义电路只跑它自己：它的参数名/先验与 V 族、n/a 族都不是一套口径，
    # 混在一张表里按 RMSE 排序没有意义。
    base = [] if spec else expand_models(models or ['V'])
    # 'V' 经 expand_models 展开成 V-K* 模型名；n/a 族按名字识别。两族可混选：
    # 各自跑完按后验中位曲线 RMSE 同池排序。注意 V 族用 bm_core voigt 分量、
    # n/a 族用 bm_top adr/nested，参数口径不同，RMSE 可比但机制解释需外部证据。
    #
    # T18 三层在 NUTS 侧没有模型定义（`bm_top` 只到 nested-2）。以前这里
    # 不过滤，理由是「UI 把 T18 置灰了」，但置灰只挡单选——选「n/a 族 · 全部」
    # 时 `NA:all` 会把 T18 一起展开进来，于是每条谱的 reason 末尾都挂一句
    # 「失败：T18_bmdrt_nested3: ValueError: bmdrt NUTS 只支持 T15/T16/T17」
    # （实测 AZ31 路由开时就是这样）。这不是错误，是能力边界，所以：
    #   · 在这里就剔掉，不让它进候选池；
    #   · 在 reason 里单独写一句「T18 仅最小二乘」，不混进「失败」列表。
    na_req = [m for m in base if m in NA_ALL]
    na_models = [m for m in na_req if m != _T18]
    na_dropped = [m for m in na_req if m == _T18]
    v_has = any(m not in NA_ALL for m in base)
    fplot = _dense_freq(f)
    fits, errors, ks = {}, [], []
    # 扩散自动档判定放在两族之前：n/a 族也要按同一口径展开（原来只在 V 族
    # 分支里算，n/a 单跑时 'auto' 会原样漏进 bm_top 直接报错）。
    raw_diff = cfg.get('diffusion')
    diffs, dmode = _diff_candidates(raw_diff)      # 面板口径，进内核前才翻译
    auto_diff, auto_wo = dmode == 'auto', dmode == 'auto_wo'
    if spec:
        try:
            fits['CUSTOM'] = _bayes_topo(f, z, spec, cfg, f_plot=fplot)
        except Exception as e:
            raise RuntimeError(f'自定义电路贝叶斯失败：{type(e).__name__}: {e}')
    else:
        if na_models:
            for m in na_models:
                try:
                    fits[m] = _bayes_na(f, z, m, cfg, f_plot=fplot)
                except Exception as e:
                    errors.append(f'{m}: {type(e).__name__}: {str(e)[:80]}')
        if v_has:
            ks = _parse_ks(cfg.get('K', 1))
            # 扩散名一律用**面板口径**（W 半无限 / Ws tanh 透射 / Wo coth），
            # 进内核前由 _to_bmd_diff 翻译。自动档只比 无 与 W（半无限）——
            # bmdrt 的 diffusion_gate 也是这个口径；Ws(透射) 需要显式选。
            for k in ks:
                for diff in diffs:
                    kcfg = dict(cfg); kcfg['K'] = k; kcfg['diffusion'] = diff
                    try:
                        r = _bayes_voigt(f, z, kcfg, f_plot=fplot)
                        suffix = {'W': '_W', 'Ws': '_Ws', 'Wo': '_Wo'}.get(diff, '')
                        nm = f'BAYES_V_K{k}{suffix}'
                        r['model'] = nm
                        fits[nm] = r
                    except Exception as e:
                        tag = f'K{k}' + (f'+{diff}' if diff else '')
                        errors.append(f'{tag}: {type(e).__name__}: {str(e)[:80]}')
        if not fits:
            raise RuntimeError('贝叶斯全部失败：'+' | '.join(errors))

    # 自动含 Wo 时先做可分辨性前提检验：Ws/Wo 在 ωτ_D≫1 时同形，
    # 不可分就不能因为 RMSE 略小而宣称有限长扩散（沿用 bmdrt 口径）。
    wo_dres, wo_ok = None, True
    if auto_wo:
        _ensure_bmd_root()
        import bm_diff
        wofit = next((r for nm, r in fits.items() if nm.endswith('_Wo')), None)
        if wofit is None:   # n/a 族不做候选行，Wo 档只可能藏在 params.diffusion
            wofit = next((r for r in fits.values()
                          if (r.get('params') or {}).get('diffusion') == 'Wo'),
                         None)
        tau = (wofit or {}).get('params', {}).get('tauD')
        try:
            s_wo = {'tauD': np.asarray([float(tau)])} if tau is not None else None
            wo_dres = bm_diff.diffusion_resolution(f, s=s_wo, diffusion='Wo')
            wo_ok = (bool(wo_dres.get('resolvable'))
                     and str(wo_dres.get('level')) == 'resolvable')
        except Exception as e:
            wo_dres = {'level': 'unknown', 'note': f'{type(e).__name__}: {e}'}
            wo_ok = False

    # 显式选了“自动含 Wo”就把 Wo 一起排进去；判据只作警示，不偷偷剔除。
    rank_pool = fits
    # 采样门禁与 bmdrt 对齐：R̂>1.01 / ESS<400 / 有发散 → 不参与胜出。
    # 以前 chosen 只看 RMSE，NA 支没被同等检查，跨族比较不对称：
    # 0005mA 上 V 支被 R̂/ESS/div 拒绝，T16 却以 0.3% RMSE 优势“胜出”。
    def _samp_state(r):
        rh, ess, dv = r.get('rhat_max'), r.get('ess_min'), r.get('divergences')
        if rh is None and ess is None and dv is None:
            return None
        if ((rh is not None and float(rh) > 1.01) or
                (ess is not None and float(ess) < 400) or
                (dv is not None and int(dv) > 0)):
            return False
        return True
    ok = [m for m in rank_pool if _samp_state(rank_pool[m]) is True]
    unk = [m for m in rank_pool if _samp_state(rank_pool[m]) is None]
    pool = ok or unk or list(rank_pool)
    chosen = min(pool, key=lambda m: rank_pool[m]['rmse'])
    samp_status = 'converged' if ok else ('degraded' if unk else 'rejected')
    for r in fits.values():
        zm = r.get('zmodel')
        if zm is not None:
            r['rwp'], r['rwp_w'], r['acf'] = _resid_quality(zm, z)
            r['band'] = _band_resid(f, zm, z)
    order = sorted(rank_pool, key=lambda m: rank_pool[m]['rmse'])[:3]
    keep = list(dict.fromkeys([chosen] + order))[:4]
    best_rmse = float(rank_pool[order[0]]['rmse'])
    def _samp_verdict(m):
        """T03：采样可信度与曲线误差排名分开写。诊断缺失≠诊断通过——
        算不出时明说「未获得」，不能留空让用户以为没问题。"""
        r = fits[m]
        rh, ess, dv, bn = (r.get('rhat_max'), r.get('ess_min'),
                           r.get('divergences'), r.get('bayes_notes') or [])
        if rh is None and ess is None and dv is None and not bn:
            return '采样诊断未获得'
        bad = []
        if rh is not None and rh > 1.01:
            bad.append(f'R̂max={rh:.3f}>1.01')
        if ess is not None and ess < 400:
            bad.append(f'ESSmin={ess:.0f}<400')
        if dv:
            bad.append(f'{dv} 个发散')
        if not bad and bn:
            bad = [str(x)[:60] for x in bn[:2]]
        if bad:
            return '采样未收敛：' + '；'.join(bad)
        return '采样可用'

    ranking = [dict(model=m, metric='RMSE',
                    value=round(float(fits[m]['rmse']), 5),
                    delta=round(float(fits[m]['rmse'])-best_rmse, 5),
                    rwp=(round(float(fits[m]['rwp']), 3)
                         if np.isfinite(fits[m].get('rwp', np.nan)) else None),
                    rwp_w=(round(float(fits[m]['rwp_w']), 3)
                           if np.isfinite(fits[m].get('rwp_w', np.nan)) else None),
                    acf=(round(float(fits[m]['acf']), 3)
                         if np.isfinite(fits[m].get('acf', np.nan)) else None),
                    alarm=_acf_note(fits[m].get('acf')),
                    rhat_max=fits[m].get('rhat_max'),
                    ess_min=fits[m].get('ess_min'),
                    divergences=fits[m].get('divergences'),
                    sample_verdict=_samp_verdict(m),
                    verdict=('采纳' if m == chosen else '候选')) for m in keep]
    note = '贝叶斯后验中位数（NUTS）；按后验中位曲线 RMSE 取优，无 BIC 门'
    _bn = str(cfg.get('budget_note') or '').strip()
    if _bn:
        note += '；采样预算=' + _bn[:80]
    for _ctx in _bayes_context_notes(f, z, cfg, ks, na_models,
                                     any(m not in NA_ALL for m in base)):
        note += '；' + _ctx
    # T03：采纳候选的采样可信度直接写进结论行——RMSE 排名与链质量是两回事，
    # 低预算任务不能只凭「RMSE 最低」看起来像可信采纳。
    _sv = _samp_verdict(chosen) if chosen in fits else '采样诊断未获得'
    if _sv != '采样可用':
        note = f'【{_sv}】' + note
    if samp_status != 'converged':
        note += (f'；采样门禁（与 bmdrt 同线 R̂≤1.01/ESS≥400/div=0）：'
                 f'{samp_status}')
    if na_models and v_has:
        note += ('；跨族混池：V 族（voigt K 分量）与 n/a 族（adr/nested）同池比'
                 ' RMSE，两族参数口径不同，胜出不等于机制证据')
    if spec:
        note = f'自定义电路「{spec}」的 NUTS 后验（后验中位曲线）'
        bn = fits['CUSTOM'].get('bayes_notes') or []
        if bn:
            note += '；收敛诊断：' + '；'.join(bn)
    if str(cfg.get('sigma', 'free')).lower() == 'modulus':
        note += '；噪声口径=逐点 σ=k·|Z|（采相对噪声 k，与 LS 同构）'
    else:
        note += '；噪声口径=自由 σ（采 s_re/s_im，bmdrt 原版）'
    if ks:
        note += f'；扫描 K={",".join(str(x) for x in ks)}'
    if auto_diff:
        note += ('；扩散自动：无 vs W(半无限) 按 RMSE 取优（Ws 透射需手动选）'
                 + ('；n/a 族按模型各自取优，各档 RMSE 见参数 diffusion_scan'
                    if na_models else ''))
    if auto_wo:
        tag = '；n/a 族同样逐档取优' if na_models else ''
        if wo_ok:
            note += ('；扩散自动含 Wo：判据判为可分辨，无/W/Wo 一起按 RMSE 取优'
                     + tag)
        else:
            dmsg = (wo_dres or {}).get('note', '')
            note += ('；扩散自动含 Wo：W/Wo 在本频段不可分，Wo 仍参与 RMSE 统计取优'
                     '（不能作为有限长扩散的物理证据）'
                     + tag
                     + (f'（{dmsg[:60]}）' if dmsg else ''))
    if len(order) > 1:
        note += f'；保留 {len(keep)} 个候选（按 RMSE 排序）'
    if any(r['params'].get('include_L_source') == 'detect_L'
           for r in fits.values()):
        note += '；L 由 detect_L 自动判定'
    # T18 不进候选池是能力边界，不是「跑失败了」——单列一句，别混进 errors。
    # 否则用户会把它当故障去查（旧文案就是把它写在「失败：」后面）。
    if na_dropped:
        note += '；' + _T18_NUTS_NOTE + '（本次已跳过，未计入候选）'
    if errors:
        note += '；失败：'+' | '.join(errors)
    # 与 bmdrt 同构的状态字段：_merge_bmdrt_families 的 eligible 靠它排除
    # 采样不可用的 NA 候选，避免“V 被严格门禁踢掉、NA 无门禁捡漏”。
    for _m, _r in fits.items():
        _st = _samp_state(_r)
        _sm = ('converged' if _st is True else
               'degraded' if _st is None else 'rejected')
        _p = _r.get('params')
        if not isinstance(_p, dict):
            _p = {}
            _r['params'] = _p
        _p['selection_status'] = _sm
        _p['grade'] = {'converged': 2, 'degraded': 1, 'rejected': 0}[_sm]
        # 诊断数值也写进 params：merge 路径的候选行标签要靠它报出越线项，
        # 只写在 fit 层（rhat_max 等）时那边取不到，只能退回一句“未收敛”。
        _p['rhat_max'] = _r.get('rhat_max')
        _p['bulk_min'] = _r.get('ess_min')
        _p['tail_min'] = _r.get('ess_min')
        _p['divergences'] = _r.get('divergences')
        _p['n_draw'] = _r.get('n_draw')
    dec = dict(chosen=chosen, reason=note, winner=chosen, dbic=None,
               selection_status=samp_status,
               ranking=ranking, keep=keep, diffusion_resolution=wo_dres)
    return dict(f=f, fplot=fplot, z=z, fits=fits, dec=dec, chosen=chosen,
                Rs_hf=float(np.median(z.real[-3:])),
                Rpol=float(z.real[0]-np.median(z.real[-3:])),
                f_peak=float(f[np.argmax(-z.imag)]))


# ---------------------------------------------------------------------------
# bmdrt 全自动：V 族走 bm_real.run（K 扫描 + 扩散/W 门 + detect_L）；
#               n/a 族自动跑 T15/T16/T17 并取后验 RMSE 最优。
# 只读调用 bmdrt，输出改写到面板 workspace，不改 bmdrt 的 figures/results。
# ---------------------------------------------------------------------------
def _aligned_na_cfg(cfg):
    """n/a 支采样预算对齐 V 支（bm_real.KW = 3000/1000/3）。

    调用方显式给的 n_warmup / n_samples / num_chains 优先；没给才从内核
    KW 取。V 支与 n/a 支此前预算差 10–30 倍，门禁却用同一条线——
    AZ31 上 n/a rmse 0.106 远好于 V 0.471 却全被拒，就是这个原因。
    """
    out = dict(cfg or {})
    try:
        import bm_real as _bmr
        defaults = {k: int(_bmr.KW.get(k, d))
                    for k, d in (('n_warmup', 3000), ('n_samples', 1000),
                                 ('num_chains', 3))}
    except Exception:
        defaults = dict(n_warmup=3000, n_samples=1000, num_chains=3)
    for k, v in defaults.items():
        out.setdefault(k, v)
    return out


def _route_family(f, z, cfg, na_models):
    """bmdrt 全自动的族预判路由：返回 (route, note)。

    route ∈ {'V', 'NA', None}；None 表示判不出、维持两族全扫。

    两段式，兼顾速度和误判：
      1. 结构预检（免费）：没有低频感抗点 ⇒ V 族纯串联就能表达，直接只跑 V。
         这一步对绝大多数谱生效，不花任何拟合时间。
      2. 有低频感抗 ⇒ 不能盲信（2EMC 短接谱有 1–4 个噪声穿越，V 反而大胜）。
         用 LS 快筛两族（秒级，取各自全池最小 rmse、不套门），差距超过
         `family_route_margin`（默认 10%）才只跑判到的那族；差距小判不出，
         全扫兜底。10% 来自真实谱实测：AZ31 的 NA 优势 38.7%–86.6%，
         Blank 的 NA"优势"只有 5.2%（LS 噪声级），中间有明显空档。

    **只做路由，不做判决**：被跳过的族不采样、不进候选表；reason 里必须
    写明是预判跳过，避免用户把"没跑"读成"跑了但输了"。
    """
    if not cfg.get('family_route', True):
        return None, ''
    fam = detect_spectrum_family(f, z)
    n_lo = int(fam['stats'].get('n_ind_lo') or 0)
    if n_lo == 0:
        return 'V', ('族预判：结构预检无低频感抗点（Im Z>5%·max|Z|），'
                     'V 族纯串联可表达 → 只跑 V 支，n/a 支未采样')
    try:
        margin = max(0.0, float(cfg.get('family_route_margin', 0.10)))
    except (TypeError, ValueError):
        margin = 0.10
    try:
        ov = fit_spectrum(f, z.real, z.imag, models=['V'], auto=True,
                          zim_sign=1)
        on = fit_spectrum(f, z.real, z.imag, models=list(na_models), auto=True,
                          zim_sign=1)

        def _best(o):
            vals = [float(x['rmse']) for x in (o.get('fits') or {}).values()
                    if np.isfinite(x.get('rmse', np.nan))]
            return min(vals) if vals else np.nan
        rv, rn = _best(ov), _best(on)
    except Exception as e:                        # LS 快筛失败就全扫兜底
        return None, (f'族预判 LS 快筛失败（{type(e).__name__}: '
                      f'{str(e)[:60]}）→ 两族都跑')
    if not (np.isfinite(rv) and np.isfinite(rn)):
        return None, '族预判 LS 快筛无有效 rmse → 两族都跑'
    d = (rv - rn) / rv
    if d > margin:
        return 'NA', (f'族预判：低频感抗 {n_lo} 点，LS 快筛 n/a rmse={rn:.4g} '
                      f'低于 V {rv:.4g} 达 {d:.1%}（>{margin:.0%}）'
                      ' → 只跑 n/a 支，V 支未采样')
    if d < -margin:
        return 'V', (f'族预判：低频感抗 {n_lo} 点经 LS 快筛判为噪声/短接，'
                     f'V rmse={rv:.4g} 低于 n/a {rn:.4g} 达 {-d:.1%}'
                     ' → 只跑 V 支，n/a 支未采样')
    return None, (f'族预判：低频感抗 {n_lo} 点，但 LS 快筛两族只差 '
                  f'{abs(d):.1%}（<{margin:.0%}）判不出 → 两族都跑')



def _rank_diag(fd):
    """候选行可核对的采样/比较诊断，供结果表「判定 / 诊断」展开列显示。

    只放数值与状态，不放结论性形容词；判定列另行计算。
    """
    p = fd.get('params') or {}
    out = {}
    for src, dst in (('rhat_max', 'rhat_max'), ('bulk_min', 'ess_min'),
                     ('tail_min', 'ess_tail'), ('divergences', 'divergences'),
                     ('n_draw', 'n_draw'), ('elpd', 'elpd'),
                     ('dse', 'dse'), ('elpd_diff', 'elpd_diff'),
                     ('cmp_weight', 'cmp_weight'), ('cmp_rank', 'cmp_rank'),
                     ('selection_status', 'selection_status'), ('grade', 'grade'),
                     ('selection_tier', 'selection_tier'),
                     ('k_np', 'k_np')):
        v = p.get(src)
        if v is not None:
            out[dst] = round(float(v), 4) if isinstance(v, (int, float, np.floating)) else v
    return out

def _merge_bmdrt_families(out_v, f, z, na_models, cfg):
    """跨族：V 支（bm_real 全自动）+ n/a 支（T15–T17 后验）按 RMSE 同池比较。

    两支的原生判据不同（V 用 ELPD+门禁，n/a 用后验 RMSE），不能直接比 ELPD；
    但两支都给出后验中位曲线，RMSE 是共同口径。胜出只说明曲线贴数据，
    不等于机制证据——note 里写明，别让排序看起来像物理判定。
    """
    auto_cfg = _aligned_na_cfg(cfg)
    auto_cfg['include_L'] = 'auto'
    na_error = ''
    try:
        out_na = fit_spectrum_bayes(f, z.real, z.imag, models=na_models,
                                    zim_sign=1, cfg=auto_cfg)
    except Exception as e:      # n/a 支整体失败不能把整条谱判死：V 支结果仍可用
        na_error = f'{type(e).__name__}: {str(e)[:100]}'
        out_na = dict(fits={}, dec={})
    fits = dict(out_v['fits'])
    fits.update(out_na['fits'])
    for r in fits.values():
        zm = r.get('zmodel')
        if zm is not None and not np.isfinite(r.get('rmse', np.nan)):
            r['rmse'] = _rmse(zm, z)
            r['rwp'], r['rwp_w'], r['acf'] = _resid_quality(zm, z)
            r['band'] = _band_resid(f, zm, z)
    if not fits:
        raise RuntimeError(f'n/a 支全部失败且 V 支无结果：{na_error or "空候选池"}')
    # 采纳资格只给"收敛/可用"的候选：grade=0（R̂/ESS 未过）的 V 支对照曲线
    # 可以显示、可以进 ranking 供横向比较，但绝不参与胜出——否则 RMSE 恰好
    # 最小的未收敛链会被包装成"采纳"，与 bm_real 的门禁结论直接冲突。
    eligible = [m for m in fits
                if not (fits[m].get('params') or {}).get('unconverged')
                and str((fits[m].get('params') or {}).get('selection_status') or '')
                not in ('rejected',)
                and (fits[m].get('params') or {}).get('grade') != 0]
    _all_rejected = not eligible
    if _all_rejected:
        # 全部未过门禁：沿用 V 支原生 chosen（ELPD + 简约优先），
        # 不用 RMSE 重排——否则 merge 会用“曲线更贴”的 K3 推翻
        # bmdrt 自己选的 K2，两套口径打架。
        _vch = str(out_v.get('chosen') or '')
        eligible = [_vch] if _vch in fits else list(fits)
    order = sorted(fits, key=lambda m: fits[m]['rmse'])
    elig_order = [m for m in order if m in eligible]
    chosen = elig_order[0] if elig_order else order[0]
    # ---- 跨族简约保护（2026-12-06）------------------------------------
    # 背景：BIC 口径下多出来的参数要付 ln(n) 的代价，所以“多参数只换微小
    # 改善”会被判过拟合；但 merge 用 RMSE 同池比时没有这个惩罚，于是
    # 0005mA 上 T16 以 0.3% 的优势压过 V 就被包装成胜出。
    # 补一道门槛：n/a 必须比 V 最优低超过 na_margin 才算真胜出。
    #
    # 关键修正（2026-12-06 二次）：**这道保护的前提是「n/a 参数更多」，
    # 而这个前提不能假设，必须现算**。原代码先按 n/a 多 4–6 个参数写死，
    # 再拿 `len(params)` 粗略佐证；实测（probe_na_margin）V-K2-ZARC 带 L
    # 是 k=8、T17 是 k=7——n/a 反而更少。此时再按「多参数换微小改善」退回
    # V，结论与理由互相矛盾（n/a 既更贴又更简约，却被判过拟合）。
    # 现在的口径：只有 n/a 真的比 V 多参数时，才用 na_margin 挡；
    # 参数相等或更少时，n/a 赢了就是赢了，不拦。
    na_margin = 0.02
    if isinstance(cfg, dict) and cfg.get('na_margin') is not None:
        try:
            na_margin = max(0.0, float(cfg['na_margin']))
        except (TypeError, ValueError):
            na_margin = 0.02
    _margin_note = ''
    if not _all_rejected and name_family(chosen) == 'NA':
        v_elig = [m for m in elig_order if name_family(m) == 'V']
        if v_elig:
            v_best = v_elig[0]
            rv = float(fits[v_best]['rmse'])
            rn = float(fits[chosen]['rmse'])
            # 参数个数必须用统一口径（n_free_params），不能数 params 的键：
            # 两支的 params 装的东西根本不同——LS 分支的 T15 只有 8 个键且
            # 含派生量 G/L_ad（少算），后验分支的 T15 是 11–12 个键且含扩散/
            # σ/元信息（多算）。同一个模型换个引擎就换一个 k。
            _k_v = n_free_params(fits[v_best].get('params') or {}, v_best)
            _k_na = n_free_params(fits[chosen].get('params') or {}, chosen)
            _d_k = _k_na - _k_v
            _gain = (rv - rn) / rv if rv > 0 else -1.0
            if _d_k > 0 and 0 <= _gain < na_margin:
                _margin_note = (
                    f'；n/a 族 {chosen}（k={_k_na}）的 RMSE 只低 '
                    f'{_gain * 100:.2f}%（<{na_margin * 100:.0f}%）'
                    f'却多 {_d_k} 个参数——按过拟合处理，'
                    f'保留更简约的 {v_best}（k={_k_v}）')
                chosen = v_best
            elif _d_k <= 0:
                # n/a 赢了且参数不多于 V：na_margin 不适用。写一句，免得
                # 读者以为「没提门槛」=「门槛没生效」——这里是真的不该生效。
                _margin_note = (
                    f'；n/a 族 {chosen}（k={_k_na}）RMSE 低 {_gain * 100:.2f}%，'
                    f'且参数不多于 V 最优 {v_best}（k={_k_v}）——'
                    f'简约保护不适用（它只拦「多参数换微小改善」）')
    # 混池不再让 n/a 支把 V 支全挤掉：先按 RMSE 取前 5，
    # 再补到至少 2 条 V 族候选（用户要看同族不同 K 的横向比较）。
    keep = list(dict.fromkeys([chosen] + order))[:5]
    v_names = [m for m in order if name_family(m) == 'V']
    for m in v_names:
        if len([x for x in keep if name_family(x) == 'V']) >= 2:
            break
        if m not in keep:
            keep.append(m)
    keep = keep[:6]
    best = float(fits[chosen]['rmse'])
    ranking = []
    for m in keep:
        fd = fits[m]
        ranking.append(dict(model=m, metric='RMSE',
                            value=round(float(fd['rmse']), 5),
                            delta=round(float(fd['rmse'])-best, 5),
                            rmse=round(float(fd['rmse']), 5),
                            rwp=(round(float(fd['rwp']), 3)
                                 if np.isfinite(fd.get('rwp', np.nan)) else None),
                            rwp_w=(round(float(fd['rwp_w']), 3)
                                   if np.isfinite(fd.get('rwp_w', np.nan)) else None),
                            acf=(round(float(fd['acf']), 3)
                                 if np.isfinite(fd.get('acf', np.nan)) else None),
                            alarm=_acf_note(fd.get('acf')),
                            # 统一口径的自由参数个数：跨族 RMSE 比较没有
                            # BIC 的 ln n 惩罚，读者需要自己看到「这条比那条
                            # 多几个参数」才能判断 0.3% 的改善值不值。
                            k_np=n_free_params(fd.get('params') or {}, m),
                            verdict=_row_verdict(m, fd.get('params') or {},
                                                  chosen),
                            **_rank_diag(fd)))
    na_note = _na_failure_note(na_models, na_error)
    fam = detect_spectrum_family(f, z)
    # 结构预检与最终 chosen 冲突时**必须显式写出来**，不能让一个采样失败的
    # n/a 支静默地把族判成 V。AZ31-4Li_100 实测：n/a rmse 0.106–0.170
    # 远好于 V 的 0.471，但 T15/T16/T17 的 R̂=1.06–1.09、ESS=13–42
    # 全被门禁拒掉，chosen 落到 V——这是"n/a 支约束不了"而不是"V 族胜出"。
    # 按 detect_spectrum_family 的职责边界，这里只写 reason，不改 chosen。
    _conflict_note = ''
    if fam.get('family') == 'NA' and name_family(chosen) == 'V':
        _bad_na = [m for m in fits if name_family(m) == 'NA'
                   and int((fits[m].get('params') or {}).get('grade') or 0) == 0]
        if _bad_na:
            rv_best = min([fits[m]['rmse'] for m in fits
                           if name_family(m) == 'V'] or [np.nan])
            rn_best = min([fits[m]['rmse'] for m in fits
                           if name_family(m) == 'NA'] or [np.nan])
            _conflict_note = (
                f'；**结构预检判 n/a 族而 chosen 落在 V 支**：n/a 最优 rmse'
                f'={rn_best:.4f} 优于 V 最优 {rv_best:.4f}，但 n/a 候选 '
                f'{len(_bad_na)} 条全部未过采样门禁（R̂/ESS/div）——'
                '这是 n/a 族采样约束不了，不是 V 族胜出；本次族结论不可信，'
                'V 曲线只能作对照、参数不宜引用')
    ranking = gate_candidate_rows(fits, ranking, chosen, na_error, fam)
    # reason 里只追加「数据侧 V 族不适用」——与 chosen 是谁无关，V 行确实
    # 在表里（要么是 chosen，要么是候选），读者需要知道这条 V 曲线怎么来的。
    if fam['notes']:
        na_note = (na_note + '；' if na_note else '') + '；'.join(fam['notes'])
    if na_note:
        note = out_v['dec']['reason'] + '；' + na_note
    else:
        note = (out_v['dec']['reason']
                + '；跨族自动判族：V 支（bm_real 全自动，选 K/门禁按 ELPD）与'
                  ' n/a 支（T15–T17 后验 RMSE）已同时跑，上表按后验中位曲线 RMSE'
                  ' 同池排序；两族判据与参数口径不同，胜出只说明曲线贴数据，'
                  '不等于机制证据')
    if _all_rejected:
        note += ('；**V 支与 n/a 支均未过采样门禁**（R̂≤1.01/ESS≥400/div=0），'
                 f'chosen 沿用 bmdrt 原生 K（{chosen}），只是相对排序，不能当结论')
    if _margin_note:
        note += _margin_note
    if _conflict_note:
        note += _conflict_note
    dec = dict(chosen=chosen, reason=note, winner=chosen, dbic=None,
               ranking=ranking, keep=keep)
    return dict(out_v, fits=fits, dec=dec, chosen=chosen)


# T04：bm_real 内核用模块全局（KW/OUT）传配置，redirect_stdout 是进程级，
# 内核 API 没有逐任务参数入口——两个 bmdrt_auto 并发时后者会改写前者的
# seed/输出目录（已复现：job0 退出时读到 job1 的 seed）。这里把
# 「写全局 → 跑内核 → 恢复」整段互斥，**只串行化 bmdrt_auto 之间**；
# LS 与普通贝叶斯链的配置本来就是逐调用传参，不受这把锁影响。
_BMDRT_AUTO_LOCK = threading.Lock()


def _capture_loo_note(err, ctx=None):
    """bm_real 的 LOO 失败钩子：把失败原因记成共用的可读一行。

    只记账，不改判据：bm_real 那边 elpd 仍然是 NaN、`loo_error` 仍然照旧落盘，
    select_k 走"LOO 不可用"分支。这里多做的一件事是**带上上下文**
    （哪个 K、哪条谱）——否则面板只显示一句裸 ImportError，无法定位。
    """
    _cap_loo_note.append(f"K={ctx if ctx is not None else '?'}: "
                         f"{type(err).__name__}: {str(err)[:120]}")


_cap_loo_note: list = []


def fit_spectrum_bmdrt_auto(f, zre, zim, models=None, zim_sign=1, cfg=None,
                            mask=None):
    import io
    import os
    import time
    import contextlib
    from pathlib import Path
    import pandas as pd
    _ensure_bmd_root()
    import bm_real
    import bm_core

    f = np.asarray(f, float)
    z = np.asarray(zre, float) + 1j*np.asarray(zim, float)*zim_sign
    f, z = _apply_mask(f, z, mask)
    o = np.argsort(f); f, z = f[o], z[o]
    cfg = cfg or {}
    # 逐点口径在 bmdrt 原版链路里叫 'perpoint'（固定 2%·|Z|，σ 不进采样）；
    # 面板/NUTS 档的 'modulus' 在这里映射过去。口径随结果落盘。
    sig_mode = ('modulus' if str(cfg.get('sigma', 'free')).lower() == 'modulus'
                else 'free')
    base = expand_models(models or ['V'])
    # T18 同样剔掉（同 fit_spectrum_bayes 的理由：`NA:all` 会带进来，
    # 而全自动档的 n/a 支也是 NUTS）。最小二乘侧不从这条路走，不受影响。
    na_req = [m for m in base if m in NA_ALL]
    na_models = [m for m in na_req if m != _T18]
    na_dropped = [m for m in na_req if m == _T18]
    v_has = any(m not in NA_ALL for m in base)
    # 族预判路由（2026-12-06）：默认开。结构预检无低频感抗就直接只跑 V；
    # 有低频感抗再用 LS 快筛两族，差距够大才只跑判到的那族，判不出仍全扫。
    # 关闭方式：cfg['family_route']=False。阈值 cfg['family_route_margin']。
    route, route_note = None, ''
    if na_models and v_has:
        route, route_note = _route_family(f, z, cfg, na_models)
    if route == 'V':
        na_models = []                     # 末尾不再触发跨族 merge
    if na_models and (not v_has or route == 'NA'):
        auto_cfg = _aligned_na_cfg(cfg)
        auto_cfg['include_L'] = 'auto'
        out = fit_spectrum_bayes(f, z.real, z.imag, models=na_models,
                                 zim_sign=1, cfg=auto_cfg)
        out['dec']['reason'] = ('bmdrt 全自动（n/a）：T15/T16/T17 全部采样；'
                                + (route_note + '；' if route_note else '')
                                + out['dec']['reason'])
        out['dec']['family_route'] = route or 'n/a only'
        return out
    # P0（打包）：冻结后 __file__ 在只读 _MEIPASS；有 BMDRT_FIT_HOME 时
    # 写数据根，源码跑法（不设该变量）路径与改动前逐位一致。
    _home = os.environ.get('BMDRT_FIT_HOME')
    outdir = ((Path(_home) / 'workspace' / 'results' / 'bmdrt_auto')
              if _home else
              Path(__file__).resolve().parent / 'workspace' / 'results' / 'bmdrt_auto')
    outdir.mkdir(parents=True, exist_ok=True)
    tmp = outdir / f'auto_{time.time_ns()}.csv'
    pd.DataFrame({'freq_Hz': f, 'Zre_ohm': z.real,
                  'Zim_ohm': z.imag}).to_csv(tmp, index=False)

    # LS 预判 K（cfg['fast_k']）：bmdrt 的 K 扫描要把 krange 里每个 K 都跑一遍
    # 完整 NUTS（3000 warmup + 1000 samples × 3 链），是整条链路最贵的一步。
    # 本文件的 LS（DRT 引导初值，秒级）先定 K，再用 K_force 只跑这一个 K，
    # 省掉 2/3 采样时间。
    # **默认关闭**：LS 用 BIC+可辨识性门禁，bmdrt 用 PSIS-LOO，两者口径不同，
    # 需在目标数据上确认一致率后再开。
    k_force = None
    k_hint = None
    if cfg.get('fast_k'):
        try:
            _ls = fit_spectrum(f, z.real, z.imag, models=['V'], auto=True)
            _ck = _ls['dec'].get('chosen') or ''
            k_hint = _k_of(_ck) or int(_ls['dec'].get('K') or 1)
            k_force = int(min(max(int(k_hint), 1), 5))
        except Exception:
            k_force, k_hint = None, None

    with _BMDRT_AUTO_LOCK:
        old_kw, old_out = dict(bm_real.KW), bm_real.OUT
        try:
            # 采样预算直接用 bmdrt 代码默认（bm_real.KW：3000/1000/3 链），
            # 面板不下调、不覆盖——此前下调预算是 K=2/K=3 门禁失败、
            # 候选曲线不可信的总根源。只有显式传 cfg 才覆盖（不常用）。
            if cfg:
                bm_real.KW.update(
                    n_warmup=int(cfg.get('n_warmup', bm_real.KW.get('n_warmup', 3000))),
                    n_samples=int(cfg.get('n_samples', bm_real.KW.get('n_samples', 1000))),
                    num_chains=max(int(cfg.get('num_chains', bm_real.KW.get('num_chains', 3))), 1),
                    seed=int(cfg.get('seed', bm_real.KW.get('seed', 0))))
            bm_real.OUT = outdir
            # LOO / compare 的失败原因只被 bm_real.run **print** 出来，
            # 而这里 stdout 被重定向进 StringIO 就丢了——用户看到的只剩
            # 一句 "ImportError: cannot import name 'convert_to_dataset'
            # from 'arviz.data'"，既不知道哪条谱、也不知道哪一步。
            # 所以：① 重定向的同时保留内容，异常时贴进报错；
            # ② 注册 bm_real 的 LOO 失败钩子，把"哪个 K、什么错"记成 reason。
            _cap = io.StringIO()
            # 注意用 setattr：bm_real 是运行时 import 的，直接写属性在
            # 静态检查里会报"模块没有该属性"，也会掩盖真正的拼错。
            setattr(bm_real, "LOO_NOTE_HOOK", _capture_loo_note)
            _cap_loo_note.clear()
            # 只跑一个 K 用 krange='K,K' 而不是 K_force：
            #   · `ks = list(range(lo, hi+1))` 同样只得到 [K]；
            #   · K_force 路径会跳过 `skipped_K` 的初始化（bm_real.py 2910 行只在
            #     非 K_force 分支里赋值），而 3152 行无条件读它 → UnboundLocalError。
            #   · 传 krange 会让 large_k_opt_in=True，顺带避开 2911 行把 hi 降级的
            #     "播种前跳过 K"分支（LARGE_K_MIN=4）。
            if k_force:
                kr = f'{int(k_force)},{int(k_force)}'
            else:
                kr = '1,3'
            # 可选例外（默认关）：只在 API 显式传 grade1_override=true 时生效。
            # 不传时 select_opts=None，面板旧结果的 K 口径逐位不变。
            _sel_opts = None
            if cfg.get('grade1_override'):
                _sel_opts = {'grade1_override': True}
                if cfg.get('dse_mult') is not None:
                    _sel_opts['dse_mult'] = float(cfg['dse_mult'])
            with contextlib.redirect_stdout(_cap):
                best = bm_real.run(str(tmp), krange=kr,
                                   auto_mechanism=True, include_L=None,
                                   kk_mode='warn', flip_im=False, quick=False,
                                   seed=int(cfg.get('seed', bm_real.KW.get('seed', 0))),
                                   likelihood=('perpoint' if sig_mode == 'modulus'
                                               else 'free'),
                                   ref_rwp=False, select_opts=_sel_opts)
            # bm_real.run 只在控制台打印、在落盘 json 里写 k_selection，
            # 返回值本身不带这段 note。要在 reason 里转述第一手剔除原因
            # （「K=3 剔除：Pareto-k>0.7 占 12%」这类），就得自己读回来。
            # 读失败不致命：reason 少一句，不影响任何数值。
            try:
                import json as _json
                _bp = Path(bm_real.OUT) / f'real_{tmp.stem}.json'
                if _bp.exists():
                    _kd = _json.loads(_bp.read_text(encoding='utf-8'))
                    if _kd.get('k_selection'):
                        best['k_selection'] = list(_kd['k_selection'])
            except Exception:
                pass
        except Exception as _exc:
            # 全自动最容易被一句没上下文的 ImportError 掩盖（面板实测）。
            # 把 bm_real 打出来的上下文（哪一步、哪个 K、LOO 错在哪）附上。
            _tail = [ln.strip() for ln in _cap.getvalue().splitlines() if ln.strip()][-6:]
            if _tail:
                raise RuntimeError(f"{type(_exc).__name__}: {_exc}｜"
                                   f"上下文：{' / '.join(_tail)}") from _exc
            raise
        finally:
            setattr(bm_real, "LOO_NOTE_HOOK", None)
            bm_real.KW.clear(); bm_real.KW.update(old_kw)
            bm_real.OUT = old_out
        try: tmp.unlink()
        except OSError: pass

    if not best:
        raise RuntimeError('bmdrt 全自动未返回结果（可能 KK 门禁拒绝或采样失败）')
    include_L = bool(bm_real.detect_L(f, z))

    f_plot = _dense_freq(f)

    def _post_curve(sv, ff=None):
        """按后验样本逐条算 Z 再逐点取中位（不用中位参数拼曲线）。

        ff=None 用于指标（原始实测频点）；传 f_plot 时只生成绘图曲线。
        中位必须对 Re/Im 分量分别取：复数 np.median 按字典序排序，中位
        样本随频率跳变，曲线会呈锯齿状——这与采样预算无关。
        """
        ff = f if ff is None else ff
        nn = len(sv['pi'])
        ii = np.linspace(0, nn-1, min(nn, 400)).astype(int)
        zz = np.array([bm_core.model_z(ff, bm_core.sample_params(sv, int(j),
                                                                 include_L),
                                       include_L=include_L) for j in ii])
        return _median_z(zz)

    cands = [c for c in (best.get('k_candidates') or []) if c.get('s') is not None]

    # bmdrt 自己的 K 若被判 rejected / grade 0（多为采样预算不足），
    # 面板**不再翻盘重挑**：门禁拒绝时按 1% 量级的 rms 差异换 K 没有统计
    # 意义（fast 预算下 K=3 的 rms 只比 K=2 好 0.9%，但 R̂=1.88 未收敛，
    # 后验中位曲线不可信），且会让面板图与 bmdrt 原生六联图选的 K 不一致，
    # 看起来像"拟合出大问题"。改为：直接采用 bmdrt 原生的选择与门禁结论，
    # 状态原样透传；候选 K 仍全部列出（带各自 grade/status），供对比出图。
    st_bm = str(best.get('selection_status') or '')
    gr_bm = best.get('grade')
    note_extra = ''
    _bn = str(cfg.get('budget_note') or '').strip()
    if _bn:
        note_extra += '；采样预算=' + _bn[:80]
    if k_force is not None:
        note_extra = (f'；K 由 LS 预判固定为 {k_force}（fast_k 快速模式，'
                      f'已跳过 bmdrt 的 K 扫描）')
    # 状态只写一次、按 grade 分别归因（_gate_attribution）。
    # 旧写法是 `if st in ('rejected','degraded') or gr == 0` → 一句
    # 「门禁未过，采样预算可能不足，建议加大 warmup/samples」包打天下，
    # 于是出现两种实打实的错判：
    #   · not_compared/grade=2（全自动档 krange='K,K' 时**每条谱都这样**）
    #     被写成「门禁未过」，而 grade=2 是严格通过——状态与分级打架；
    #   · rejected/grade=2 的真实原因是 φζ>1 / Pareto-k / LOO 不可用，
    #     加预算根本救不回来，文案却让用户去加预算。
    # bmdrt 自己的 k_selection note 里已有最准确的原因，这里只补一句
    # 面板口径的短归因，不重复、不编造。
    if st_bm or gr_bm is not None:
        _tag, _why, _fix = _gate_attribution(st_bm, gr_bm)
        if _tag:
            note_extra += ('；bmdrt 选择状态=%s（%s/grade=%s）：%s'
                           % (_tag, st_bm or '—',
                              gr_bm if gr_bm is not None else '—', _why)
                           + (('；' + _fix) if _fix else ''))
    # 原生选择被降级/拒绝时，bmdrt 的 k_selection note 才是第一手原因
    # （它会把「K=3 剔除：Pareto-k>0.7 占 12%」这类具体条目带上来）。
    # 以前面板只转述状态名，用户得去翻 bmdrt 控制台才能知道为什么。
    if st_bm in ('rejected', 'degraded') or gr_bm == 0:
        _kn = [str(x) for x in (best.get('k_selection') or []) if str(x).strip()]
        if _kn:
            note_extra += '；bmdrt 原生说明：' + ' / '.join(x[:120] for x in _kn[:2])
    # LOO/compare 失败时 bm_real 只 print；被吞掉后用户只看到裸 ImportError。
    # 把钩子记下的原因带进 reason，让「elpd 为空」有第一手解释。
    if _cap_loo_note:
        note_extra += '；ELPD 未算出：' + ' / '.join(_cap_loo_note[:2])
    s_use = best['s']
    k_use = int(best.get('K', 0))
    st_use = st_bm
    gr_use = gr_bm
    elpd_use = (float(best['elpd'])
                if np.isfinite(best.get('elpd', np.nan)) else None)

    zpost = _post_curve(s_use)
    zpost_plot = _post_curve(s_use, f_plot)
    mech = best.get('auto_mechanism')
    if isinstance(mech, dict):
        _gate = mech.get('gate') or {}
        mech = {k: v for k, v in mech.items()
                if k in ('status', 'selected', 'family', 'diffusion', 'reason',
                         'choice', 'delta', 'dse', 'diffusion_tried', 'grade')}
        # 2026-12-07：门控按形态路由后，补跑的可能是 Winf（半无限）也可能是
        # Ws（有限长透射）。这两个必须能区分出来，否则用户只看到「补跑了一次
        # 扩散」却不知道补的是哪一支。gate 只挑展示要用的几个标量。
        mech['gate_status'] = _gate.get('status')
        mech['gate_family'] = _gate.get('ws_family')
        mech['gate_term'] = _gate.get('ws_term')
        # bmdrt 的 "Ws" 是半无限，面板叫 "W"：展示层统一成面板口径
        if isinstance(mech.get('diffusion'), str):
            mech['diffusion'] = _from_bmd_diff(mech['diffusion'])
        if isinstance(mech.get('diffusion_tried'), str):
            mech['diffusion_tried'] = _from_bmd_diff(mech['diffusion_tried'])
    params = {'K': k_use,
              'include_L': include_L, 'include_L_source': 'detect_L',
              'selection_status': st_use,
              'selection_tier': best.get('selection_tier'),
              # 落一份统一的参数个数，跨族比较/候选表都用它，不再各算各的
              # （V 族结构与 n/a 族不同，数 params 键会得出互相矛盾的结果）。
              'k_np': n_free_params({'K': k_use, 'include_L': include_L,
                                     'diffusion_bmd': str(
                                         (best.get('auto_mechanism') or {}
                                          ).get('diffusion') or ''),
                                     'Aw': best.get('Aw')}, ''),
              'grade': str(gr_use if gr_use is not None else ''),
              'elpd': elpd_use,
              # 必须和 BMDRT_K* 对照条目同口径：以前这里漏了 unconverged，
              # 于是 bmdrt 原生选的 K 无论 grade 多少都显示"采纳"，而其它
              # K 一旦 grade=0 就标"未收敛对照（不引用）"——0005mA 上就是
              # 最差的 K2（R̂=1.669/ESS=5）被采纳、较好的 K3（R̂=1.031）
              # 被标不引用，判定完全反了。
              'unconverged': int(gr_use or 0) == 0,
              # 采样诊断：既用于“都不可信”档内按健康度排序，也让 verdict
              # 能报出具体越线项（以前只说“未收敛”，用户不知道差多少）。
              'rhat_max': best.get('rhat_max'),
              'bulk_min': best.get('bulk_min'),
              'tail_min': best.get('tail_min'),
              'divergences': best.get('ndiv'),
              'n_draw': best.get('n_draw'),
              'sigma_mode': str(best.get('likelihood') or sig_mode),
              'ls_k_hint': k_hint,
              'k_forced': bool(k_force is not None),
              'auto_mechanism': str(mech)[:300]}
    name = f"BMDRT_AUTO_K{k_use}"
    fits = {name: dict(model=name, params=params, p=None,
                       rmse=_rmse(zpost, z), bic=None,
                       k=int(k_use), zmodel=zpost,
                       zmodel_plot=zpost_plot)}
    fits[name]['rwp'], fits[name]['rwp_w'], fits[name]['acf'] = _resid_quality(zpost, z)

    # 多输出：这次扫过的其他 K 也各给一条后验中位曲线。
    # 以前 grade=0（R̂/ESS 未过）的候选直接不给曲线，结果 V 族常常只剩
    # 采纳那一条，用户没法横向比较 K 值。现在**也生成曲线**，但在 verdict
    # 与 reason 里明确标"未收敛对照、不引用、不参与胜出"——可信度问题用
    # 标注解决，而不是把曲线藏起来。
    dropped = []
    for c in cands:
        k = int(c.get('K') or 0)
        if not k or k == k_use:
            continue
        try:
            zc = _post_curve(c['s'])
            zc_plot = _post_curve(c['s'], f_plot)
        except Exception:
            dropped.append(f"K{k}(后验曲线计算失败)")
            continue
        nm = f'BMDRT_K{k}'
        zp = zc
        fits[nm] = dict(model=nm, p=None, rmse=_rmse(zp, z), bic=None,
                        k=int(c.get('K') or k), zmodel=zp, zmodel_plot=zc_plot,
                        params={'K': k, 'include_L': include_L,
                                'include_L_source': 'detect_L',
                                'selection_status': (
                                    str(c.get('status') or '')
                                    # 内核只给 select_k 的 best 写 status，候选条目
                                    # 是 None → 落成空串，前端“状态”列空白。
                                    # 按 grade 补一个同义值，不新增语义。
                                    or {2: 'converged', 1: 'degraded'}
                                    .get(int(c.get('grade') or 0), 'rejected')),
                                'grade': str(c.get('grade') if c.get('grade') is not None else ''),
                                'elpd': c.get('elpd'),
                                'elpd_diff': c.get('elpd_diff'),
                                # bm_real.compare_models() 用 az.compare 做的
                                # 配对比较结果：rank/dse/weight。以前只透传 elpd，
                                # 面板按绝对值排，和原生"逐点差配对比较"口径不一致。
                                'cmp_rank': c.get('rank'),
                                'dse': c.get('dse'),
                                'cmp_weight': c.get('weight'),
                                'compared': c.get('comparison_performed'),
                                'selection_tier': c.get('selection_tier'),
                                'candidate': True,
                                'unconverged': int(c.get('grade') or 0) == 0,
                                # 与 k_use 条目同口径的采样诊断
                                'rhat_max': c.get('rhat_max'),
                                'bulk_min': c.get('bulk_min'),
                                'tail_min': c.get('tail_min'),
                                'divergences': c.get('ndiv'),
                                'n_draw': c.get('n_draw')})
        fits[nm]['rwp'], fits[nm]['rwp_w'], fits[nm]['acf'] = _resid_quality(zp, z)

    # delta 的基准：全局最好 elpd（az.compare rank=1 那个）。
    # 上一轮改排序时误删了这个定义，导致 bmdrt 拟合报
    # "name 'top' is not defined" —— 补回来。
    # LOO 不可用时内核记 elpd=None（不编造 -1e18），这里必须先滤掉 None，
    # 否则 max(None, ...) 直接 TypeError 把整条谱报废。
    els = [fd['params'].get('elpd') for fd in fits.values()]
    top = max([e for e in els if e is not None], default=None)
    # 排序严格对齐 bm_real.select_k() 的三层口径（不是单一排序键）：
    #   ① 采样分级分池：strict(grade 2) 先于 usable(grade 1)，grade 0 最后
    #   ② 池内按 compare_models() 的 cmp_rank（az.compare 配对比较名次）；
    #      LOO 不可用 / 未参与比较的排最后
    #   ③ 简约优先：只对"更小 K 且 comparison_performed 且
    #      |elpd_diff| < max(2, dse)"的候选生效，按 K 升序
    # 注意：同档判定必须用**配对的 elpd_diff**（以全局最优为基准），
    # 不能拿 |elpd − top| 绝对值差代替——两者口径不同，dse 是逐点差的标准误。
    best_k = None
    for fd in fits.values():
        p = fd['params']
        ti = p.get('selection_tier')
        if (not p.get('unconverged') and p.get('cmp_rank') is not None
                and (ti is None or int(ti) == 2)):   # 基准只在严格池里取
            k = int(fd.get('k') or 0)
            if best_k is None or k < best_k:
                best_k = k
    # 原生 select_k 选出的 best 可能就是简约优先后的小 K；这里用 cmp_rank=1
    # 对应的模型作为"全局最优"基准（az.compare 的 rank 1 即最好）
    top_rank1 = next((fd for fd in fits.values()
                      if fd['params'].get('cmp_rank') == 1), None)
    top_k = int((top_rank1 or {}).get('k') or best_k or 0)

    def _deficit(p):
        ed = p.get('elpd_diff')
        return abs(float(ed)) if ed is not None and np.isfinite(ed) else np.inf

    def _samp_health(p):
        """采样健康度，越小越好；只用于“都不可信”档内的排序。

        grade=0 意味着后验不可靠，而 elpd / dse 正是从这份后验算出来的
        （PSIS-LOO 依赖样本）。此时再按 elpd 排就是把不可信的量的输出
        当成可信的输入——0005mA 上最差的 K2（R̂=1.669/ESS=5）因此置顶。
        这里改成看 R̂ 偏离、ESS 缺口、div 占比三项，量纲归一到同一量级。
        """
        def _f(x):
            try:
                x = float(x)
                return x if np.isfinite(x) else None
            except (TypeError, ValueError):
                return None
        r, b, t = _f(p.get('rhat_max')), _f(p.get('bulk_min')), _f(p.get('tail_min'))
        d, nd = _f(p.get('divergences')), _f(p.get('n_draw'))
        pen = 0.0
        if r is not None:
            pen += max(0.0, r - 1.0) * 100.0          # R̂ 1.669 → 66.9
        if b is not None:
            pen += 400.0 / max(b, 1.0)                # ESS 5 → 80
        if t is not None:
            pen += 400.0 / max(t, 1.0)                # ESS 38 → 10.5
        if d is not None and nd:
            pen += 100.0 * d / nd                     # div 占比
        return pen

    # _samp_brief 在模块级定义（merge 路径也用它），此处直接引用。

    def _cmp_key(kv):
        nm, fd = kv
        p = fd['params']
        tier = p.get('selection_tier')
        grade0 = (bool(p.get('unconverged'))
                  or str(p.get('selection_status') or '') == 'rejected'
                  or (tier is not None and int(tier) == 0))
        rk = p.get('cmp_rank')
        # 简约优先：只在**同一采样档内**、更小 K、参与过比较、
        # |elpd_diff| < max(2,dse) 时把小 K 提前。跨档（严格 vs 可用）不比较。
        ti = int(tier) if tier is not None else 2
        simple = (ti == 2 and int(fd.get('k') or 0) < top_k
                  and bool(p.get('compared'))
                  and p.get('dse') is not None
                  and _deficit(p) < max(2.0, float(p['dse'])))
        # 不可信档（grade0）内先按采样健康度排，可信档内该键恒为 0，
        # 排序仍完全由 tier / cmp_rank / 简约规则决定——不改变合格候选的名次。
        health = _samp_health(p) if grade0 else 0.0
        return (grade0, health, ti,
                rk is None,
                0 if simple else 1,
                int(fd.get('k') or 0) if simple else 0,
                int(rk) if rk is not None else 10 ** 6,
                -(p.get('elpd') if p.get('elpd') is not None else -1e18))
    ordered = sorted(fits.items(), key=_cmp_key)
    # V 族候选保留：原来 1.5 倍 + 最多 3 条，常常只剩 K2 一条——
    # 用户看到"判到 V 族却没几条 V 曲线"，无法横向比较 K 值。
    # 放宽到 3 倍 Rwp_w、最多 5 条（V 支本来最多 K1–K4，不会再多）。
    best_rwp = min([v.get('rwp_w', np.inf) for v in fits.values()],
                   default=np.inf)
    keep = []
    for nm, fd in ordered:
        if nm == name:
            keep.append(nm)
            continue
        rwp = fd.get('rwp_w', np.nan)
        # 未收敛对照不受 Rwp 门槛拦（它本来就不参与胜出，留作横向比较）
        if (not fd['params'].get('unconverged') and np.isfinite(rwp)
                and rwp > max(best_rwp*3.0, best_rwp+0.6)):
            continue
        keep.append(nm)
        if len(keep) >= 5:
            break
    keep = list(dict.fromkeys([name] + keep))[:6]

    def _verdict_of(nm, p):
        """候选表标签（委托模块级 _row_verdict，与 merge 路径同口径）。"""
        return _row_verdict(nm, p, name)

    ranking = []
    for nm in keep:
        fd = fits[nm]
        e = fd['params'].get('elpd')
        ranking.append(dict(model=nm, metric='ELPD',
                            value=(round(e, 1) if e is not None else None),
                            delta=(round(e-top, 1)
                                   if (e is not None and top is not None) else None),
                            k=fd.get('k'),
                            rmse=round(fd['rmse'], 5),
                            rwp=(round(float(fd['rwp']), 3)
                                 if np.isfinite(fd.get('rwp', np.nan)) else None),
                            acf=(round(float(fd['acf']), 3)
                                 if np.isfinite(fd.get('acf', np.nan)) else None),
                            alarm=_acf_note(fd.get('acf')),
                            verdict=_verdict_of(nm, fd['params']),
                            **_rank_diag(fd)))
    note = 'bmdrt 全自动（K 扫描 + W/扩散门 + detect_L，选 K/门禁与 bmdrt 原版一致）'
    if sig_mode == 'modulus':
        note += ('；噪声口径=逐点固定 2%·|Z|（bm_real perpoint，σ 不采样；'
                 '与自由 σ 的 ELPD/rms/acf 不可直接比）')
    else:
        note += '；噪声口径=自由 σ（bmdrt 原版）'
    if len(ranking) > 1:
        note += f'；保留 {len(ranking)} 个 K 候选（按 ELPD 排序）'
    if dropped:
        note += '；剔除无曲线候选：' + '、'.join(dropped)
    note += note_extra
    if route_note:
        note += '；' + route_note
    dec = dict(chosen=name, reason=note, winner=name, dbic=None,
               ranking=ranking, keep=keep,
               family_route=(route or ('V only' if not na_models else 'both')))
    out = dict(f=f, fplot=f_plot, z=z, fits=fits, dec=dec, chosen=name,
               Rs_hf=float(np.median(z.real[-3:])),
               Rpol=float(z.real[0]-np.median(z.real[-3:])),
               f_peak=float(f[np.argmax(-z.imag)]))
    if na_models:
        out = _merge_bmdrt_families(out, f, z, na_models, cfg)
    return out
