# -*- coding: utf-8 -*-
"""P6：101 条专项测试集覆盖审查（只读冻结 v2 基准，不重跑、不覆盖）。

输入：reports/bench_101_baseline.json（冻结 v2 基线，commit 1a6fc0b）
      reports/benchmark_manifest.json（真值定义）
输出：tools/p6_coverage_results.json + reports/P6_COVERAGE_REVIEW_2026-12-14.md 的数据源

口径声明：
- 本脚本**不运行任何拟合**，只对冻结结果做只读统计；
- "识别正确"指 chosen 与真值拓扑/模型族一致，不等于拟合质量（RWP）；
- 不把拟合成功率当作拓扑识别率。
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = json.load(open(ROOT / 'reports' / 'bench_101_baseline.json', encoding='utf-8'))
MAN = json.load(open(ROOT / 'reports' / 'benchmark_manifest.json', encoding='utf-8'))
OUT = Path(__file__).resolve().parent / 'p6_coverage_results.json'

results = {x['tag']: x for x in BASE['results']}
syn = {s['tag']: s for s in MAN['spectra']['synthetic']}
lit = {s['tag']: s for s in MAN['spectra']['literature']}
real = {s['tag']: s for s in MAN['spectra']['real']}

report = {}

# ============ 1. 总体覆盖 ============
report['overall'] = dict(
    total=len(BASE['results']),
    by_category=BASE['summary'].get('by_category'),
    success=BASE['summary'].get('success'),
    errors=BASE['summary'].get('errors'),
    baseline_commit=BASE['summary'].get('commit'),
    baseline_timestamp=BASE['summary'].get('timestamp'),
)

# ============ 2. RC/ZARC 专项（category=synthetic_rc_zarc，C43–C68 共 26 条） ============
# 以 manifest 的 category 字段为准，不靠编号区间猜测。
rcz_tags = sorted(t for t, s in syn.items()
                  if s.get('category') == 'synthetic_rc_zarc')
rcz_rows = []
for t in rcz_tags:
    truth = syn[t].get('truth', {})
    r = results.get(t, {})
    tn = truth.get('n_values', [])
    K = truth.get('K')
    diff = truth.get('diff', 'none')
    chosen = r.get('chosen')
    fitted_n = r.get('fitted_n') or []
    # 拓扑族判定：chosen 是否与真值 K/扩散一致
    chosen_K = None
    chosen_diff = 'none'
    if chosen:
        import re
        mk = re.search(r'K(\d)', chosen)
        chosen_K = int(mk.group(1)) if mk else None
        chosen_diff = 'W' if chosen.endswith('-W') else (
            'Ws' if chosen.endswith('-Ws') else (
                'Wo' if chosen.endswith('-Wo') else 'none'))
    # 识别判定（拓扑族层面）：K 与扩散一致即视为拓扑识别正确；
    # RC vs ZARC 单独看（真值 n=1.0 期望 RC，n<1.0 期望 ZARC/CPE）
    k_ok = (chosen_K == K) if chosen_K is not None else None
    diff_ok = (chosen_diff == diff)
    rcz_rows.append(dict(
        tag=t, truth_n=tn, truth_K=K, truth_diff=diff,
        chosen=chosen, chosen_K=chosen_K, chosen_diff=chosen_diff,
        fitted_n=fitted_n, rwp_w=r.get('rwp_w'),
        k_match=k_ok, diff_match=diff_ok,
        is_rc_chosen=bool(chosen and chosen.endswith('-RC')),
    ))
report['rc_zarc_special'] = dict(
    n_cases=len(rcz_rows),
    rows=rcz_rows,
    k_match_count=sum(1 for x in rcz_rows if x['k_match']),
    diff_match_count=sum(1 for x in rcz_rows if x['diff_match']),
)

# ============ 3. n 档分组统计 ============
by_n = defaultdict(list)
for x in rcz_rows:
    for nv in x['truth_n']:
        by_n[f'n={nv}'].append(x)
n_group_stats = {}
for k in sorted(by_n, key=lambda s: float(s.split('=')[1])):
    rows = by_n[k]
    n_group_stats[k] = dict(
        count=len(rows),
        tags=[x['tag'] for x in rows],
        chosen_dist=dict(Counter(x['chosen'] for x in rows)),
        rc_chosen_count=sum(1 for x in rows if x['is_rc_chosen']),
        zarc_chosen_count=sum(1 for x in rows
                               if x['chosen'] and 'ZARC' in x['chosen']),
    )
report['by_n_group'] = n_group_stats

# ============ 4. n=.98/.99 专项分析 ============
high_n = [x for x in rcz_rows
          if any(nv >= 0.98 for nv in x['truth_n']) and x['truth_K'] == 1]
hn_analysis = []
for x in high_n:
    hn_analysis.append(dict(
        tag=x['tag'], truth_n=x['truth_n'], chosen=x['chosen'],
        is_rc=x['is_rc_chosen'],
        fitted_n=x['fitted_n'], rwp_w=x['rwp_w'],
        note='近理想CPE(n>=0.98)是否被降维为RC'))
report['high_n_098_099'] = dict(
    cases=hn_analysis,
    rc_chosen=[x['tag'] for x in hn_analysis if x['is_rc']],
    zarc_kept=[x['tag'] for x in hn_analysis
               if x['chosen'] and 'ZARC' in x['chosen']],
    other=[x['tag'] for x in hn_analysis
           if not x['is_rc'] and not (x['chosen'] and 'ZARC' in x['chosen'])],
)

# ============ 5. 多弧与混合拓扑 ============
multi = [x for x in rcz_rows if x['truth_K'] and x['truth_K'] >= 2]
report['multi_arc'] = dict(
    cases=[dict(tag=x['tag'], truth_n=x['truth_n'], truth_K=x['truth_K'],
                chosen=x['chosen'], fitted_n=x['fitted_n'])
           for x in multi],
    n_multi=len(multi),
    k_match=[x['tag'] for x in multi if x['k_match']],
)
mixed_diff = [x for x in rcz_rows if x['truth_diff'] != 'none']
report['mixed_diffusion'] = dict(
    cases=[dict(tag=x['tag'], truth_diff=x['truth_diff'],
                chosen=x['chosen'], chosen_diff=x['chosen_diff'])
           for x in mixed_diff],
    diff_match=[x['tag'] for x in mixed_diff if x['diff_match']],
)

# ============ 6. 全 101 条 chosen 分布（拟合成功率 ≠ 识别率） ============
all_chosen = Counter(x.get('chosen') for x in BASE['results'])
report['all_101_chosen_dist'] = dict(all_chosen)
report['all_101_fit_success'] = dict(
    success=BASE['summary'].get('success'),
    note='success 仅指拟合流程跑通，不代表拓扑识别正确')

# ============ 7. 边界案例（来自冻结 JSON 的 boundary_cases） ============
report['boundary_cases_frozen'] = BASE['summary'].get('rc_zarc_analysis', {}).get(
    'boundary_cases', [])
report['high_n_fitted_frozen'] = BASE['summary'].get('rc_zarc_analysis', {}).get(
    'high_n_fitted', [])

# ============ 汇总输出 ============
OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')

# 控制台摘要
print('=== P6 覆盖审查摘要（只读冻结 v2 基准） ===')
print(f"总条数: {report['overall']['total']}  "
      f"分类: {report['overall']['by_category']}")
print(f"RC/ZARC 专项: {report['rc_zarc_special']['n_cases']} 条  "
      f"K匹配: {report['rc_zarc_special']['k_match_count']}  "
      f"扩散匹配: {report['rc_zarc_special']['diff_match_count']}")
print('n 档分组:')
for k, v in n_group_stats.items():
    print(f"  {k}: {v['count']} 条  RC={v['rc_chosen_count']} "
          f"ZARC={v['zarc_chosen_count']}  chosen={v['chosen_dist']}")
hn = report['high_n_098_099']
print(f"n>=0.98 专项: RC降维={hn['rc_chosen']}  ZARC保留={hn['zarc_kept']}  "
      f"其他={hn['other']}")
print(f"多弧: {report['multi_arc']['n_multi']} 条  K匹配={report['multi_arc']['k_match']}")
print(f"输出: {OUT}")