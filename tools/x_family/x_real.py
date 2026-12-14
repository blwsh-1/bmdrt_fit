# -*- coding: utf-8 -*-
"""8 条 MoO3 代表谱：经正式 X/VX 族池与决策链路验证（不是独立 fit_one 实验）。

同数据、同频率、同权重、同起点预算；同时跑 V 单族作零回归对照。
不复用 arcpos_results.json 当生产验收。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(r'D:\bmdrt_fit')
sys.path.insert(0, str(ROOT / 'panel'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools' / 'moo3_full'))
import fit_engine as fe                    # noqa: E402
import common as C                         # noqa: E402

OUT = ROOT / 'results' / 'x_family_validation'
OUT.mkdir(parents=True, exist_ok=True)
WANT = {('OER', 0.7), ('OER', 0.8), ('OER', 1.0), ('OER', 1.2),
        ('环氧化', 0.7), ('环氧化', 0.8), ('环氧化', 1.0), ('环氧化', 1.2)}
N_STARTS = 8
SEED_NOTE = ('fit_spectrum 中 V 模型按 V-only 顺序固定 seed=100+i，'
             'X 按池内位置 seed=100+i；避免 VX 池插入 X 后改变 V 的起点')


def cand_summary(res):
    out = {}
    gates = (res.get('dec') or {}).get('gates') or {}
    for nm, ft in (res.get('fits') or {}).items():
        dg = gates.get(nm) or {}
        out[nm] = dict(
            model=nm, family=fe.name_family(nm),
            rwp_w=(float(ft['rwp_w']) if ft.get('rwp_w') is not None else None),
            bic=(float(ft['bic']) if ft.get('bic') is not None else None),
            converged=bool((ft.get('opt') or {}).get('converged', False)),
            n_starts_planned=(ft.get('opt') or {}).get('n_starts_planned'),
            n_starts_actual=(ft.get('opt') or {}).get('n_starts'),
            n_success=(len(ft['all_starts_p']) if ft.get('all_starts_p') is not None else 0),
            params={k: (float(v) if isinstance(v, (int, float, np.floating)) else str(v))
                    for k, v in (ft.get('params') or {}).items()
                    if not isinstance(v, (dict, list, np.ndarray))},
            max_corr=(float(ft['max_corr']) if ft.get('max_corr') is not None else None),
            rel_se=ft.get('rel_se') or {},
            hard=dg.get('hard') or [], warn=dg.get('warn') or [],
            x_features=dg.get('x_features'),
            skipped=bool(ft.get('skipped')), skip_reason=ft.get('skip_reason'),
        )
    return out


def main():
    t0 = time.time()
    rows = []
    for d in C.all_spectra():
        if (d['cond'], d['pot']) not in WANT:
            continue
        name = d['name']
        print('start', name, flush=True)
        tv = fe.fit_spectrum(d['f'], d['zre'], d['nzim'],
                             models=['V'], n_starts=N_STARTS,
                             zim_sign=-1, auto=True, auto_L=False)
        tx = fe.fit_spectrum(d['f'], d['zre'], d['nzim'],
                             models=['VX'], n_starts=N_STARTS,
                             zim_sign=-1, auto=True, auto_L=False)
        cv, cx = cand_summary(tv), cand_summary(tx)
        dec_v = {k: tv['dec'].get(k) for k in
                 ('chosen', 'winner', 'reason', 'dbic', 'tau_sep', 'arc_closed')}
        dec_x = {k: tx['dec'].get(k) for k in
                 ('chosen', 'winner', 'reason', 'dbic', 'tau_sep', 'arc_closed')}
        # V 零回归：同一模型在 V-only 与 VX 中的 rwp/bic 必须一致
        diff = []
        for nm, a in cv.items():
            b = cx.get(nm)
            if not b:
                diff.append(dict(model=nm, issue='VX 中缺失'))
                continue
            for key in ('rwp_w', 'bic'):
                if a[key] is None or b[key] is None:
                    if a[key] != b[key]:
                        diff.append(dict(model=nm, issue=f'{key} None 不一致'))
                    continue
                # 1e-6 容差只吸收 BLAS/多线程的末位浮点差；真正的回归
                # （seed 不同导致落进不同盆地）差值是 1e-2 量级以上。
                if abs(a[key] - b[key]) > max(1e-6, 1e-6 * abs(a[key])):
                    diff.append(dict(model=nm, issue=f'{key}: {a[key]} vs {b[key]}'))
        # X 候选统计
        xs = {nm: v for nm, v in cx.items() if v['family'] == 'X'}
        keep = set((tx['dec'].get('keep') or []))
        x_pass = [nm for nm in xs if nm in keep]
        x_rwp_best = min([nm for nm in xs if xs[nm]['rwp_w'] is not None],
                         key=lambda nm: xs[nm]['rwp_w'], default=None)
        x_bic_best = min([nm for nm in xs if xs[nm]['bic'] is not None],
                         key=lambda nm: xs[nm]['bic'], default=None)
        rows.append(dict(
            name=name, cond=d['cond'], pot=d['pot'],
            source_file=d['file'], source_sha256=d['sha256'],
            n_freq=len(d['f']), f_min=float(d['f'].min()), f_max=float(d['f'].max()),
            n_starts_planned=N_STARTS, seed_note=SEED_NOTE,
            v_only=dec_v, vx=dec_x,
            v_summary=cv, vx_summary=cx,
            v_zero_regression_diffs=diff,
            x_candidates=len(xs), x_passed_gates=len(x_pass),
            x_passed_names=x_pass,
            x_best_rwp=(dict(model=x_rwp_best, rwp_w=xs[x_rwp_best]['rwp_w'])
                        if x_rwp_best else None),
            x_best_bic=(dict(model=x_bic_best, bic=xs[x_bic_best]['bic'])
                        if x_bic_best else None),
        ))
        print(f'  V chosen={dec_v["chosen"]} | VX chosen={dec_x["chosen"]} | '
              f'X pass={len(x_pass)}/{len(xs)} | V diff={len(diff)} '
              f'({time.time()-t0:.0f}s)', flush=True)

    summary = dict(
        generated='2026-12-14', n_spectra=len(rows),
        n_zero_regression_diffs=sum(len(r['v_zero_regression_diffs']) for r in rows),
        x_chosen_count=sum(1 for r in rows
                           if str(r['vx']['chosen'] or '').startswith('X-')),
        x_rwp_best_count=sum(1 for r in rows
                             if r['x_best_rwp'] and str(r['vx']['chosen'] or '').startswith('X-')
                             and r['x_best_rwp']['model'] == r['vx']['chosen']),
        elapsed_sec=round(time.time() - t0, 1),
        note=('8 条代表谱经生产 fit_spectrum + decide 的 X/VX 池验证；'
              'V-only 同参数预算对照用于零回归；arcpos_results.json 未作为验收依据。'),
    )
    (OUT / 'x_real_spectra.json').write_text(
        json.dumps(dict(summary=summary, spectra=rows), ensure_ascii=False, indent=1),
        encoding='utf-8')
    (OUT / 'x_real_summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print('done', summary, flush=True)


if __name__ == '__main__':
    main()
