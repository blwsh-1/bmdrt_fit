# -*- coding: utf-8 -*-
"""P5：RC/ZARC 识别判据验证（不改冻结判据，只记录行为与边界）。

冻结的识别思路：先拟合 ZARC → 检查 n → 固定 n=1 重拟合 RC → 比较 BIC/RWP/
残差结构/参数稳定性；证据不足允许标记不可辨识。

本脚本验证两套降维阈值在生产决策路径中的实际作用：
  A. decide() 内联快速路径：n > 0.97 且 ΔBIC < 6
  B. two_layer_decision / try_zarc_to_rc_reduction：n > 0.99 + 三层判决

重点防止：
  - n=.98/.99 近理想 CPE 被误判为 RC
  - 真 RC 不能被合理降维
  - 多弧情况下错误地将所有弧都降维
  - 仅因 BIC 微小差异就做过度确定的判断

不修改任何生产阈值。产物：tools/p5_rc_zarc_results.json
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

OUT = Path(__file__).resolve().parent / 'p5_rc_zarc_results.json'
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


def synth_zarc(n_true, K=1, noise=0.01, seed=0):
    """生成 V-K*-ZARC 合成谱（真值 n=n_true）。"""
    model = f'V-K{K}-ZARC'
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
            tau = 0.05 * 10 ** (0.8 * (i - 1))
            nn = n_true if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1))
            vals.append(tau ** nn / max(10.0 / (1 + 0.3 * (i - 1)), 0.02))
        elif nm.startswith('n') and nm[1:].isdigit():
            i = int(nm[1:])
            vals.append(n_true if i == 1 else min(0.95, 0.80 + 0.03 * (i - 1)))
        else:
            vals.append(0.1)
    z = np.asarray(md['z'](W, np.array(vals, float)), complex)
    rng = np.random.default_rng(seed)
    z = z * (1 + noise * rng.standard_normal(z.size)) \
        + 1j * noise * rng.standard_normal(z.size)
    return z, np.array(vals, float), model


def fit_pair(z, K=1, n_starts=2):
    """拟合同 K 档的 ZARC 与 RC，返回 fits dict。"""
    zarc_name = f'V-K{K}-ZARC'
    rc_name = f'V-K{K}-RC' if K <= 2 else None
    models = [zarc_name] + ([rc_name] if rc_name else [])
    r = fe.fit_spectrum(F, z.real, z.imag, models=models,
                        n_starts=n_starts, auto=False)
    return r


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # ============ 1. 资格检查函数行为（纯函数级） ============
    # n 阈值 0.99：n=.98/.99 必须被拒绝，n=1.0 通过
    for n_val, expect_pass in [(0.94, False), (0.96, False), (0.97, False),
                               (0.98, False), (0.99, False), (0.995, True),
                               (1.0, True)]:
        elig = check_reduction_eligibility([n_val], n_threshold=0.99)
        check('eligibility', f'n={n_val} 资格检查（阈值0.99）',
              elig['passed'] == expect_pass,
              f"passed={elig['passed']} expect={expect_pass} reason={elig['reason'][:60]}")

    # 逐弧降维：多弧中只降合格弧
    elig_multi = check_reduction_eligibility([0.85, 0.995, 0.90],
                                             target_arc_indices=[1],
                                             n_threshold=0.99)
    check('eligibility', '逐弧降维：只检查目标弧（n=[0.85,0.995,0.90] 目标弧1）',
          elig_multi['passed'],
          f"passed={elig_multi['passed']} targets={elig_multi['target_arc_indices']}")
    elig_multi_bad = check_reduction_eligibility([0.85, 0.90, 0.995],
                                                 target_arc_indices=[1],
                                                 n_threshold=0.99)
    check('eligibility', '逐弧降维：目标弧不合格则拒绝',
          not elig_multi_bad['passed'],
          f"passed={elig_multi_bad['passed']}")

    # ============ 2. 三段式判决（two_layer_decision）边界 ============
    # ΔBIC < -6 强支持 RC；|ΔBIC|<6 不明确；ΔBIC > 6 支持 ZARC
    cases_bic = [
        ('ΔBIC=-10 强支持RC', -10.0, [0.995], 'accept'),
        ('ΔBIC=+10 支持ZARC', 10.0, [0.995], 'reject'),
        ('ΔBIC=0 不明确但资格通过', 0.0, [0.995], 'accept'),  # RSS/BIC 条件需满足
        ('ΔBIC=-10 但 n=0.98 资格拒绝', -10.0, [0.98], 'reject'),
    ]
    for name, dbic, ns, expect in cases_bic:
        dec = two_layer_decision(
            zarc_bic=100.0, rc_bic=100.0 + dbic,
            zarc_rss=1.0, rc_rss=1.0,   # RSS 相同 → 容差内
            zarc_params={'R1': 10.0}, rc_params={'R1': 10.0},
            n_values=ns, bic_threshold=6.0, rss_tolerance=0.01)
        check('decision', f'{name}',
              dec['final_decision'] == expect,
              f"final={dec['final_decision']} expect={expect} reason={dec['reason'][:70]}")

    # ============ 3. 真实合成谱：n 扫描下的降维行为（区分两条路径） ============
    # 路径 A：decide() 内联快速路径（n>0.97 且 ΔBIC<6）——reason 含"ZARC→RC 降维（n="
    # 路径 B：try_zarc_to_rc_reduction（n>0.99 三层判决）——accepted=True/False
    # 对每个 n_true，记录两条路径各自的判定，重点观察 n=.98/.99 边界。
    n_scan_rows = []
    for n_true in [0.94, 0.96, 0.97, 0.98, 0.99, 1.00]:
        z, p_true, model = synth_zarc(n_true, K=1, noise=0.01,
                                      seed=SEED + int(n_true * 100))
        # auto=False 拿 fits，用于手动判断内联条件与降维钩子
        r0 = fe.fit_spectrum(F, z.real, z.imag, models=['VX'],
                             n_starts=2, auto=False)
        fits0 = r0['fits']
        q_z = fits0.get('V-K1-ZARC', {})
        q_rc = fits0.get('V-K1-RC', {})
        n_fit = (q_z.get('params') or {}).get('n1')
        dbic = (q_rc.get('bic', np.nan) - q_z.get('bic', np.nan)
                if q_z and q_rc else np.nan)
        # 路径 A 内联条件：n>0.97 且 ΔBIC<6
        inline_a = bool(n_fit is not None and n_fit > 0.97
                        and np.isfinite(dbic) and dbic < 6)
        # 路径 B 降维钩子
        red = try_zarc_to_rc_reduction('V-K1-ZARC', fits0, F, z)
        path_b = red.get('accepted') if red else None
        # auto=True 最终决策
        r = fe.fit_spectrum(F, z.real, z.imag, models=['VX'],
                            n_starts=2, auto=True)
        dec = r['dec']
        ch = dec.get('chosen')
        reason = str(dec.get('reason', ''))
        # 判定最终降维由哪条路径触发
        inline_trigger = 'ZARC→RC 降维（n=' in reason  # 内联路径的 reason 特征
        reduced_final = bool(ch and ch.endswith('-RC'))
        fitted_n = None
        q_ch = r['fits'].get(ch) or {}
        pp_ch = q_ch.get('params') or {}
        if 'n1' in pp_ch:
            fitted_n = float(pp_ch['n1'])
        n_scan_rows.append(dict(
            n_true=n_true, chosen=ch, fitted_n=fitted_n,
            n_fitted_zarc=(float(n_fit) if n_fit is not None else None),
            dbic_rc_minus_zarc=(round(float(dbic), 3) if np.isfinite(dbic) else None),
            inline_condition_A=inline_a, reduction_hook_B_accepted=path_b,
            inline_path_triggered=inline_trigger, reduced_final=reduced_final,
            reason=reason[:120], winner=dec.get('winner')))
        print(f'  n_true={n_true:.2f} fitted_n={n_fit} ΔBIC={dbic} '
              f'inlineA={inline_a} hookB={path_b} final={ch} '
              f'inline_trigger={inline_trigger}')

    # 边界断言（2026-12-14 复审修订：原为 3 条 check(..., True) 恒真占位，现改为
    # 真实断言 + 单独的行为记录字段。断言表达"现状生产判据的已知边界"，不修改判据）：
    #   - n=0.98/0.99：内联路径 A 会降维为 RC（inline_path_triggered=True 且 chosen 为 RC）
    #     —— 这是冻结判据的既有行为（P7 记录的边界），不是"预期正确"，断言其真实发生；
    #   - 路径 B（n>0.99 三层）对 n<=0.99 不进入（hookB is None）；
    #   - 真 RC（n=1.0）：RC 为 BIC 自然最优，非内联降维触发（inline_path_triggered=False）。
    for row in n_scan_rows:
        if row['n_true'] in (0.98, 0.99):
            expected_inline = bool(row['inline_path_triggered']
                                   and row['chosen'] == 'V-K1-RC')
            check('scan', f"n_true={row['n_true']} 内联路径 A 降维发生（已知边界）",
                  expected_inline,
                  f"chosen={row['chosen']} inlineA={row['inline_condition_A']} "
                  f"hookB={row['reduction_hook_B_accepted']} "
                  f"inline_trigger={row['inline_path_triggered']} "
                  f"fitted_n={row['n_fitted_zarc']} ΔBIC={row['dbic_rc_minus_zarc']}")
            check('scan', f"n_true={row['n_true']} 路径 B 不进入（初筛 n>0.99）",
                  row['reduction_hook_B_accepted'] is None,
                  f"hookB={row['reduction_hook_B_accepted']}")

    # 真 RC（n=1.0）：RC 是 BIC 自然最优，不是内联降维
    rc_row = next((r for r in n_scan_rows if r['n_true'] == 1.00), None)
    if rc_row:
        check('scan', '真RC（n=1.0）为 BIC 自然最优（非内联降维）',
              rc_row['chosen'] == 'V-K1-RC'
              and rc_row['inline_path_triggered'] is False,
              f"chosen={rc_row['chosen']} inline_trigger={rc_row['inline_path_triggered']} "
              f"hookB={rc_row['reduction_hook_B_accepted']} "
              f"reason={rc_row['reason'][:60]}")

    # ============ 4. 多弧情况：不得错误地将所有弧都降维 ============
    # K=2，一弧 n=0.995（可降），一弧 n=0.85（不可降）
    z2, p2, m2 = synth_zarc(0.995, K=2, noise=0.01, seed=SEED + 7)
    # 手动把第二弧 n 设为 0.85（synth 默认第二弧 n=0.83，已低于阈值）
    r2 = fe.fit_spectrum(F, z2.real, z2.imag, models=['VX'],
                         n_starts=2, auto=True)
    dec2 = r2['dec']
    ch2 = dec2.get('chosen')
    # 2026-12-14 复审修订：原来在 auto=True 之后再对 chosen 调一次钩子——此时 chosen
    # 已是混合模型（V-K2-RC-ZARC），Phase 0 因名字不含 'ZARC' 返回 None，被误记为
    # "钩子未接受"。现改为：
    #   (a) 从生产 reason 判定逐弧降维是否发生（reason 含 'ZARC→RC 降维' 且 chosen 为混合模型）；
    #   (b) 对"纯 ZARC chosen"的 fits 单独调钩子，断言 arcs_to_reduce 只含合格弧。
    multi_reason = str(dec2.get('reason', ''))
    multi_reduced = ('ZARC→RC 降维' in multi_reason
                     and ch2 is not None and '-RC' in ch2 and 'ZARC' in ch2)
    # 对纯 ZARC 候选（V-K2-ZARC）在 fits 中单独做钩子级逐弧判定
    red2 = try_zarc_to_rc_reduction('V-K2-ZARC', r2['fits'], F, z2)
    arcs_red = red2.get('arcs_to_reduce') if red2 else None
    multi_arc_info = dict(chosen=ch2, reduction=bool(multi_reduced),
                          reason=multi_reason[:200],
                          hook_arcs_to_reduce=arcs_red,
                          hook_accepted=(red2.get('accepted') if red2 else None))
    check('multi_arc', '多弧（K=2）生产路径逐弧降维已发生（混合模型 chosen）',
          bool(multi_reduced),
          f"chosen={ch2} reduction={multi_reduced} reason={multi_reason[:80]}")
    # 逐弧范围断言（修订）：若钩子返回逐弧列表，只允许含合格弧（≤1 弧）；若钩子拒绝
    # （如"最终拓扑重新拟合失败回退"），arcs_to_reduce 为空列表——两种情况都不得
    # 出现"同时降两弧"的列表。这里如实记录钩子接受与否，不再要求必须非空。
    arcs_ok = (arcs_red is None) or (len(arcs_red) <= 1)
    check('multi_arc', '多弧降维只针对合格弧（非全部；逐弧列表 ≤1 弧）',
          arcs_ok,
          f"arcs_to_reduce={arcs_red} hook_accepted={multi_arc_info['hook_accepted']}")

    # ============ 5. 负对照：恒真断言防护 ============
    # 证明资格检查不是恒真：n=0.5 必须拒绝
    bad = check_reduction_eligibility([0.5], n_threshold=0.99)
    check('negative', '负对照：n=0.5 资格检查必须拒绝',
          not bad['passed'], f"passed={bad['passed']}")
    # 证明三段式判决不是恒真：n=0.5 + ΔBIC=-10 仍拒绝
    bad_dec = two_layer_decision(100.0, 90.0, 1.0, 1.0, {}, {}, [0.5])
    check('negative', '负对照：n=0.5 即使 BIC 强支持也拒绝',
          bad_dec['final_decision'] == 'reject',
          f"final={bad_dec['final_decision']}")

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
        test_scope='P5：RC/ZARC 识别判据（资格检查/三段式判决/n扫描/多弧/负对照）',
        criteria=dict(inline_decide='n>0.97 & ΔBIC<6',
                      two_layer='n>0.99 + BIC/RSS 三层判决',
                      note='两套阈值并存；本轮只记录行为，不改生产阈值'),
        n_scan=n_scan_rows, multi_arc=multi_arc_info,
        elapsed_s=round(time.time() - t0, 1),
        n_pass=n_pass, n_total=len(results), results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')
    # 2026-12-14 复审修订：存在 FAIL 时进程以非零状态退出（此前只打印 TOTAL）
    if n_pass != n_total:
        print(f'FAIL: {n_total - n_pass} 项未通过，进程以非零状态退出')
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()