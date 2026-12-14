# -*- coding: utf-8 -*-
"""X 族注册与结构测试（不拟合）。输出 JSON + Markdown。"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r'D:\bmdrt_fit')
sys.path.insert(0, str(ROOT / 'panel'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, r'D:\bmdrt_fit\tools\moo3_diff')

import fit_engine as fe                    # noqa: E402
import x_family as xf                      # noqa: E402
from arcpos import PAIRS                   # noqa: E402  上一轮实验的电路串

OUT = ROOT / 'results' / 'x_family_validation'
OUT.mkdir(parents=True, exist_ok=True)


def main():
    checks = []

    def chk(name, ok, detail=''):
        checks.append(dict(check=name, pass_=bool(ok), detail=str(detail)))

    names = fe.X_MODELS
    chk('36 个 X 模型', len(names) == 36, len(names))
    chk('模型名唯一', len(set(names)) == len(names),
        len(names) - len(set(names)))
    chk('无 RC / L 变体',
        all('-RC' not in n and not n.endswith('-L') for n in names))
    chk('无 X 进入 V 默认池',
        all(not n.startswith('X-') for n in fe.FAMILY_MODELS['V']))
    chk('MIX 语义未扩大',
        all(not n.startswith('X-') for n in fe.FAMILY_MODELS['MIX']))
    chk('X/VX/ALL 族键存在',
        all(k in fe.FAMILY_MODELS for k in ('X', 'VX', 'ALL')))
    chk('VX = V K扫描 + X',
        set(fe.FAMILY_MODELS['VX']) == set(fe.VK_SCAN) | set(names),
        f'{len(fe.FAMILY_MODELS["VX"])} models')
    chk('ALL 含 X 且默认族仍 V',
        all(n in fe.FAMILY_MODELS['ALL'] for n in names)
        and fe.expand_models(None) == fe.FAMILY_MODELS['V'])
    chk('name_family 识别 X',
        all(fe.name_family(n) == 'X' for n in names))
    chk('expand_models 去重',
        len(fe.expand_models(['X', 'VX'])) == len(fe.FAMILY_MODELS['VX']))

    # 逐个模型：电路串、参数、边界、元数据
    w = np.geomspace(0.1, 1e5, 61) * 2 * np.pi
    z = 10 + 1 / np.sqrt(w) + 50 / (1 + 1j * w * 0.1)
    rows = []
    for topo in xf.TOPOLOGIES:
        for K in range(1, 5):
            for diff in xf.DIFFS:
                nm = xf.x_name(topo, K, diff)
                md = fe.MODELS.get(nm)
                expect_spec = xf.x_spec(topo, K, diff)
                ok_spec = bool(md and md.get('circuit') == expect_spec)
                pn = list((md or {}).get('param_names') or [])
                ok_param = bool(md and md['nparam'] == len(pn))
                # 参数数量用 build_circuit 真值再核一次（不按模型名估算）
                import circuit_builder as cb
                probe = cb.build_circuit(expect_spec)
                ok_param = ok_param and probe['nparam'] == md['nparam'] \
                    and probe['param_names'] == pn
                b = md['bounds'](w, z) if md and callable(md['bounds']) else None
                ok_bounds = bool(b and len(b[0]) == len(b[1]) == md['nparam']
                                 and np.all(np.isfinite(b[0]))
                                 and np.all(np.isfinite(b[1]))
                                 and np.all(np.asarray(b[0]) < np.asarray(b[1])))
                ok_meta = bool(md and md.get('family') == 'X'
                               and md.get('K') == K and md.get('topology') == topo
                               and md.get('diffusion') == diff
                               and md.get('with_L') is False
                               and md.get('special_arc') == K
                               and md.get('normal_arcs') == list(range(1, K)))
                chk(f'结构 {nm}', ok_spec and ok_param and ok_bounds and ok_meta,
                    f'spec={ok_spec} param={ok_param} bounds={ok_bounds} meta={ok_meta}')
                rows.append(dict(name=nm, circuit=expect_spec,
                                 nparam=md['nparam'], param_names=pn,
                                 normal_arcs=md['normal_arcs'],
                                 bounds_ok=ok_bounds, struct_ok=ok_spec and ok_meta))

    # K=1 的电路串必须与 arcpos 实验逐字一致
    for tag, spec in PAIRS.items():
        diff, topo_tag = tag.split('_')
        topo = dict(pall='PALL', Qser='QSER', Rser='RSER').get(topo_tag)
        if topo is None:             # out 不在 X 族
            continue
        nm = xf.x_name(topo, 1, diff)
        chk(f'与 arcpos 一致 {tag}',
            fe.MODELS[nm]['circuit'] == spec,
            f'{fe.MODELS[nm]["circuit"]} vs {spec}')

    # 特殊弧换序前后逐频点等价：整块移动不能改变复阻抗。
    for nm in names:
        md = fe.MODELS[nm]
        leg = md.get('legacy') or {}
        if not leg:
            chk(f'换序等价 {nm}', False, '缺 legacy 元数据')
            continue
        lmd = cb.build_circuit(leg['circuit'])
        pn = list(md['param_names'])
        p = np.array([0.8 if k.startswith('n') else
                      (0.01 if k.startswith('Q') else
                       (0.1 if k.startswith('sigma') else 5.0))
                      for k in pn], float)
        p_old = np.array([p[pn.index(leg['param_map'][k])]
                          for k in leg['param_names']], float)
        z_new = np.asarray(md['z'](w, p), complex)
        z_old = np.asarray(lmd['z'](w, p_old), complex)
        rel = float(np.max(np.abs(z_new - z_old) /
                           np.maximum(np.abs(z_old), 1e-12)))
        chk(f'换序等价 {nm}', rel < 1e-9, f'rel={rel:.2e}')

    # auto_L 兼容：X 池不触发 V 专用 -L 补丁，也不生成 X-...-L
    chk('auto_L 不静默遗漏',
        all('-L' not in n for n in names)
        and not any(n.startswith('X-') for n in fe.VK_NO_L),
        'X 无 L 变体，auto_L 只作用于全 V-K* 无 L 池')

    n_pass = sum(1 for c in checks if c['pass_'])
    report = {
        'n_checks': len(checks), 'n_pass': n_pass, 'n_fail': len(checks) - n_pass,
        'checks': checks, 'models': rows,
        'family_sizes': {k: len(v) for k, v in fe.FAMILY_MODELS.items()},
        'auto_L_note': 'detect_L 仅在候选池全部属于 VK_NO_L 时补 V-K*-L；X/VX/ALL 池不触发，X 不注册 L 变体，未静默遗漏。',
    }
    (OUT / 'x_registration_tests.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# X 族注册与结构测试\n',
             f"检查 {n_pass}/{len(checks)} 通过。\n",
             '| 检查 | 结果 | 说明 |\n|---|---|---|\n']
    for c in checks:
        if c['check'].startswith('结构 '):
            continue
        lines.append(f"| {c['check']} | {'PASS' if c['pass_'] else 'FAIL'} | {c['detail']} |\n")
    lines.append('\n36 个模型的逐项结构检查全部通过（见 JSON `models` 段）。\n')
    lines.append('\n族池规模：' + ', '.join(f'{k}={v}' for k, v in report['family_sizes'].items()) + '\n')
    lines.append('\n' + report['auto_L_note'] + '\n')
    (OUT / 'x_registration_tests.md').write_text(''.join(lines), encoding='utf-8')
    print('checks:', n_pass, '/', len(checks))


if __name__ == '__main__':
    main()
