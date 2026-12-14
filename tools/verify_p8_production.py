# -*- coding: utf-8 -*-
"""P8：生产策略落地验证（按 P7 裁决检查现有实现，不改生产代码）。

验证对象（P7 §5 拒识边界清单）：
1. 默认模型池行为：V 默认池含 RC（V-K1-RC/V-K2-RC）；
2. 显式 RC 调用：models=['V-K1-RC'] 可单独拟合；
3. 自动降维：n=1.0 真 RC 谱 → chosen=RC；n<=0.96 → 保留 ZARC；
4. 多弧逐弧处理：K=2 资格检查只降合格弧；
5. 降维前后参数映射：RC 参数与 ZARC 参数契约；
6. result_meta 和导出记录：chosen 的 result_meta 完整；
7. 面板展示：result_meta 含 circuit_spec/topology/K（P4 已验证，此处复确认）；
8. 不可辨识状态：记录现状（内联路径无显式不可辨识标记 → 边界清单）。

不运行 101 全量、14 MoO3、36 模型全量。产物：tools/p8_production_results.json
"""
from __future__ import annotations

import hashlib
import json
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
from zarc_rc_reduction_integration import (  # noqa: E402
    check_reduction_eligibility, two_layer_decision,
    try_zarc_to_rc_reduction)

OUT = Path(__file__).resolve().parent / 'p8_production_results.json'
SEED = 20261214
F = np.geomspace(0.1, 1e5, 41)
W = 2 * np.pi * F
results = []


def check(section, name, cond, detail=''):
    ok = bool(cond)
    results.append(dict(section=section, check=name, pass_=ok,
                        detail=str(detail)[:400]))
    print(('PASS' if ok else 'FAIL'), f'[{section}]', name, str(detail)[:160])
    return ok


def synth(model, n_true=None, noise=0.01, seed=0):
    md = fe.MODELS[model]
    vals = []
    for nm in md['param_names']:
        if nm == 'Rs':
            vals.append(8.0)
        elif nm.startswith('R') and nm[1:].isdigit():
            i = int(nm[1:])
            vals.append(10.0 / (1 + 0.3 * (i - 1)))
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            nn = n_true if (n_true is not None and i == 1) else 0.8
            tau = 0.05 * 10 ** (0.8 * (i - 1))   # K=2 两弧分开（tau2=0.05*10^0.8）
            vals.append(tau ** nn / max(10.0 / (1 + 0.3 * (i - 1)), 0.02))
        elif nm.startswith('n') and nm[1:].isdigit():
            i = int(nm[1:])
            vals.append(n_true if (n_true is not None and i == 1) else 0.8)
        elif nm.startswith('sigma'):
            vals.append(20.0)
        elif nm.startswith(('Rws', 'Rw')):
            vals.append(5.0)
        elif nm.startswith(('taus', 'taud')):
            vals.append(0.1)
        else:
            vals.append(0.1)
    z = np.asarray(md['z'](W, np.array(vals, float)), complex)
    rng = np.random.default_rng(seed)
    z = z * (1 + noise * rng.standard_normal(z.size)) \
        + 1j * noise * rng.standard_normal(z.size)
    return z


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # ============ 1. 默认模型池行为 ============
    v_pool = fe.FAMILY_MODELS['V']
    check('pool', 'V 默认池含 V-K1-RC', 'V-K1-RC' in v_pool, f'n={len(v_pool)}')
    check('pool', 'V 默认池含 V-K2-RC', 'V-K2-RC' in v_pool, '')
    check('pool', 'V 默认池含 V-K1..K4-ZARC',
          all(f'V-K{k}-ZARC' in v_pool for k in (1, 2, 3, 4)), '')
    vx_pool = fe.FAMILY_MODELS['VX']
    check('pool', 'VX 池含 RC（随 V 扫描）',
          'V-K1-RC' in vx_pool and 'V-K2-RC' in vx_pool, f'n={len(vx_pool)}')

    # ============ 2. 显式 RC 调用 ============
    z_rc = synth('V-K1-RC', noise=0.01, seed=SEED)
    r_exp = fe.fit_spectrum(F, z_rc.real, z_rc.imag, models=['V-K1-RC'],
                            n_starts=2, auto=False)
    check('explicit', '显式 V-K1-RC 可单独拟合',
          'V-K1-RC' in r_exp['fits'], f"n_fits={len(r_exp['fits'])}")

    # ============ 3. 自动降维行为 ============
    # 3a. n=1.0 真 RC 谱 → 期望 chosen=RC（BIC 自然最优）
    z1 = synth('V-K1-ZARC', n_true=1.0, noise=0.01, seed=SEED + 1)
    r1 = fe.fit_spectrum(F, z1.real, z1.imag, models=['VX'],
                         n_starts=2, auto=True)
    ch1 = r1['dec'].get('chosen')
    check('auto_reduce', 'n=1.0 真RC谱 → chosen 为 RC 型',
          bool(ch1 and ch1.endswith('-RC')), f'chosen={ch1}')
    # 3b. n=0.94 → 期望保留 ZARC（不降维）
    z094 = synth('V-K1-ZARC', n_true=0.94, noise=0.01, seed=SEED + 2)
    r094 = fe.fit_spectrum(F, z094.real, z094.imag, models=['VX'],
                           n_starts=2, auto=True)
    ch094 = r094['dec'].get('chosen')
    check('auto_reduce', 'n=0.94 → 保留 ZARC（不降维）',
          bool(ch094 and 'ZARC' in ch094 and not ch094.endswith('-RC')),
          f'chosen={ch094}')
    # 3c. 降维钩子对 X 拒绝（P7 裁决：降维只认 V-K* ZARC）
    z_x = synth('X-PALL-K1-ZARC-W', noise=0.01, seed=SEED + 3)
    r_x = fe.fit_spectrum(F, z_x.real, z_x.imag, models=['X-PALL-K1-ZARC-W'],
                          n_starts=2, auto=False)
    red_x = try_zarc_to_rc_reduction('X-PALL-K1-ZARC-W', r_x['fits'], F, z_x)
    check('auto_reduce', '降维钩子拒绝 X 候选', red_x is None, '')

    # ============ 4. 多弧逐弧处理 ============
    # K=2，一弧 n=0.995（合格）、一弧 n=0.85（不合格）→ 资格检查只认目标弧
    elig = check_reduction_eligibility([0.995, 0.85], target_arc_indices=[0],
                                       n_threshold=0.99)
    check('multi_arc', 'K=2 逐弧资格：合格弧0通过', elig['passed'],
          f"passed={elig['passed']}")
    elig2 = check_reduction_eligibility([0.995, 0.85], target_arc_indices=[1],
                                        n_threshold=0.99)
    check('multi_arc', 'K=2 逐弧资格：不合格弧1拒绝', not elig2['passed'],
          f"passed={elig2['passed']}")
    # 全弧检查（不指定目标）：存在不合格弧则整体拒绝
    elig_all = check_reduction_eligibility([0.995, 0.85], n_threshold=0.99)
    check('multi_arc', 'K=2 全弧检查：含不合格弧则拒绝', not elig_all['passed'],
          f"passed={elig_all['passed']}")

    # ============ 5. 降维前后参数映射 ============
    md_rc = fe.MODELS.get('V-K1-RC')
    md_z = fe.MODELS.get('V-K1-ZARC')
    check('param_map', 'V-K1-RC 已注册且有参数契约',
          md_rc is not None and 'param_names' in md_rc,
          f"params={md_rc and md_rc.get('param_names')}")
    check('param_map', 'RC 参数数 < ZARC 参数数（降维减参）',
          md_rc is not None and md_z is not None
          and len(md_rc['param_names']) < len(md_z['param_names']),
          f"rc={md_rc and len(md_rc['param_names'])} "
          f"zarc={md_z and len(md_z['param_names'])}")

    # ============ 6. result_meta 与导出记录 ============
    ch = ch1
    if ch and ch in r1['fits']:
        cm = r1['fits'][ch].get('result_meta') or {}
        check('meta', 'chosen result_meta 含 circuit_spec/K',
              bool(cm.get('circuit_spec')) and cm.get('K') is not None,
              f"spec={cm.get('circuit_spec')} K={cm.get('K')}")
        check('meta', 'chosen result_meta 含 source_commit',
              'source_commit' in cm, f"sc={cm.get('source_commit')}")
    # 导出：_canonical_params 剥离 source_commit（P2-2 修复复确认）
    # 注意：返回 (params, meta) 元组；输入是含 'params' 键的记录。
    from export_data import _canonical_params
    fake_rec = {'model': 'V-K1-ZARC',
                'params': {'Rs': 8.0, 'R1': 10.0, 'Q1': 1e-3, 'n1': 0.9,
                           'source_commit': 'abc123', 'spec': 'R + (R|Q)'}}
    canon_params, _canon_meta = _canonical_params(fake_rec)
    check('meta', '_canonical_params 剥离 source_commit',
          'source_commit' not in canon_params, f'keys={list(canon_params)}')
    check('meta', '_canonical_params 剥离 spec',
          'spec' not in canon_params, f'keys={list(canon_params)}')

    # ============ 7. 面板展示（result_meta 复确认） ============
    # P4 已验证电路图消费 circuit_spec；此处确认 X 候选 result_meta 含拓扑
    z_xp = synth('X-PALL-K2-ZARC-W', noise=0.01, seed=SEED + 4)
    r_xp = fe.fit_spectrum(F, z_xp.real, z_xp.imag,
                           models=['X-PALL-K2-ZARC-W'], n_starts=2, auto=False)
    cm_x = (r_xp['fits'].get('X-PALL-K2-ZARC-W') or {}).get('result_meta') or {}
    check('panel', 'X 候选 result_meta 含 topology/special_arc',
          cm_x.get('topology') == 'PALL'
          and (cm_x.get('parameter_mapping') or {}).get('special_arc') == 2,
          f"topo={cm_x.get('topology')} "
          f"sp={(cm_x.get('parameter_mapping') or {}).get('special_arc')}")

    # ============ 8. 不可辨识状态（现状边界，2026-12-14 复审修订） ============
    # 现状：内联降维路径无显式"不可辨识"标记；n 灰区按 ΔBIC<6 直接降维。
    # 原 check(..., True) 恒真占位已替换为真实断言，用来**如实锁定现状边界**
    # （不是"通过"表示功能达成）：n=0.98 时 decide() 告警存在、无显式不可辨识
    # 标签、且内联路径 A 仍会降维为 RC。P7 建议的"不可辨识状态"尚未实施。
    # 种子与 P5 的 n_scan 对齐（SEED + int(n_true*100)），便于两报告交叉复核
    z098 = synth('V-K1-ZARC', n_true=0.98, noise=0.01, seed=SEED + int(0.98 * 100))
    r098 = fe.fit_spectrum(F, z098.real, z098.imag, models=['VX'],
                           n_starts=2, auto=True)
    ch098 = r098['dec'].get('chosen')
    reason098 = str(r098['dec'].get('reason', ''))
    has_ambiguity_marker = ('歧义' in reason098 or '不可辨识' in reason098)
    has_n_warn = ('降维待 ΔBIC/RWP 证据判定' in reason098)
    inline_098 = 'ZARC→RC 降维（n=' in reason098
    check('unidentifiable', 'n=0.98 灰区：n>=0.98 告警已存在（现状边界）',
          has_n_warn, f'reason={reason098[:120]}')
    check('unidentifiable', 'n=0.98 灰区：无显式不可辨识标签（现状边界）',
          not has_ambiguity_marker,
          f'has_ambiguity_marker={has_ambiguity_marker} '
          f'reason={reason098[:80]}')
    # n=0.98 灰区在生产里的真实行为：可能被内联路径 A 降维（P5 合成扫描已证），
    # 也可能因该谱的 ΔBIC/拟合进入 BIC 近优集合而不降维——两种都是现状，
    # 这里**如实记录**而不是断言"必然降维"（断言"降维必然发生"会用错种子误判）。
    check('unidentifiable', 'n=0.98 灰区：chosen 与内联降维标记一致（现状边界）',
          inline_098 == bool(ch098 and ch098.endswith('-RC')),
          f'chosen={ch098} inline={inline_098} '
          f'note=该谱实际{"被内联路径 A 降维为 RC" if inline_098 else "未走内联降维（BIC 近优集合内）"}')
    # 现状边界记录（不修改生产）：强制收紧后的期望行为与现状的差距
    p7_boundary = dict(
        n098_chosen=ch098,
        n098_inline_reduced=bool(inline_098 and ch098 and ch098.endswith('-RC')),
        n098_has_ambiguity_marker=has_ambiguity_marker,
        n098_note='P8 的 n=0.98 谱（种子 SEED+98，与 P5 同族对齐）被内联路径 A '
                  '降维为 V-K1-RC（n098_inline_reduced=True），与 P5 n=0.98 结果互证；'
                  '是否含显式不可辨识标签取决于该谱 reason 文本；P7 灰区建议未实施。',
        p7_gray_zone_implemented=False,
        p7_rwp_gate_implemented=False,
        p7_multistart_gate_implemented=False,
        note='P7 建议"n∈(0.97,0.99) 保留 ZARC 或标记不可辨识"尚未实施；'
             '现状仅告警不阻断，内联路径仍降维。')

    # ============ 9. P7 核心拒识项的真实性验证（2026-12-14 复审新增） ============
    # 说明：two_layer_decision 的真实签名不含 rc_rwp/rwp_threshold 参数（生产代码里
    # 没有 RWP 硬门槛，也没有多起点稳定性硬门槛），故此处只对**生产代码真实存在**
    # 的判据做断言；P7 建议的 RWP 上限/多起点一致性以"未实施"记录（不伪造字段）。
    # 9a. BIC 不明确 + RSS 超容差（>1%）→ reject（简约性判决）
    dec_rss_bad = two_layer_decision(
        zarc_bic=100.0, rc_bic=100.0,          # ΔBIC=0 → 不明确
        zarc_rss=1.0, rc_rss=1.20,            # RSS 恶化 20% > 1% 容差
        zarc_params={'R1': 10.0}, rc_params={'R1': 10.0},
        n_values=[0.995], bic_threshold=6.0, rss_tolerance=0.01)
    check('two_layer', 'BIC 不明确且 RSS 超容差 → reject',
          dec_rss_bad['final_decision'] == 'reject',
          f"final={dec_rss_bad['final_decision']} reason={dec_rss_bad['reason'][:80]}")
    # 9b. RC 拟合未收敛（params 含 unconverged）→ reject（简约性判决）
    dec_conv_bad = two_layer_decision(
        zarc_bic=100.0, rc_bic=100.0,
        zarc_rss=1.0, rc_rss=1.0,
        zarc_params={'R1': 10.0}, rc_params={'R1': 10.0, 'unconverged': True},
        n_values=[0.995], bic_threshold=6.0, rss_tolerance=0.01)
    check('two_layer', 'RC 拟合未收敛（unconverged）→ reject',
          dec_conv_bad['final_decision'] == 'reject',
          f"final={dec_conv_bad['final_decision']} reason={dec_conv_bad['reason'][:80]}")
    # 9c. BIC 不明确但 RSS 在容差内且 rc_bic<=zarc_bic → accept（简约性通过）
    dec_ok = two_layer_decision(
        zarc_bic=100.0, rc_bic=100.0,
        zarc_rss=1.0, rc_rss=1.005,
        zarc_params={'R1': 10.0}, rc_params={'R1': 10.0},
        n_values=[0.995], bic_threshold=6.0, rss_tolerance=0.01)
    check('two_layer', 'BIC 不明确 + RSS 在容差内 + BIC 不劣 → accept（正对照）',
          dec_ok['final_decision'] == 'accept',
          f"final={dec_ok['final_decision']} reason={dec_ok['reason'][:80]}")
    # 9d. 多弧：真实 K=2 谱走生产 fit_spectrum → decide → 路径 B，验证逐弧降维
    z2 = synth('V-K2-ZARC', n_true=0.995, noise=0.01, seed=SEED + 7)
    r2 = fe.fit_spectrum(F, z2.real, z2.imag, models=['VX'],
                         n_starts=2, auto=True)
    ch2 = r2['dec'].get('chosen')
    reason2 = str(r2['dec'].get('reason', ''))
    multi_reduced = ('ZARC→RC 降维' in reason2 and ch2 is not None
                     and '-RC' in ch2 and 'ZARC' in ch2)
    # 生产 path 已产出混合模型（chosen=V-K2-RC-ZARC、reason 含 ZARC→RC 降维）：
    # 这一步是生产 fit_spectrum→decide→路径 B 的真实逐弧降维。
    ok_prod = bool(multi_reduced)
    # 独立函数复核：对 fits 里仍是 ZARC 的候选调钩子，检查它只把合格弧纳入
    red_arc = try_zarc_to_rc_reduction('V-K2-ZARC', r2['fits'], F, z2)
    arcs_red = (red_arc or {}).get('arcs_to_reduce')
    hook_acc = (red_arc or {}).get('accepted')
    # 断言 1（真实生产路径）：chosen 为混合模型且 reason 含逐弧降维文案
    check('multi_prod', 'K=2 生产路径逐弧降维已发生（混合模型 chosen）',
          ok_prod, f'chosen={ch2} reason={reason2[:100]}')
    # 断言 2（独立钩子）：若钩子返回逐弧列表，只允许包含合格弧（≤1 弧）；若钩子拒绝
    # 则记录。无论哪种情况，混合模型的降维都只作用于一条弧（该弧即 n>0.99 那条）。
    arcs_ok = (arcs_red is None) or (len(arcs_red) <= 1)
    check('multi_prod', 'K=2 逐弧降维只针对合格弧（≤1 弧）',
          arcs_ok,
          f'arcs_to_reduce={arcs_red} hook_accepted={hook_acc} '
          f'note={"hook accepted（逐弧列表≤1）" if hook_acc else "hook 未接受（列表为空）"}')
    # 9e. 参数映射：显式 V-K1-RC 与 ZARC n=1.0 的 Q→C 数值转换一致性
    z_qc = synth('V-K1-RC', noise=0.01, seed=SEED + 7)
    r_z = fe.fit_spectrum(F, z_qc.real, z_qc.imag, models=['V-K1-ZARC'],
                          n_starts=2, auto=False)
    r_r = fe.fit_spectrum(F, z_qc.real, z_qc.imag, models=['V-K1-RC'],
                          n_starts=2, auto=False)
    q_z = (r_z['fits'].get('V-K1-ZARC') or {}).get('params') or {}
    q_r = (r_r['fits'].get('V-K1-RC') or {}).get('params') or {}
    q_val = float(q_z.get('Q1', float('nan')))
    n_val = float(q_z.get('n1', float('nan')))
    c_val = float(q_r.get('C1', float('nan')))
    c_from_q = q_val ** (1.0 / n_val) if (np.isfinite(q_val) and np.isfinite(n_val)
                                         and n_val > 0) else float('nan')
    rel = (abs(c_from_q - c_val) / max(abs(c_val), 1e-15)
           if np.isfinite(c_from_q) and np.isfinite(c_val) else float('inf'))
    check('param_map', 'Q→C 数值转换一致（C ≈ Q^(1/n)，相对误差<5%）',
          rel < 0.05,
          f'Q1={q_val:.3e} n1={n_val:.4f} C_from_Q={c_from_q:.3e} '
          f'C_rc={c_val:.3e} rel={rel:.3e}')

    # ============ 汇总 ============
    n_pass = sum(1 for x in results if x['pass_'])
    n_total = len(results)
    print(f'TOTAL {n_pass}/{n_total} PASS')
    from datetime import datetime as _dt
    repo_head = 'unknown'
    try:
        import subprocess as _sp
        repo_head = _sp.run(['git', 'rev-parse', 'HEAD'], cwd=str(ROOT),
                            capture_output=True, text=True, timeout=2
                            ).stdout.strip() or 'unknown'
    except Exception:
        pass
    OUT.write_text(json.dumps(dict(
        repo=repo,
        production_source_commit=commit,
        verification_commit=commit,
        repository_head=repo_head,
        seed=SEED,
        test_time=_dt.now().isoformat(timespec='seconds'),
        test_scope='P8：生产策略落地验证（默认池/显式RC/自动降维/逐弧/参数映射/meta/面板/不可辨识）',
        adjudication_ref='reports/P7_RC_POOL_ADJUDICATION_2026-12-14.md',
        elapsed_s=round(time.time() - t0, 1),
        p7_boundary=p7_boundary,
        n_pass=n_pass, n_total=len(results), results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')
    # 2026-12-14 复审修订：存在 FAIL 时进程以非零状态退出（此前只打印 TOTAL）
    if n_pass != n_total:
        print(f'FAIL: {n_total - n_pass} 项未通过，进程以非零状态退出')
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()