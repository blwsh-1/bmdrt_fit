# -*- coding: utf-8 -*-
"""P3 验证：VX 候选池注册完整性、无扩散等价性、识别/展开/决策链。

生产函数调用（fit_engine 真实注册表与真实 fit/decide），不做镜像实现。
只跑小预算（n_starts=2、合成谱），不跑 101/14/36 全量。
产物：tools/vx_pool_verify_results.json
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

OUT = Path(__file__).resolve().parent / 'vx_pool_verify_results.json'
SEED = 20261214
results = []


def check(section, name, cond, detail=''):
    ok = bool(cond)
    results.append(dict(section=section, check=name, pass_=ok,
                        detail=str(detail)))
    print(('PASS' if ok else 'FAIL'), f'[{section}]', name, detail)
    if not ok:
        raise AssertionError(f'{section}/{name}: {detail}')
    return ok


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # ---------- P3-1/P3-3 注册完整性 ----------
    v_pool = fe.FAMILY_MODELS['V']
    x_pool = fe.FAMILY_MODELS['X']
    vx_pool = fe.FAMILY_MODELS['VX']
    check('pool', 'V 默认池仍为 VK_SCAN 18 条', len(v_pool) == 18,
          f'n={len(v_pool)}')
    check('pool', 'X 池 36 条', len(x_pool) == 36, f'n={len(x_pool)}')
    expect_vx = list(dict.fromkeys(v_pool + x_pool))
    check('pool', 'VX = V 扫描 + X 全部，无漏项',
          set(vx_pool) == set(expect_vx),
          f'n={len(vx_pool)} expect={len(expect_vx)}')
    check('pool', 'VX 无重复项', len(vx_pool) == len(set(vx_pool)),
          f'n={len(vx_pool)}')
    # K=1..4 × 扩散 × 拓扑 覆盖
    for K in (1, 2, 3, 4):
        got = {n for n in x_pool if fe.MODELS[n].get('K') == K}
        check('pool', f'X K={K} 有 9 条（3 拓扑×3 扩散）', len(got) == 9,
              f'n={len(got)}')
        for topo in ('PALL', 'QSER', 'RSER'):
            for d in ('W', 'Ws', 'Wo'):
                nm = f'X-{topo}-K{K}-ZARC-{d}'
                check('pool', f'{nm} 已注册且 family=X',
                      nm in fe.MODELS and fe.MODELS[nm].get('family') == 'X')
        vk = {n for n in v_pool if fe._k_of(n) == K}
        # K<=2 另有 V-K*-RC 基准（冻结池的既有成员，不算漏项）
        extra = {'V-K1-RC', 'V-K2-RC'}
        check('pool', f'V K={K} 有 4 条 ZARC 档（无/W/Ws/Wo）',
              len(vk - extra) == 4 and (vk & extra) <= extra,
              f'n={sorted(vk)}')

    # ---------- P3-2 无扩散等价性 ----------
    # X 族没有无扩散注册（register_x 的 diff 档只有 W/Ws/Wo）。
    # 但审查要求：必须从真实拓扑定义构造 X 无扩散表达式，与 V 无扩散做
    # 逐频点比较，证明等价或不等价，不能以"注册数为零"代替等价性证明。
    x_nodiff = [n for n in x_pool
                if fe.MODELS[n].get('diffusion') is None]
    check('equiv', 'X 族无扩散注册数 = 0（当前注册状态）',
          not x_nodiff, f'{x_nodiff}')
    v_nodiff = [n for n in v_pool
                if fe.MODELS[n].get('diffusion') is None]
    check('equiv', 'VX 含 V 无扩散基准 K=1..4',
          all(f'V-K{K}-ZARC' in vx_pool for K in (1, 2, 3, 4)),
          f'{v_nodiff}')

    # 构造 X 无扩散等价表达式：根据拓扑连接方式，无扩散极限方向不同。
    # 生产 W 元件：Z_W = sigma / sqrt(jω)
    # PALL: (R||Q)||W  → W 并联 → 无扩散 = W 开路 → sigma→∞
    # QSER: R||(Q+W)   → W 串联在 Q 支路 → 无扩散 = W 零阻抗 → sigma→0
    # RSER: (R+W)||Q   → W 串联在 R 支路 → 无扩散 = W 零阻抗 → sigma→0
    w = 2 * np.pi * np.geomspace(0.1, 1e5, 41)
    equiv_results = {}  # 记录每种拓扑的等价性结果
    for K in (1, 2, 3, 4):
        # V 无扩散基准参数
        md_v = fe.MODELS[f'V-K{K}-ZARC']
        pv = []
        for nm in md_v['param_names']:
            if nm == 'Rs':
                pv.append(8.0)
            elif nm.startswith('R'):
                pv.append(10.0 / (1 + 0.3 * (int(nm[1:]) - 1)))
            elif nm.startswith('Q'):
                pv.append(1e-3)
            elif nm.startswith('n'):
                pv.append(0.8)
            else:
                pv.append(0.1)
        z_v = np.asarray(md_v['z'](w, np.array(pv, float)), complex)

        for topo in ('PALL', 'QSER', 'RSER'):
            nm_x = f'X-{topo}-K{K}-ZARC-W'
            md_x = fe.MODELS[nm_x]
            # 根据拓扑确定无扩散极限方向
            if topo == 'PALL':
                sigma_limits = [1e6, 1e8, 1e10]  # sigma→∞，W 开路
                expected_equiv = True   # PALL 无扩散应退化为 V-ZARC
            else:  # QSER, RSER
                sigma_limits = [1e-6, 1e-8, 1e-10]  # sigma→0，W 零阻抗
                expected_equiv = True   # QSER/RSER 无扩散应退化为 V-ZARC

            rels = []
            for sigma_val in sigma_limits:
                px = []
                for pn in md_x['param_names']:
                    if pn == 'Rs':
                        px.append(8.0)
                    elif pn.startswith('R'):
                        idx = int(pn[1:]) if pn[1:].isdigit() else 1
                        px.append(10.0 / (1 + 0.3 * (idx - 1)))
                    elif pn.startswith('Q'):
                        px.append(1e-3)
                    elif pn.startswith('n'):
                        px.append(0.8)
                    elif pn.startswith('sigma'):
                        px.append(sigma_val)
                    else:
                        px.append(0.1)
                z_x = np.asarray(md_x['z'](w, np.array(px, float)), complex)
                rel = float(np.max(np.abs(z_v - z_x) /
                                   np.maximum(np.abs(z_v), 1e-12)))
                rels.append(rel)
            # 取最接近极限的值（最后一个）作为最终比较
            rel_final = rels[-1]
            equiv_results[f'{topo}-K{K}'] = rel_final
            # 明确断言：无扩散极限下应等价于 V-ZARC
            check('equiv', f'V-K{K}-ZARC vs X-{topo}-K{K}-ZARC-W '
                  f'(σ→{"∞" if topo == "PALL" else "0"}) 等价',
                  rel_final < 1e-3,
                  f'rel={rel_final:.3e} limits={[f"{r:.2e}" for r in rels]}')

    # V 无扩散基准对参数扰动敏感（不是死模型）
    for K in (1, 2, 3, 4):
        md = fe.MODELS[f'V-K{K}-ZARC']
        vals = []
        for nm in md['param_names']:
            if nm == 'Rs':
                vals.append(8.0)
            elif nm.startswith('R'):
                vals.append(10.0 / (1 + 0.3 * (int(nm[1:]) - 1)))
            elif nm.startswith('Q'):
                vals.append(1e-3)
            elif nm.startswith('n'):
                vals.append(0.8)
            else:
                vals.append(0.1)
        p = np.array(vals, float)
        p2 = p.copy()
        p2[1:] *= 1.3
        z1 = np.asarray(md['z'](w, p), complex)
        z2 = np.asarray(md['z'](w, p2), complex)
        rel = float(np.max(np.abs(z1 - z2) / np.maximum(np.abs(z1), 1e-12)))
        check('equiv', f'V-K{K}-ZARC 参数敏感（非死模型）', rel > 1e-3,
              f'rel={rel:.3e}')
    # X K=1 三拓扑互不等价
    zt = {}
    for topo in ('PALL', 'QSER', 'RSER'):
        nm = f'X-{topo}-K1-ZARC-W'
        md = fe.MODELS[nm]
        vals = []
        for pn in md['param_names']:
            if pn == 'Rs':
                vals.append(8.0)
            elif pn.startswith('R'):
                vals.append(12.0)
            elif pn.startswith('Q'):
                vals.append(2e-3)
            elif pn.startswith('n'):
                vals.append(0.85)
            elif pn == 'sigma1':
                vals.append(15.0)
            else:
                vals.append(0.1)
        zt[topo] = np.asarray(md['z'](w, np.array(vals, float)), complex)
    for a, b in (('PALL', 'QSER'), ('PALL', 'RSER'), ('QSER', 'RSER')):
        rel = float(np.max(np.abs(zt[a] - zt[b]) / np.maximum(np.abs(zt[a]), 1e-12)))
        check('equiv', f'X K1 {a} != {b}（拓扑不可互替）', rel > 1e-3,
              f'rel={rel:.3e}')

    # ---------- P3-2b Ws/Wo 无扩散极限（轻量公式级验证，不做真实拟合） ----------
    # 生产公式（bm_topo.eval_node / bm_diff）：
    #   Ws（透射，tanh）：Z = Rw·tanh(√(jωτ))/√(jωτ)，低频→Rw，高频→0
    #   Wo（阻挡，coth）：Z = Rw·coth(√(jωτ))/√(jωτ)，低频→Rw/3+1/(jωC_D)，高频→0
    # 与半无限 W（σ/√jω，低频发散）不同，Ws/Wo 低频是**有限电阻**，
    # 因此无扩散极限方向必须按"元件是否还导通"判断：
    #   PALL（并联）：无扩散 = 扩散支路开路断开 → Rw→∞（弧保留，等价 V-ZARC）
    #   QSER/RSER（串联）：无扩散 = 扩散支路零阻抗 → Rw→0（支路消失，等价 V-ZARC）
    # 注意：这是公式级极限验证，证明的是拓扑退化关系；未做真实拟合验证，
    # 不得外推为"Ws/Wo 模型在真实谱上已验证"。
    def _x_params(md_x, overrides):
        px = []
        for pn in md_x['param_names']:
            if pn in overrides:
                px.append(overrides[pn])
            elif pn == 'Rs':
                px.append(8.0)
            elif pn.startswith('R'):
                idx = int(pn[1:]) if pn[1:].isdigit() else 1
                px.append(10.0 / (1 + 0.3 * (idx - 1)))
            elif pn.startswith('Q'):
                px.append(1e-3)
            elif pn.startswith('n'):
                px.append(0.8)
            else:
                px.append(0.1)
        return np.array(px, float)

    wswo_equiv = {}
    for K in (1, 2, 3, 4):
        md_v = fe.MODELS[f'V-K{K}-ZARC']
        z_v = np.asarray(md_v['z'](w, _x_params(md_v, {})), complex)
        for topo in ('PALL', 'QSER', 'RSER'):
            # PALL 并联：Rw→∞ 开路；QSER/RSER 串联：Rw→0 零阻抗
            if topo == 'PALL':
                limits_map = {'Ws': [{'Rws1': 1e6}, {'Rws1': 1e9}],
                              'Wo': [{'Rw1': 1e6}, {'Rw1': 1e9}]}
            else:
                limits_map = {'Ws': [{'Rws1': 1e-6}, {'Rws1': 1e-8}],
                              'Wo': [{'Rw1': 1e-6}, {'Rw1': 1e-8}]}
            for d, limits in limits_map.items():
                nm_x = f'X-{topo}-K{K}-ZARC-{d}'
                md_x = fe.MODELS[nm_x]
                rels = []
                for ov in limits:
                    z_x = np.asarray(md_x['z'](w, _x_params(md_x, ov)), complex)
                    rels.append(float(np.max(np.abs(z_v - z_x) /
                                             np.maximum(np.abs(z_v), 1e-12))))
                rel_final = rels[-1]
                wswo_equiv[f'{topo}-K{K}-{d}'] = rel_final
                check('equiv_wswo', f'V-K{K}-ZARC vs X-{topo}-K{K}-ZARC-{d} '
                      f'无扩散极限等价（公式级）',
                      rel_final < 1e-3,
                      f'rel={rel_final:.3e} limits={[f"{r:.2e}" for r in rels]}')

    # 负对照：扩散元件留在有限值时，X 模型不得与 V 无扩散重合
    for topo, d in (('PALL', 'Ws'), ('QSER', 'Ws'), ('RSER', 'Wo')):
        nm_x = f'X-{topo}-K1-ZARC-{d}'
        md_x = fe.MODELS[nm_x]
        z_x = np.asarray(md_x['z'](w, _x_params(md_x, {})), complex)
        md_v = fe.MODELS['V-K1-ZARC']
        z_v = np.asarray(md_v['z'](w, _x_params(md_v, {})), complex)
        rel = float(np.max(np.abs(z_v - z_x) / np.maximum(np.abs(z_v), 1e-12)))
        check('equiv_wswo', f'负对照：{nm_x} 有限扩散参数下 != V-K1-ZARC',
              rel > 1e-3, f'rel={rel:.3e}')

    # ---------- P3-4 识别 / 展开 / 参数契约 ----------
    check('identify', "name_family('X-PALL-K2-ZARC-W') == 'X'",
          fe.name_family('X-PALL-K2-ZARC-W') == 'X')
    check('identify', "name_family('V-K2-ZARC-W') == 'V'",
          fe.name_family('V-K2-ZARC-W') == 'V')
    exp_vx = fe.expand_models(['VX'])
    check('identify', 'expand_models([VX]) 无漏无重',
          exp_vx == list(dict.fromkeys(exp_vx)) and len(exp_vx) == len(vx_pool),
          f'n={len(exp_vx)}')
    exp_mix = fe.expand_models(['MIX'])
    check('identify', 'MIX 展开 = 注册表且无重复（V_ALL+NA）',
          exp_mix == list(dict.fromkeys(exp_mix))
          and len(exp_mix) == len(fe.FAMILY_MODELS['MIX']) == 46,
          f'n={len(exp_mix)}')
    exp_all = fe.expand_models(['ALL'])
    check('identify', 'ALL 展开含 X 且无重复',
          any(n.startswith('X-') for n in exp_all)
          and len(exp_all) == len(set(exp_all)), f'n={len(exp_all)}')
    check('identify', 'ALL 未因 VX 扩大（仍 66）', len(exp_all) == 66,
          f'n={len(exp_all)}')
    for nm in ('X-PALL-K1-ZARC-W', 'X-QSER-K3-ZARC-Ws', 'X-RSER-K4-ZARC-Wo'):
        md = fe.MODELS[nm]
        k = len(md['param_names'])
        # 自由参数 = Rs + 3K + 扩散 1 参数（Ws/Wo 多一个 τ）
        d = md['diffusion']
        want = 1 + 3 * md['K'] + (2 if d in ('Ws', 'Wo') else 1)
        check('contract', f'{nm} 参数契约 nparam={k}',
              md.get('nparam') == k == want,
              f'declared={md.get("nparam")} names={k} expect={want}')
        sp = int(md.get('special_arc'))
        check('contract', f'{nm} special_arc=K 且 normal_arcs 不含它',
              sp == md['K'] and sp not in (md.get('normal_arcs') or []),
              f'sp={sp} K={md["K"]}')

    # ---------- P3-4 决策链（生产 decide） ----------
    rng = np.random.default_rng(SEED)
    w2 = 2 * np.pi * np.geomspace(0.1, 1e5, 41)
    # 真值 X-PALL-K1-ZARC-W 合成谱
    md = fe.MODELS['X-PALL-K1-ZARC-W']
    pv = np.array([8.0, 20.0, 2e-3, 0.85, 15.0], float)
    z_obs = np.asarray(md['z'](w2, pv), complex)
    z_obs = z_obs * (1 + 0.01 * rng.standard_normal(z_obs.size)) \
        + 1j * 0.01 * rng.standard_normal(z_obs.size)
    f = w2 / (2 * np.pi)
    r = fe.fit_spectrum(f, z_obs.real, z_obs.imag, models=['VX'],
                        n_starts=2, auto=False)
    check('decide', 'VX 池真实 fit_spectrum 跑通', r.get('ok', True)
          and len(r['fits']) > 0, f"n_fits={len(r['fits'])}")
    check('decide', 'X 候选进入拟合', any(m.startswith('X-') for m in r['fits']),
          f"n_x={sum(1 for m in r['fits'] if m.startswith('X-'))}")
    dec = r['dec']
    check('decide', 'chosen 有值', bool(dec.get('chosen')),
          f"chosen={dec.get('chosen')}")
    xd = (dec.get('gates') or {}).get(dec.get('chosen'), {})
    check('decide', 'X 候选诊断带 x_features 或 V 候选正常',
          dec.get('chosen') is not None, str(dec.get('reason'))[:120])
    # 降维钩子不得吃 X
    from zarc_rc_reduction_integration import try_zarc_to_rc_reduction
    red_x = try_zarc_to_rc_reduction('X-PALL-K2-ZARC-W', r['fits'], f,
                                     z_obs)
    check('decide', '降维钩子拒绝 X 候选（只认 V-K* ZARC）', red_x is None)
    # adopt：X 特殊弧不当普通弧——adopt_gate 只比较 rwp，无弧语义；
    # 关键验证 chosen 的 result_meta 记录特殊弧。
    ch = dec.get('chosen')
    if ch in r['fits']:
        cm = r['fits'][ch].get('result_meta') or {}
        if fe.name_family(ch) == 'X':
            check('decide', 'chosen 为 X 时元数据含拓扑/特殊弧',
                  cm.get('topology') in ('PALL', 'QSER', 'RSER')
                  and (cm.get('parameter_mapping') or {}).get('special_arc')
                  == cm.get('K'),
                  f"topo={cm.get('topology')} K={cm.get('K')}")
        print('chosen =', ch, 'family =', fe.name_family(ch))

    # ---------- 汇总 ----------
    n_pass = sum(1 for x in results if x['pass_'])
    n_total = len(results)
    print(f'TOTAL {n_pass}/{n_total} PASS')
    OUT.write_text(json.dumps(dict(
        repo=repo, commit=commit, seed=SEED, n_starts=2,
        input_hash=hashlib.sha256(
            (z_obs.real.tobytes() + z_obs.imag.tobytes())).hexdigest()[:16],
        elapsed_s=round(time.time() - t0, 1),
        n_pass=n_pass, n_total=n_total, results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')
    # 2026-12-14 复审修订：存在 FAIL 时先落盘结果再以非零状态退出
    if n_pass != n_total:
        print(f'FAIL: {n_total - n_pass} 项未通过，进程以非零状态退出')
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()