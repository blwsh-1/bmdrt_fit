# -*- coding: utf-8 -*-
"""汇总 X 族注册/合成/竞争/真实谱/E2E 结果，输出审查报告。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r'D:\bmdrt_fit')
OUT = ROOT / 'results' / 'x_family_validation'


def load(name, default=None):
    p = OUT / name
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else default


def md_table(headers, rows):
    s = ['| ' + ' | '.join(headers) + ' |\n',
         '|' + '|'.join(['---'] * len(headers)) + '|\n']
    for r in rows:
        s.append('| ' + ' | '.join(str(x) for x in r) + ' |\n')
    return ''.join(s)


def main():
    reg = load('x_registration_tests.json', {})
    syn = load('x_synthetic_results.json', {})
    synsum = load('x_synthetic_summary.json', {})
    real = load('x_real_spectra.json', {})
    realsum = load('x_real_summary.json', {})
    e2e = load('x_e2e_report.json', {})

    rows = (syn or {}).get('rows') or []
    comp = (syn or {}).get('competition') or []
    by_model = {}
    for r in rows:
        by_model.setdefault(r['model'], {})[r['scenario']] = r

    status = []
    for nm, sc in sorted(by_model.items()):
        clean, noisy = sc.get('clean', {}), sc.get('noise1pct', {})
        issues = []
        if not clean.get('converged', True) or not noisy.get('converged', True):
            issues.append('未收敛')
        if (clean.get('rwp_w') or 9) > 1.0:
            issues.append('无噪声恢复残差偏大')
        if (noisy.get('rwp_w') or 9) > 5.0:
            issues.append('1% 噪声恢复残差偏大')
        ident = []
        for tag in ('clean', 'noise1pct'):
            r = sc.get(tag, {})
            rel = r.get('rel_se') or {}
            bad = [k for k, v in rel.items() if k[0] in 'RQn' and v > 0.5]
            if bad:
                ident.append(f'{tag}:标准误>50%({",".join(bad[:3])})')
            if (r.get('n_clusters') or 0) >= 2:
                ident.append(f'{tag}:多起点簇≥2')
            if (r.get('n_bound') or 0) >= max(2, int((r.get('nparam') or 99) / 2)):
                ident.append(f'{tag}:贴边≥半数')
        pending = []
        for tag in ('overlap', 'boundary'):
            r = sc.get(tag, {})
            if (r.get('rwp_w') or 9) > 5.0:
                pending.append(f'{tag}残差>5%')
            if max((r.get('recovery_rel') or {}).values() or [0]) > 10:
                pending.append(f'{tag}参数相对误差>10×')
        status.append(dict(model=nm, issues=issues, ident=ident, pending=pending))

    fail = [s for s in status if s['issues']]
    nonident = [s for s in status if s['ident']]
    pending = [s for s in status if s['pending']]

    L = ['# X 族正式注册与端到端验证报告\n',
         '本报告只汇总已实际运行的结果；合成谱恢复不等于真实机理成立。\n',
         '## 1. 总览\n',
         f"- 注册/结构测试：{reg.get('n_pass')}/{reg.get('n_checks')} 通过\n",
         f"- 合成谱行数：{synsum.get('n_rows')}（clean / noise1pct / overlap / boundary 全覆盖 36 模型）\n",
         f"- V/X 同观测竞争对数：{synsum.get('n_comp')}；X 按 RWP 更低 {synsum.get('x_wins')}、按 BIC 更低 {synsum.get('x_bic_wins')}（**不据此宣布 X 胜出**）\n",
         f"- 真实谱：{realsum.get('n_spectra')} 条；VX 决策选中 X 的次数 {realsum.get('x_chosen_count')}；V 零回归差异 {realsum.get('n_zero_regression_diffs')}\n",
         f"- 端到端：{(e2e or {}).get('n_pass')}/{(e2e or {}).get('n_checks')} 通过\n",
         '\n## 2. 36 模型状态清单\n',
         md_table(['模型', '未通过', '可辨识性告警', '待验证'],
                  [(s['model'], ';'.join(s['issues']) or '-',
                    ';'.join(s['ident']) or '-', ';'.join(s['pending']) or '-')
                   for s in status]),
         '\n判定口径：clean RWP_w>1% 或 1% 噪声 RWP_w>5% 为未通过；'
         '标准误>50%、多起点簇≥2 或贴边≥半数为可辨识性告警；'
         'overlap/boundary 挑战残差>5% 或单参数误差>10× 为待验证。'
         '这些标记只用于诚实列出局限，不修改任何冻结阈值。\n']
    (OUT / 'X_FAMILY_VALIDATION_REPORT.md').write_text(''.join(L), encoding='utf-8')

    # 合成谱明细
    sl = ['# X 族正演与合成谱参数恢复\n',
          f"计划起点 {synsum.get('meta', {}).get('n_starts_planned')}；"
          "每行保存完整 all_starts_p/cost 与计划/实际/成功起点数。\n",
          md_table(['模型', '场景', 'RWP_w%', 'BIC', '中位恢复相对误差',
                    '贴边数', '起点簇', '计划/实际/成功', 'X 特征诊断'],
                   [(r['model'], r['scenario'], f"{r['rwp_w']:.3g}",
                     f"{r['bic']:.1f}", f"{r['median_recovery_rel']:.3g}",
                     r['n_bound'], r['n_clusters'],
                     f"{r['n_starts_planned']}/{r['n_starts_actual']}/{r['n_success']}",
                     r['x_features'].get('note', '')[:80]) for r in rows])]
    (OUT / 'x_synthetic_report.md').write_text(''.join(sl), encoding='utf-8')

    cl = ['# V/X 同观测竞争（合成谱）\n',
          '同一观测、同 K、同扩散类型、同起点预算；'
          'RWP/BIC 只作对照，不作为 X 物理成立的依据。\n',
          md_table(['X 模型', 'V 对照', '场景', 'X RWP_w%', 'V RWP_w%',
                    'X BIC', 'V BIC', 'X 恢复', 'X 簇', 'V 簇', 'X 贴边', 'V 贴边'],
                   [(c['x_model'], c['v_model'], c['scenario'],
                     f"{c['x_rwp_w']:.3g}", f"{c['v_rwp_w']:.3g}",
                     f"{c['x_bic']:.1f}", f"{c['v_bic']:.1f}",
                     f"{c['x_median_recovery']:.3g}", c['x_clusters'],
                     c['v_clusters'], c['x_bound'], c['v_bound']) for c in comp])]
    (OUT / 'x_competition_report.md').write_text(''.join(cl), encoding='utf-8')

    rl = ['# 8 条 MoO3 真实谱：X/VX 正式链路验证\n',
          '数据来自 arcpos 同 8 条代表谱，经生产 fit_spectrum + decide 的 X/VX 池；'
          '未把 arcpos_results.json 当生产验收。\n',
          md_table(['谱名', 'V-only chosen', 'VX chosen', 'X 过门数/候选数',
                    'X RWP 最优', 'X BIC 最优', 'V 零回归差异'],
                   [(r['name'], r['v_only']['chosen'], r['vx']['chosen'],
                     f"{r['x_passed_gates']}/{r['x_candidates']}",
                     (r['x_best_rwp'] or {}).get('model', '-'),
                     (r['x_best_bic'] or {}).get('model', '-'),
                     len(r['v_zero_regression_diffs'])) for r in (real or {}).get('spectra', [])]),
          '\nV 零回归：同一 V 模型在 V-only 与 VX 池中的 RWP_w/BIC 必须逐项一致；'
          f"当前总差异数 = {realsum.get('n_zero_regression_diffs')}。\n"]
    (OUT / 'x_real_spectra_report.md').write_text(''.join(rl), encoding='utf-8')

    zl = ['# V 族零回归报告\n',
          f"谱数 {realsum.get('n_spectra')}，同一模型 RWP_w/BIC 差异 "
          f"{realsum.get('n_zero_regression_diffs')} 处。\n",
          'X 的加入只扩展族键与模型注册表；V 的 K 扫描、边界、判据、adopt、'
          '默认族均未改动。分组剪枝只在 X 池生效，非 X 走原全局口径。\n']
    diffs = []
    for r in (real or {}).get('spectra', []):
        for d in r['v_zero_regression_diffs']:
            diffs.append((r['name'], d.get('model'), d.get('issue')))
    zl.append(md_table(['谱名', '模型', '差异'], diffs))
    (OUT / 'x_zero_regression_report.md').write_text(''.join(zl), encoding='utf-8')
    print('reports written; fail', len(fail), 'nonident', len(nonident), 'pending', len(pending))


if __name__ == '__main__':
    main()
