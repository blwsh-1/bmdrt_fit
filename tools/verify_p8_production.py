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
    check_reduction_eligibility, try_zarc_to_rc_reduction)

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
            vals.append((0.05 ** nn) / max(10.0 / (1 + 0.3 * (i - 1)), 0.02))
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

    # ============ 8. 不可辨识状态（现状记录） ============
    # 现状：内联降维路径无显式"不可辨识"标记；n 灰区按 ΔBIC<6 直接降维。
    # 这里记录 n=0.98 的实际行为作为边界证据（不修改）。
    z098 = synth('V-K1-ZARC', n_true=0.98, noise=0.01, seed=SEED + 5)
    r098 = fe.fit_spectrum(F, z098.real, z098.imag, models=['VX'],
                           n_starts=2, auto=True)
    ch098 = r098['dec'].get('chosen')
    reason098 = str(r098['dec'].get('reason', ''))
    check('unidentifiable', 'n=0.98 灰区行为已记录（现状）',
          True,  # 记录而非断言：现状可能降维，属 P7 已记录边界
          f"chosen={ch098} reason={reason098[:80]} "
          f"has_ambiguity_marker={'歧义' in reason098 or '不可辨识' in reason098}")

    # ============ 汇总 ============
    n_pass = sum(1 for x in results if x['pass_'])
    print(f'TOTAL {n_pass}/{len(results)} PASS')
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
        n_pass=n_pass, n_total=len(results), results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()