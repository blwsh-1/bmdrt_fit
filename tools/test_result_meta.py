# -*- coding: utf-8 -*-
"""P2 统一结果结构 + 端到端消费 + 旧结果兼容测试。

只跑 4 条小样例（X-K1/K2/K4 + V-K2），不跑 36 模型全量、101 或 14 条 MoO3。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
for _cand in (ROOT / 'panel', ROOT / 'app' / 'panel'):
    if (_cand / 'fit_engine.py').is_file():
        sys.path.insert(0, str(_cand))
        break
sys.path.insert(0, str(ROOT))

import fit_engine as fe  # noqa: E402
import export_data as ex  # noqa: E402
from circuit_draw import draw_circuit  # noqa: E402

OUT = Path(__file__).resolve().parent / 'test_result_meta_output.json'
REQ = ('canonical_model', 'circuit_spec', 'topology', 'diffusion_type', 'K',
       'parameter_mapping', 'convergence', 'decision', 'source_commit',
       'fitting_config')
F = np.geomspace(0.1, 1e5, 31)
W = 2 * np.pi * F
Z = (8.0 + 20.0 / (1.0 + 1j * W * 0.05)
     + 5.0 / (1.0 + 1j * W * 0.005) + 30.0 / np.sqrt(1j * W))


def check(name, cond, detail=''):
    ok = bool(cond)
    print(('PASS' if ok else 'FAIL'), name, detail)
    if not ok:
        raise AssertionError(f'{name}: {detail}')
    return dict(check=name, pass_=True, detail=str(detail))


def meta_complete(meta, label):
    missing = [k for k in REQ if k not in meta]
    check(f'{label} 字段完整', not missing, f'missing={missing}')
    pm = meta['parameter_mapping']
    pn = pm['param_names']
    idx = pm['index']
    check(f'{label} 参数映射唯一',
          len(idx) == len(pn) and sorted(idx.values()) == list(range(len(pn))),
          f'n={len(pn)} index_unique={len(idx)}')
    return missing


def draw_ok(rec, q):
    """绘图必须真实消费 result_meta.circuit_spec，而不是 params.spec。

    做法：把 params.spec 移除（模拟生产链路里 params 本身不带 spec 的
    情况），只把 result_meta 放进传参视图——这正是 server.py 现在做的。
    再 hook circuit_draw._draw_custom 捕获它**实际收到**的电路串：
    若 draw_circuit 回退到按模型名的通用画法（没走 _draw_custom），
    captured 为空，断言失败——测试不会因「画了个近似图」而误判成功。
    """
    import circuit_draw as cd
    meta = q.get('result_meta') or {}
    view = {k: v for k, v in (q.get('params') or {}).items()
            if k != 'spec'}
    view['result_meta'] = meta
    captured = []
    _orig = cd._draw_custom

    def _spy(ax_, spec_, *a, **kw):
        captured.append(str(spec_))
        return _orig(ax_, spec_, *a, **kw)

    cd._draw_custom = _spy
    try:
        fig, ax = plt.subplots(figsize=(6, 3))
        draw_circuit(ax, q['model'], view)
        fig.canvas.draw()
        plt.close(fig)
    finally:
        cd._draw_custom = _orig
    expect = meta.get('circuit_spec') or ''
    check(f"电路图消费 spec {q['model']}（params.spec 已移除）",
          bool(expect), f'spec={expect}')
    check(f"电路图视图无 params.spec {q['model']}",
          'spec' not in view, 'spec removed')
    check(f"电路图实际走 _draw_custom {q['model']}",
          len(captured) == 1, f'captured={captured}')
    check(f"电路图实际电路串等于 result_meta {q['model']}",
          captured and captured[0] == expect,
          f"got={captured[0] if captured else None} "
          f"expect={expect}")
    return expect


def export_ok(rec, label):
    tables = ex.build_datasets([rec], {}, ['summary', 'params'], header=True)
    by_key = {t['key']: t for t in tables}
    check(f'{label} 导出表存在', {'summary', 'params'} <= set(by_key),
          f'keys={sorted(by_key)}')
    for key in ('summary', 'params'):
        hdr = by_key[key]['header']
        present = [f for f in ex.META_FIELDS if f in hdr]
        check(f'{label} {key} 含统一元数据列',
              len(present) == len(ex.META_FIELDS),
              f'present={present}')
    return {t['key']: dict(header=t['header'], first_row=t['rows'][0]
                           if t['rows'] else None) for t in tables}


def main():
    log = []
    recs = []
    specs = {}
    for name, n_starts in (('X-PALL-K1-ZARC-W', 2),
                           ('X-QSER-K2-ZARC-Ws', 2),
                           ('X-RSER-K4-ZARC-Wo', 2),
                           ('V-K2-ZARC-W', 1)):
        r = fe.fit_spectrum(F, Z.real, Z.imag, models=[name],
                            n_starts=n_starts, auto=False)
        q = r['fits'][name]
        rec = dict(id=name, model=name, sample='SYN', condition='demo',
                   potential_V=0.8, **r)
        rec['fits'] = list(r['fits'].values())
        rec['f'] = F.tolist()          # 导出层按 list 口径读长度
        recs.append(rec)
        specs[name] = dict(f=F, zre=Z.real, zim=Z.imag)
        check(f'生产调用链 {name}', q.get('result_meta') is not None,
              f"chosen={r['chosen']} n_starts={n_starts}")
        if name.startswith('X-'):
            meta_complete(q['result_meta'], name)
            check(f'{name} canonical_model',
                  q['result_meta']['canonical_model'] == name,
                  q['result_meta']['canonical_model'])
            check(f'{name} decision 已回填',
                  q['result_meta']['decision'] is not None,
                  str(q['result_meta']['decision'])[:120])
            pm = q['result_meta']['parameter_mapping']
            check(f'{name} 特殊弧编号',
                  pm['special_arc'] == q['result_meta']['K'],
                  f"sp={pm['special_arc']} K={q['result_meta']['K']}")
            drawn = draw_ok(rec, q)
            check(f'{name} circuit_spec 来自元数据',
                  drawn == q['result_meta']['circuit_spec'], drawn)
        # 顶层元数据与 chosen 候选的一致性（修订3）：顶层继承候选的
        # convergence，decision 完整保留。
        top_meta = r.get('result_meta') or {}
        ch_name = r.get('chosen')
        ch_q = r['fits'].get(ch_name) or {}
        check(f'{name} 顶层 result_meta 存在', bool(top_meta),
              f'chosen={ch_name}')
        if top_meta and ch_q.get('result_meta'):
            check(f'{name} 顶层 convergence 继承 chosen',
                  top_meta.get('convergence') is not None
                  and top_meta['convergence']
                  == ch_q['result_meta']['convergence'],
                  f"top={top_meta.get('convergence')} "
                  f"chosen={ch_q['result_meta']['convergence']}")
            check(f'{name} 顶层 decision 完整保留',
                  top_meta.get('decision') is not None
                  and top_meta['decision'].get('chosen') == ch_name,
                  str(top_meta.get('decision'))[:120])
        # P2-2：新结果的 source_commit 必须记录当前拟合代码版本。
        check(f'{name} 新结果 source_commit 为当前版本',
              q['result_meta']['source_commit'] not in ('', 'unknown'),
              q['result_meta']['source_commit'])
        exported = export_ok(rec, name)
        check(f'{name} JSON 可序列化',
              'result_meta' in json.loads(json.dumps(rec, default=str)),
              'json ok')
        log.append(dict(model=name, chosen=r['chosen'],
                        meta=q.get('result_meta'), exported=exported))

    # 旧 X 结果：去掉 result_meta，并把新参数名反转为旧名，验证显式 legacy 映射。
    old_rec = json.loads(json.dumps(recs[1], default=str))
    q_old = next(q for q in old_rec['fits']
                 if q.get('model') == 'X-QSER-K2-ZARC-Ws')
    meta_now = q_old.pop('result_meta')
    md = fe.MODELS['X-QSER-K2-ZARC-Ws']
    mapping = md['legacy']['param_map']      # 旧名 -> 新名
    # 按旧名还原旧记录：旧名键，值取规范名对应的拟合值
    old_params = {old: q_old['params'].get(new)
                  for old, new in mapping.items()}
    q_old['params'] = old_params
    q_old['params']['spec'] = md['legacy']['circuit']
    mapped, legacy_meta = fe.legacy_result_meta(
        'X-QSER-K2-ZARC-Ws', old_params)
    check('旧 X 显式 legacy 映射', legacy_meta is not None
          and legacy_meta.get('legacy') is True,
          f"spec={legacy_meta.get('circuit_spec') if legacy_meta else None}")
    if legacy_meta:
        meta_complete(legacy_meta, '旧 X legacy')
        check('旧 X spec 保留',
              legacy_meta['circuit_spec'] == md['legacy']['circuit'],
              legacy_meta['circuit_spec'])
        check('旧 X 参数映射唯一',
              len(legacy_meta['legacy_param_map']) == len(mapping),
              f'n={len(mapping)}')
    # P2-2：旧 X 无历史 commit 证据时，source_commit 不得冒充当前版本。
    cur_commit = (meta_now or {}).get('source_commit')
    check('旧 X 无历史 commit 时 source_commit=unknown',
          legacy_meta['source_commit'] == 'unknown'
          and legacy_meta['source_commit'] != cur_commit,
          f"legacy={legacy_meta['source_commit']} current={cur_commit}")
    check('旧 X 转换程序版本另记字段',
          legacy_meta.get('meta_generated_by') == fe.source_commit(),
          str(legacy_meta.get('meta_generated_by')))
    # 有历史 commit 证据时原样保留
    _params_hist = dict(old_params, source_commit='abc1234hist')
    _m2, _meta2 = fe.legacy_result_meta('X-QSER-K2-ZARC-Ws', _params_hist)
    check('旧 X 有历史 commit 时原样保留',
          _meta2['source_commit'] == 'abc1234hist',
          _meta2['source_commit'])
    check('旧 X mapped 不含 spec 键', 'spec' not in _m2,
          f'keys={sorted(_m2)}')
    # 修订2：直接检查旧 X 导出后的参数列名与数值 = mapped 规范名/值，
    # 而不是只看 legacy 元数据存在。原始记录不得被原地修改。
    raw_before = json.loads(json.dumps(old_rec, default=str))
    ex_old = export_ok(old_rec, '旧 X 兼容')
    ci = ex_old['params']['header'].index('circuit_spec')
    spec_val = ex_old['params']['first_row'][ci]
    check('旧 X 导出 circuit_spec 走 legacy',
          spec_val == md['legacy']['circuit'],
          f'export={spec_val} legacy={md["legacy"]["circuit"]}')
    hdr_p = ex_old['params']['header']
    row_p = ex_old['params']['first_row']
    old_names = set(old_params)
    canonical_names = set(mapping.values())  # 规范名 = 映射的值域
    leaked = [k for k in old_names if k in hdr_p and k not in canonical_names]
    check('旧 X 导出无未映射旧参数名泄漏', not leaked, f'leaked={leaked}')
    mism = []
    # mapped 含 'spec'（电路串元数据，导出时剥离）；只比对元件参数。
    for new_name, val in mapped.items():
        if new_name == 'spec':
            continue        # 电路串元数据，不是元件参数（导出时已剥离）
        if new_name not in hdr_p:
            mism.append(f'{new_name}:列缺失')
            continue
        got = row_p[hdr_p.index(new_name)]
        try:
            if got == '' or not np.isclose(float(got), float(val),
                                           rtol=1e-9, atol=1e-12):
                mism.append(f'{new_name}: {got} != {val}')
        except (TypeError, ValueError):
            mism.append(f'{new_name}: {got!r} 非数值')
    check('旧 X 导出参数列名与数值与 mapped 完全一致',
          not mism, '; '.join(mism) or f'{len(mapped)} params checked')
    check('旧 X 导出使用规范参数列',
          all(n in hdr_p for n in mapping.values()),
          f'canonical cols={sorted(mapping.values())}')
    check('旧 X 原始记录未被原地修改',
          json.loads(json.dumps(old_rec, default=str)) == raw_before,
          'record unchanged')
    # P2-2：legacy_result_meta 不得原地改写传入的 params 字典。
    _probe = {'R1': 1.0, 'spec': 'X'}
    _p_copy = dict(_probe)
    fe.legacy_result_meta('X-QSER-K2-ZARC-Ws', _probe)
    check('legacy_result_meta 不改写入参', _probe == _p_copy,
          f'before={_p_copy} after={_probe}')
    # P2-2 修订：_canonical_params 必须剥离 source_commit（历史来源证据，
    # 不是元件参数），但保留在 meta 中。通过真实 build_datasets 验证。
    _hist_rec = json.loads(json.dumps(old_rec, default=str))
    _hist_q = next(q for q in _hist_rec['fits']
                   if q.get('model') == 'X-QSER-K2-ZARC-Ws')
    _hist_q['params']['source_commit'] = 'abc1234hist'
    _hist_datasets = ex.build_datasets(
        [_hist_rec], {}, ['params'], models=fe.MODELS, header=True)
    _hist_params_ds = next((d for d in _hist_datasets
                            if d['key'] == 'params'), None)
    check('旧 X 导出含 source_commit 列（元数据）',
          _hist_params_ds and 'source_commit' in _hist_params_ds['header'],
          f'header={_hist_params_ds["header"][:5] if _hist_params_ds else None}')
    _hist_row = _hist_params_ds['rows'][0] if _hist_params_ds else []
    _hist_ci = _hist_params_ds['header'].index('source_commit') \
        if 'source_commit' in _hist_params_ds['header'] else -1
    check('旧 X 导出 source_commit 值保留在元数据列',
          _hist_ci >= 0 and _hist_row[_hist_ci] == 'abc1234hist',
          f'value={_hist_row[_hist_ci] if _hist_ci >= 0 else None}')
    # source_commit 不得作为普通参数列出现（即不在 pnames 收集的元件参数中）
    _hist_pnames = [h for h in _hist_params_ds['header']
                    if h not in ('sample', 'potential_V', 'model', 'family',
                                 'is_chosen', 'is_winner', 'is_fitline',
                                 'gate', 'opt_status', 'opt_msg', 'rmse',
                                 'BIC', 'Rwp_pct', 'Rwp_w_pct', 'ACF')
                    and h not in ex.META_FIELDS]
    check('旧 X 导出 source_commit 不在元件参数列',
          'source_commit' not in _hist_pnames,
          f'pnames={_hist_pnames[:10]}')

    # 旧 V 结果：无 legacy，但不得按 X 新编号解释，也不得崩溃。
    old_v = json.loads(json.dumps(recs[3], default=str))
    q_old_v = next(q for q in old_v['fits']
                   if q.get('model') == 'V-K2-ZARC-W')
    q_old_v.pop('result_meta', None)
    mapped_v, legacy_v = fe.legacy_result_meta(
        'V-K2-ZARC-W', q_old_v['params'])
    check('旧 V 不套 X 映射', legacy_v is None and mapped_v is not None,
          'legacy=None')
    export_ok(old_v, '旧 V 兼容')

    OUT.write_text(json.dumps(dict(n_samples=len(recs), checks=log,
                                   old_x_export=ex_old,
                                   old_x_params=old_params,
                                   old_x_mapped=mapped,
                                   legacy_meta=legacy_meta),
                              ensure_ascii=False, indent=1, default=str),
                   encoding='utf-8')
    print('TOTAL samples', len(recs), 'OUT', OUT)


if __name__ == '__main__':
    main()
