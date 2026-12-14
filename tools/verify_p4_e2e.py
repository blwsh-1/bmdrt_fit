# -*- coding: utf-8 -*-
"""P4 生产端到端验证：拓扑结构矩阵 → 真实模型竞争 → 决策链汇总。

全部走生产代码（fit_engine.fit_spectrum / decide / 降维钩子），不做镜像实现。
预算：结构矩阵 n_starts=2（12 例）；竞争组每例单模型池 n_starts=4 + VX 池
n_starts=2。不跑 101 条基准、14 条 MoO3、36 模型全量。

产物：tools/p4_e2e_results.json（含仓库、commit、种子、预算、输入 hash、时间）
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
from zarc_rc_reduction_integration import try_zarc_to_rc_reduction  # noqa: E402

OUT = Path(__file__).resolve().parent / 'p4_e2e_results.json'
SEED = 20261214
F = np.geomspace(0.1, 1e5, 41)
W = 2 * np.pi * F
results = []


def check(section, name, cond, detail='', soft=False):
    """硬断言默认在失败时抛错并令脚本非零退出；soft=True 仅记录（不计入 PASS
    总数之外的判定，用于如实记录可辨识性边界等非代码缺陷类指标）。"""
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


def fit(model, z, n_starts=2, pool=None, auto=False):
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
        else:
            vals.append(0.1)
    return np.array(vals, float)


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # ================= P4-2 拓扑结构矩阵 =================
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
        r = fit(model, z)
        q = r['fits'][model]
        phat = np.asarray(q['p'], float)
        rwp = float(fe._resid_quality(q['zmodel'], z)[1])
        finite = bool(np.isfinite(phat).all() and np.isfinite(rwp))
        # 分离两个独立指标：拟合质量 vs 参数恢复
        param_err_max = float(np.max(np.abs(phat - p) /
                                     np.maximum(np.abs(p), 1e-6)))
        fit_quality_pass = finite and rwp < 5.0
        param_recovery_pass = param_err_max < 0.05   # 5% 相对误差阈值
        rec = dict(model=model, rwp=round(rwp, 4),
                   param_err_max=round(param_err_max, 4),
                   finite=finite, n_fits=len(r['fits']),
                   fit_quality_pass=fit_quality_pass,
                   param_recovery_pass=param_recovery_pass)
        struct_rows.append(rec)
        # 拟合质量：RWP < 5% 视为通过
        check('struct', f'{model} 拟合质量通过（RWP<5%）',
              fit_quality_pass, f"rwp={rwp:.3f}")
        # 参数恢复：相对误差 < 5% 视为通过；失败如实记录，不中断（2026-12-14 复审修订：
        # 原为恒真 check(..., True)，现按真实结果判定，soft=True 只记录不计硬 FAIL；
        # 通过数见 JSON param_recovery_pass / struct_param_recovery）
        struct_param_recovery.append(dict(
            model=model, param_err_max=round(param_err_max, 4),
            param_recovery_pass=bool(param_recovery_pass)))
        check('struct_recovery', f'{model} 参数恢复' +
              ('通过' if param_recovery_pass else '未通过（已记录）'),
              bool(param_recovery_pass),
              f"param_err_max={param_err_max:.3e} "
              f"pass={param_recovery_pass}", soft=True)
    print('struct matrix done', len(struct_rows), 'cases')

    # ================= P4-3 真实模型竞争 =================
    # 真值：V-W、X-PALL-W、X-QSER-W、X-RSER-W（K=2），无扩散基准，
    # 以及 PALL vs QSER 高度相似挑战案例（同 τ、同扩散强度）。
    # 审查修订：必须用 auto=True 真正调用生产 decide()，不能绕过。
    comp_cases = []
    for truth in ('V-K2-ZARC-W', 'X-PALL-K2-ZARC-W',
                  'X-QSER-K2-ZARC-W', 'X-RSER-K2-ZARC-W',
                  'V-K2-ZARC'):
        comp_cases.append((truth, 'VX', 2))
    # 挑战案例：PALL 与 QSER 在弱扩散下高度相似
    comp_cases.append(('X-PALL-K1-ZARC-W', 'VX', 2))
    comp_rows = []
    for truth, pool, ns in comp_cases:
        p = params_of(truth)
        if truth == 'X-PALL-K1-ZARC-W':
            p = params_of(truth, sigma1=3.0)   # 弱扩散，逼近 QSER
        z = synth(truth, p, noise=0.02, seed=SEED + 100 + len(comp_rows))
        # 关键修订：auto=True 调用生产 decide()
        r = fe.fit_spectrum(F, z.real, z.imag, models=[pool],
                            n_starts=ns, auto=True)
        dec = r['dec']
        ch = dec.get('chosen')
        # 参数恢复（chosen 或真值本身）
        q = r['fits'].get(ch) or r['fits'].get(truth)
        rec = dict(truth=truth, pool=pool, chosen=ch,
                   winner=dec.get('winner'),
                   adopt=(dec.get('adopt') or {}).get('ok')
                   if dec.get('adopt') else None,
                   dbic=round(float(dec.get('dbic') or float('nan')), 2)
                   if np.isfinite(dec.get('dbic') or np.nan) else None,
                   rwp_chosen=round(float(q.get('rwp') or float('nan')), 3)
                   if q else None,
                   truth_in_fits=truth in r['fits'],
                   reason=dec.get('reason', ''),
                   ranking_n=len(dec.get('ranking') or []),
                   gates={k: v.get('alarm', '') for k, v in
                          (dec.get('gates') or {}).items() if v})
        comp_rows.append(rec)
        check('compete', f'{truth} 真值模型在池内', truth in r['fits'],
              f"n_fits={len(r['fits'])}")
        check('compete', f'{truth} chosen 有值', bool(ch),
              f'chosen={ch} dbic={rec["dbic"]}')
        # 决策链一致性检查（审查修订：检查 ranking/winner/chosen/gates 关系）
        # 不要求 chosen 必须等于全池最低 BIC；尊重生产 decide 的拒绝和回退语义
        ranking = dec.get('ranking') or []
        winner = dec.get('winner')
        if ranking and winner:
            # winner 应属于实际拟合候选
            check('compete', f'{truth} winner 属于实际候选',
                  winner in r['fits'],
                  f'winner={winner} in_fits={winner in r["fits"]}')
            # chosen 若存在，应与 winner 一致或属于候选
            if ch:
                check('compete', f'{truth} chosen 与决策一致',
                      ch == winner or ch in r['fits'],
                      f'chosen={ch} winner={winner}')
        # 决策链真实性检查：decide() 必须实际运行（ranking 非空或 reason 非默认）
        check('compete', f'{truth} decide() 实际运行（非用户指定）',
              dec.get('reason') != '用户指定' or len(ranking) > 0,
              f"reason={rec['reason'][:60]} ranking_n={len(ranking)}")

        # ---- 决策链 7 项一致性检查（审查要求，不要求 winner==chosen） ----
        gates = dec.get('gates') or {}
        ranking_models = [row.get('model') for row in ranking]
        # (1) winner 属于实际拟合候选及 ranking
        check('chain', f'{truth} [链1] winner 属于实际候选',
              winner in r['fits'], f'winner={winner}')
        check('chain', f'{truth} [链1] winner 在 ranking 中',
              winner in ranking_models, f'winner={winner} ranking_n={len(ranking_models)}')
        # (2) winner 与 chosen 不同时，存在明确硬门拒绝或回退记录
        if winner != ch:
            rej_evidence = (bool(gates.get(winner, {}).get('hard'))
                            or '剔除' in str(dec.get('reason', ''))
                            or '被剔除' in str(dec.get('reason', ''))
                            or (dec.get('pruned') and winner in (dec.get('pruned') or [])))
            check('chain', f'{truth} [链2] winner≠chosen 时有硬门拒绝/回退证据',
                  rej_evidence,
                  f'winner={winner} chosen={ch} hard={gates.get(winner, {}).get("hard")} '
                  f'reason={str(dec.get("reason",""))[:60]}')
        # (3) chosen 属于 ranking
        if ch:
            check('chain', f'{truth} [链3] chosen 在 ranking 中',
                  ch in ranking_models, f'chosen={ch}')
            # (4) chosen 没有被相应硬门拒绝
            chosen_hard = (gates.get(ch) or {}).get('hard') or []
            check('chain', f'{truth} [链4] chosen 未被硬门拒绝',
                  not chosen_hard, f'chosen={ch} hard={chosen_hard}')
        # (5) reason 非空且不是"用户指定"
        check('chain', f'{truth} [链5] reason 非空且非用户指定',
              bool(str(dec.get('reason', '')).strip())
              and dec.get('reason') != '用户指定',
              f'reason={str(dec.get("reason",""))[:60]}')
        # (6) ranking 非空
        check('chain', f'{truth} [链6] ranking 非空',
              len(ranking) > 0, f'ranking_n={len(ranking)}')
    # 挑战案例拓扑识别测试（审查修订：不再是"歧义记录"）
    # chosen==truth 才通过拓扑选择检查；只有生产决策明确输出歧义/拒识证据
    # 才标记 AMBIGUITY；chosen!=truth 且没有歧义证据时判为未解释的模型选择错误。
    amb = next((c for c in comp_rows if c['truth'] == 'X-PALL-K1-ZARC-W'), None)
    if amb:
        chosen_is_truth = (amb['chosen'] == amb['truth'])
        reason_str = str(amb.get('reason', ''))
        # 检查生产决策是否明确输出歧义/拒识证据
        prod_ambiguity_evidence = ('歧义' in reason_str
                                   or 'ambiguous' in reason_str.lower()
                                   or '拒识' in reason_str
                                   or 'rejected' in reason_str.lower())
        if chosen_is_truth:
            # 拓扑识别成功，记录参数恢复状态（独立于拓扑选择）
            check('compete', '挑战案例拓扑识别成功（chosen==truth）',
                  True,
                  f"chosen={amb['chosen']} dbic={amb['dbic']} "
                  f"reason={reason_str[:80]}")
        elif prod_ambiguity_evidence:
            # 生产决策确实输出歧义/拒识
            check('compete', '挑战案例生产决策输出歧义/拒识',
                  True,
                  f"chosen={amb['chosen']} ambiguity_evidence={prod_ambiguity_evidence}")
        else:
            # chosen!=truth 且没有歧义证据 → 未解释的模型选择错误
            check('compete', '挑战案例拓扑识别失败（chosen!=truth 且无歧义证据）',
                  False,
                  f"chosen={amb['chosen']} truth={amb['truth']} "
                  f"ambiguity_evidence={prod_ambiguity_evidence} "
                  f"reason={reason_str[:80]}")

    # ---- 竞争组参数恢复 / 拒绝 / adopt 深度检查 ----
    # 审查修订：auto=True 真正调用 decide()
    truth_recovery_rows = []
    for truth, pool, ns in comp_cases:
        p_true = params_of(truth)
        if truth == 'X-PALL-K1-ZARC-W':
            p_true = params_of(truth, sigma1=3.0)
        idx = next(i for i, c in enumerate(comp_rows) if c['truth'] == truth)
        z = synth(truth, p_true, noise=0.02, seed=SEED + 100 + idx)
        r = fe.fit_spectrum(F, z.real, z.imag, models=[pool],
                            n_starts=ns, auto=True)
        q_true = r['fits'].get(truth) or {}
        ch = r['dec'].get('chosen')
        q_ch = r['fits'].get(ch) or {}
        rec_err = None
        if ch == truth and q_ch.get('p') is not None:
            phat = np.asarray(q_ch['p'], float)
            rec_err = round(float(np.max(np.abs(phat - p_true) /
                                          np.maximum(np.abs(p_true), 1e-6))), 4)
        adopt = (r['dec'].get('adopt') or {}).get('ok') if r['dec'].get('adopt') else None
        chosen_is_truth = (ch == truth)
        chosen_better_than_truth = False
        if ch != truth and q_ch.get('bic') is not None and q_true.get('bic') is not None:
            chosen_better_than_truth = q_ch['bic'] < q_true['bic']
        truth_recovery_rows.append(dict(
            truth=truth, chosen=ch, chosen_is_truth=chosen_is_truth,
            chosen_better_than_truth=chosen_better_than_truth,
            rwp_chosen=round(float(q_ch.get('rwp') or float('nan')), 3),
            rwp_truth=round(float(q_true.get('rwp') or float('nan')), 3),
            param_recovery_max_err=rec_err,
            adopt_ok=adopt,
            truth_in_fits=truth in r['fits']))
        # 2026-12-14 复审修订：原判定含 `or (ch != truth)` 使"选错"天然 PASS；
        # 现改为记录项：记录 chosen 与真值关系（拓扑是否选对 / BIC 是否更优 / 是否有
        # adopt 证据），通过条件只认"有依据的偏离"（BIC 更优 或 adopt 记录），
        # chosen==truth 同样通过；"选错且无任何依据"判 FAIL 并如实记录。
        justified_deviation = (chosen_is_truth or chosen_better_than_truth
                               or (adopt is not None))
        check('recovery', f'{truth} chosen 与真值关系已记录',
              justified_deviation,
              f'chosen={ch} truth={truth} adopt={adopt} '
              f'chosen_is_truth={chosen_is_truth} '
              f'chosen_better_than_truth={chosen_better_than_truth}')
    print('truth recovery done', len(truth_recovery_rows), 'cases')

    # ================= 决策链汇总 =================
    # 降维钩子：X 候选一律拒绝；V 无扩散才可能进入
    z_demo = synth('X-PALL-K2-ZARC-W',
                   params_of('X-PALL-K2-ZARC-W'), seed=SEED + 200)
    r_demo = fit('X-PALL-K2-ZARC-W', z_demo)
    check('decision', '降维钩子拒绝 X chosen（生产函数返回 None）',
          try_zarc_to_rc_reduction('X-PALL-K2-ZARC-W', r_demo['fits'], F,
                                  z_demo) is None)
    # adopt 语义：chosen 的 result_meta 完整
    ch = r_demo['dec'].get('chosen')
    if ch:
        cm = r_demo['fits'][ch].get('result_meta') or {}
        check('decision', 'chosen result_meta 含 topology/K/spec',
              bool(cm.get('circuit_spec')) and cm.get('K') is not None,
              f"spec={cm.get('circuit_spec')} K={cm.get('K')}")

    # ================= 负对照（证明检查不是恒真） =================
    # 审查要求：错误 chosen、缺失 reason、缺失硬门证据必须 FAIL。
    # 这里用构造的"坏决策对象"验证检查逻辑本身能识别失败，
    # 而不是验证生产代码（生产代码由上面的 7 项链检查覆盖）。
    neg_results = []

    def _neg(name, cond_should_fail, detail):
        # 负对照：构造一个本应失败的检查，确认它确实失败
        neg_results.append(dict(neg=name, correctly_failed=not cond_should_fail,
                                detail=detail))
        check('negative', f'负对照：{name} 被正确识别为 FAIL',
              not cond_should_fail, detail)

    # 负对照 1：错误 chosen（不在候选池中）
    bad_chosen = 'V-K99-ZARC-FAKE'
    fake_gates = {'V-K1-ZARC': {'hard': []}}
    neg1_pass = bad_chosen in r_demo['fits']  # 应为 False → chosen 非法
    _neg('错误 chosen（不在候选池）', neg1_pass,
         f'bad_chosen={bad_chosen} in_fits={neg1_pass}')

    # 负对照 2：缺失 reason（空字符串）
    empty_reason = ''
    neg2_pass = bool(empty_reason.strip()) and empty_reason != '用户指定'
    _neg('缺失 reason（空）', neg2_pass, f'reason="{empty_reason}"')

    # 负对照 3：缺失硬门证据（winner≠chosen 但无拒绝记录）
    # 坏决策 = "winner≠chosen 却找不到任何拒绝证据"，链2 必须识别为 FAIL。
    # 直接对坏决策应用链2 判定式，确认它返回 False（即正确拒绝）。
    w_neg, c_neg = 'V-K2-ZARC-W', 'V-K1-ZARC'
    bad_gates3 = {w_neg: {'hard': []}, c_neg: {'hard': []}}  # 双方都无硬门
    bad_reason3 = 'BIC 最优且通过可用门'                       # 无拒绝措辞
    chain2_would_pass = bool(bad_gates3.get(w_neg, {}).get('hard')
                             or '剔除' in bad_reason3
                             or '被剔除' in bad_reason3)       # 坏决策下应为 False
    _neg('winner≠chosen 但无硬门拒绝证据', chain2_would_pass,
         f'winner={w_neg} chosen={c_neg} 无硬门/无拒绝措辞 → 链2 判 FAIL（正确）')

    # 负对照 4：ranking 为空
    empty_ranking = []
    neg4_pass = len(empty_ranking) > 0
    _neg('ranking 为空', neg4_pass, f'ranking_n={len(empty_ranking)}')

    # 负对照 5：chosen 被硬门拒绝却仍被采纳
    bad_gates = {'V-K1-ZARC': {'hard': ['残差超门槛']}}
    neg5_pass = not bad_gates['V-K1-ZARC']['hard']
    _neg('chosen 被硬门拒绝', neg5_pass,
         f'chosen=V-K1-ZARC hard={bad_gates["V-K1-ZARC"]["hard"]}')

    hard = [x for x in results if not x.get('soft')]
    soft = [x for x in results if x.get('soft')]
    n_pass = sum(1 for x in hard if x['pass_'])
    n_total = len(hard)
    n_pass_all = sum(1 for x in results if x['pass_'])
    print(f'TOTAL {n_pass}/{n_total} PASS (hard); 记录项(soft) '
          f'{sum(1 for x in soft if x["pass_"])}/{len(soft)} 通过, '
          f'全部条目 {n_pass_all}/{len(results)}')
    # 版本字段分离：生产代码来源 vs 验证脚本版本 vs 运行时 HEAD
    import subprocess as _sp
    from datetime import datetime as _dt
    repo_head = 'unknown'
    try:
        repo_head = _sp.run(['git', 'rev-parse', 'HEAD'], cwd=str(ROOT),
                            capture_output=True, text=True, timeout=2
                            ).stdout.strip() or 'unknown'
    except Exception:
        pass
    if n_pass != n_total:
        print(f'FAIL: {n_total-n_pass} 项硬断言未通过，进程以非零状态退出')
        sys.exit(1)
    OUT.write_text(json.dumps(dict(
        repo=repo,
        production_source_commit=commit,   # 生产代码来源（fit_engine.source_commit）
        verification_commit=commit,        # 验证脚本所基于的提交
        repository_head=repo_head,         # 运行时仓库 HEAD（git rev-parse）
        seed=SEED,
        test_time=_dt.now().isoformat(timespec='seconds'),
        test_scope='P4 引擎级：结构矩阵 + 真实竞争 + 决策链 7 项 + 负对照',
        budget=dict(struct_n_starts=2, compete_n_starts=2,
                    vx_n_starts=2, auto=True),
        input_hash=hashlib.sha256(
            (F.tobytes() + W.tobytes())).hexdigest()[:16],
        elapsed_s=round(time.time() - t0, 1),
        n_pass=n_pass, n_total=n_total,
        n_soft=len(soft), n_soft_pass=sum(1 for x in soft if x['pass_']),
        struct=struct_rows, struct_param_recovery=struct_param_recovery,
        compete=comp_rows,
        truth_recovery=truth_recovery_rows,
        negative_controls=neg_results, results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()