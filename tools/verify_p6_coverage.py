# -*- coding: utf-8 -*-
"""P6：101 条专项测试集覆盖审查（只读冻结 v2 基准，不重跑、不覆盖）。

输入：reports/bench_101_baseline.json（冻结 v2 基线，commit 1a6fc0b）
      reports/benchmark_manifest.json（真值定义）
输出：tools/p6_coverage_results.json + reports/P6_COVERAGE_REVIEW_2026-12-14.md 的数据源

口径声明（2026-12-14 修订）：
- 本脚本**不运行任何拟合**，只对冻结结果做只读统计；
- "识别正确"指 chosen 与真值拓扑/模型族一致，不等于拟合质量（RWP）；
- 不把拟合成功率当作拓扑识别率；
- **多弧 K 匹配**：只统计 V 族模型（V-K*），非 V 族（T/P/N 等）记为"不可直接评价"，
  不当作 K 识别失败；
- **n 档分组**：按每条谱的每个弧的 n 值展开，多弧谱可进入多个 n 档，不是互斥分类；
- **拓扑分类 vs 拟合质量**：分开报告，真 RC 被选为 RC 但 RWP 高仍算失败。
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_PATH = ROOT / 'reports' / 'bench_101_baseline.json'
MAN_PATH = ROOT / 'reports' / 'benchmark_manifest.json'
BASE = json.load(open(BASE_PATH, encoding='utf-8'))
MAN = json.load(open(MAN_PATH, encoding='utf-8'))
OUT = Path(__file__).resolve().parent / 'p6_coverage_results.json'

# 计算文件哈希（用于真值溯源）
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()

MAN_SHA256 = sha256_file(MAN_PATH)
BASE_SHA256 = sha256_file(BASE_PATH)

results = {x['tag']: x for x in BASE['results']}
syn = {s['tag']: s for s in MAN['spectra']['synthetic']}
lit = {s['tag']: s for s in MAN['spectra']['literature']}
real = {s['tag']: s for s in MAN['spectra']['real']}

report = {}

# ============ 1. 总体覆盖 + 真值溯源 ============
report['overall'] = dict(
    total=len(BASE['results']),
    by_category=BASE['summary'].get('by_category'),
    success=BASE['summary'].get('success'),
    errors=BASE['summary'].get('errors'),
    baseline_commit=BASE['summary'].get('commit'),
    baseline_timestamp=BASE['summary'].get('timestamp'),
    # 真值溯源（2026-12-14 新增）
    manifest_sha256=MAN_SHA256,
    baseline_sha256=BASE_SHA256,
    manifest_path=str(MAN_PATH.relative_to(ROOT)),
    baseline_path=str(BASE_PATH.relative_to(ROOT)),
)

# ============ 2. RC/ZARC 专项（category=synthetic_rc_zarc，C43–C68 共 26 条） ============
# 以 manifest 的 category 字段为准，不靠编号区间猜测。
rcz_tags = sorted(t for t, s in syn.items()
                  if s.get('category') == 'synthetic_rc_zarc')

# 真值快照（2026-12-14 新增：可审查的真值定义）
truth_snapshot = {}
for t in rcz_tags:
    s = syn[t]
    truth = s.get('truth', {})
    truth_snapshot[t] = dict(
        tag=t,
        category=s.get('category'),
        K=truth.get('K'),
        n_values=truth.get('n_values', []),
        diff=truth.get('diff', 'none'),
        # 其他真值字段（如有）
        arc_layout=truth.get('arc_layout'),
        arc_spacing=truth.get('arc_spacing'),
        noise_settings=truth.get('noise_settings'),
    )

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
    chosen_family = None  # 新增：模型族判定
    if chosen:
        import re
        # 判断模型族：V-*, X-*, T*, P*, N* 等
        if chosen.startswith('V-'):
            chosen_family = 'V'
        elif chosen.startswith('X-'):
            chosen_family = 'X'
        elif chosen.startswith('T'):
            chosen_family = 'T'
        elif chosen.startswith('P'):
            chosen_family = 'P'
        elif chosen.startswith('N'):
            chosen_family = 'N'
        else:
            chosen_family = 'other'

        mk = re.search(r'K(\d)', chosen)
        chosen_K = int(mk.group(1)) if mk else None
        chosen_diff = 'W' if chosen.endswith('-W') else (
            'Ws' if chosen.endswith('-Ws') else (
                'Wo' if chosen.endswith('-Wo') else 'none'))

    # 识别判定（拓扑族层面）：K 与扩散一致即视为拓扑识别正确；
    # RC vs ZARC 单独看（真值 n=1.0 期望 RC，n<1.0 期望 ZARC/CPE）
    # 2026-12-14 修订：非 V 族模型的 K 匹配记为"不可评价"，不算失败
    if chosen_family == 'V':
        k_ok = (chosen_K == K) if chosen_K is not None else None
        k_evaluable = True
    else:
        k_ok = None  # 不可评价
        k_evaluable = False

    diff_ok = (chosen_diff == diff)

    # 拟合质量判定（2026-12-14 新增）：RWP < 2% 为优秀，2-5% 为可接受，>5% 为失败
    rwp = r.get('rwp_w')
    fit_quality = None
    if rwp is not None:
        if rwp < 2.0:
            fit_quality = 'excellent'
        elif rwp < 5.0:
            fit_quality = 'acceptable'
        else:
            fit_quality = 'poor'

    rcz_rows.append(dict(
        tag=t, truth_n=tn, truth_K=K, truth_diff=diff,
        chosen=chosen, chosen_K=chosen_K, chosen_diff=chosen_diff,
        chosen_family=chosen_family,  # 新增
        fitted_n=fitted_n, rwp_w=rwp,
        k_match=k_ok, k_evaluable=k_evaluable,  # 修订
        diff_match=diff_ok,
        is_rc_chosen=bool(chosen and chosen.endswith('-RC')),
        fit_quality=fit_quality,  # 新增
    ))

report['rc_zarc_special'] = dict(
    n_cases=len(rcz_rows),
    rows=rcz_rows,
    truth_snapshot=truth_snapshot,  # 新增：真值快照
    # 修订：只统计 V 族模型的 K 匹配
    v_family_k_evaluable=[x['tag'] for x in rcz_rows if x['k_evaluable']],
    v_family_k_match=[x['tag'] for x in rcz_rows if x['k_match']],
    non_v_family_not_evaluable=[x['tag'] for x in rcz_rows
                                if not x['k_evaluable']],
    diff_match_count=sum(1 for x in rcz_rows if x['diff_match']),
)

# ============ 3. n 档分组统计（2026-12-14 修订：说明非互斥） ============
by_n = defaultdict(list)
for x in rcz_rows:
    for nv in x['truth_n']:
        by_n[f'n={nv}'].append(x)
n_group_stats = {}
for k in sorted(by_n, key=lambda s: float(s.split('=')[1])):
    rows = by_n[k]
    n_group_stats[k] = dict(
        count=len(rows),
        # 修订：明确说明这是"包含该 n 值弧的谱数"，不是互斥分组
        note='包含该 n 值弧的谱数（多弧谱可进入多个 n 档）',
        tags=[x['tag'] for x in rows],
        chosen_dist=dict(Counter(x['chosen'] for x in rows)),
        rc_chosen_count=sum(1 for x in rows if x['is_rc_chosen']),
        zarc_chosen_count=sum(1 for x in rows
                               if x['chosen'] and 'ZARC' in x['chosen']),
    )
report['by_n_group'] = n_group_stats
report['by_n_group_interpretation'] = (
    'n 档统计按每条谱的每个弧的 n 值展开。多弧案例（如 K=2）会同时进入多个 n 档。'
    '各档的"条数"是包含该 n 值弧的谱数，不能相加后当作 26 条互斥分组。'
)

# ============ 4. n=.98/.99 专项分析（2026-12-14 修订：分离拓扑分类与拟合质量） ============
high_n = [x for x in rcz_rows
          if any(nv >= 0.98 for nv in x['truth_n']) and x['truth_K'] == 1]
hn_analysis = []
for x in high_n:
    # 拓扑分类判定
    topo_class = None
    if x['is_rc_chosen']:
        topo_class = 'RC'
    elif x['chosen'] and 'ZARC' in x['chosen']:
        topo_class = 'ZARC'
    else:
        topo_class = 'other'

    # 拟合质量判定
    fit_quality = x.get('fit_quality')
    # 真值 n：只有真 RC（单弧且真值 n==1.0）才允许"选成 RC"算拓扑正确。
    # 2026-12-14 复审修订：原判定只看 topo_class=='RC' 与拟合质量，未查真值 n，
    # 导致 C56（真值 n=0.99 被选成 V-K1-RC）被误记为"真 RC 被选为 RC"→ success=True。
    truth_n_val = x['truth_n'][0] if x.get('truth_n') else None
    is_true_rc = (x.get('truth_K') == 1 and truth_n_val is not None
                  and abs(float(truth_n_val) - 1.0) < 1e-12)

    # 综合判定：拓扑正确且拟合质量可接受才算成功
    # 真值 n>=0.98 期望 ZARC/CPE；选 RC 只有真值确为 RC（n=1.0）才算拓扑正确，
    # 否则（真值 n<1 的 CPE）属"近理想 CPE 被降为 RC"→ 拓扑失败。
    if topo_class == 'RC' and is_true_rc and fit_quality in ('acceptable', 'excellent'):
        # 真 RC（n=1.0）被选为 RC 且拟合好
        success = True
        note = '真 RC 被选为 RC，拟合质量可接受'
    elif topo_class == 'RC' and is_true_rc and fit_quality == 'poor':
        # 真 RC 被选为 RC 但拟合差
        success = False
        note = '真 RC 被选为 RC，但 RWP 超标（拟合质量差）'
    elif topo_class == 'RC' and not is_true_rc:
        # 真值 n<1 的 CPE 被选成 RC → 拓扑失败（拟合质量另行报告）
        success = False
        note = ('近理想 CPE（n=' + str(truth_n_val) + '）被选成 RC → 拓扑失败；'
                '拟合质量=' + str(fit_quality))
    elif topo_class == 'ZARC':
        # 保留 ZARC（真值 n>=0.98 期望 ZARC）
        success = True
        note = '近理想 CPE 保留为 ZARC（未降维）'
    else:
        success = False
        note = f'拓扑分类为 {topo_class}，不符合期望'

    # 拟合质量是否可接受（独立于拓扑），供报告分列
    quality_ok = fit_quality in ('acceptable', 'excellent')

    hn_analysis.append(dict(
        tag=x['tag'], truth_n=x['truth_n'], chosen=x['chosen'],
        is_rc=x['is_rc_chosen'],
        fitted_n=x['fitted_n'], rwp_w=x['rwp_w'],
        topo_class=topo_class,
        fit_quality=fit_quality,
        is_true_rc=is_true_rc,
        quality_ok=quality_ok,
        success=success,
        note=note,
    ))

# 分离统计：拓扑分类 vs 拟合质量
hn_rc_chosen = [x for x in hn_analysis if x['is_rc']]
hn_zarc_kept = [x for x in hn_analysis
                if x['chosen'] and 'ZARC' in x['chosen']]
hn_other = [x for x in hn_analysis
            if not x['is_rc'] and not (x['chosen'] and 'ZARC' in x['chosen'])]

# 拟合质量统计
hn_fit_excellent = [x for x in hn_analysis if x['fit_quality'] == 'excellent']
hn_fit_acceptable = [x for x in hn_analysis if x['fit_quality'] == 'acceptable']
hn_fit_poor = [x for x in hn_analysis if x['fit_quality'] == 'poor']

report['high_n_098_099'] = dict(
    cases=hn_analysis,
    # 拓扑分类统计
    rc_chosen=[x['tag'] for x in hn_rc_chosen],
    zarc_kept=[x['tag'] for x in hn_zarc_kept],
    other=[x['tag'] for x in hn_other],
    # 拟合质量统计（2026-12-14 新增）
    fit_quality_excellent=[x['tag'] for x in hn_fit_excellent],
    fit_quality_acceptable=[x['tag'] for x in hn_fit_acceptable],
    fit_quality_poor=[x['tag'] for x in hn_fit_poor],
    # 综合判定
    success=[x['tag'] for x in hn_analysis if x['success']],
    failure=[x['tag'] for x in hn_analysis if not x['success']],
    interpretation_note=(
        '拓扑分类与拟合质量分开报告。真 RC 被选为 RC 但 RWP>5% 仍算失败。'
        '近理想 CPE（n>=0.98）保留为 ZARC 视为拓扑正确，但需检查拟合质量。'
    ),
)

# ============ 5. 多弧与混合拓扑（2026-12-14 修订：区分 V 族/非 V 族） ============
multi = [x for x in rcz_rows if x['truth_K'] and x['truth_K'] >= 2]

# 分离 V 族和非 V 族
multi_v_family = [x for x in multi if x['chosen_family'] == 'V']
multi_non_v = [x for x in multi if x['chosen_family'] != 'V']

report['multi_arc'] = dict(
    # 总体统计
    n_multi=len(multi),
    # V 族可评价分母
    v_family_evaluable=[dict(
        tag=x['tag'], truth_n=x['truth_n'], truth_K=x['truth_K'],
        chosen=x['chosen'], chosen_K=x['chosen_K'],
        k_match=x['k_match'], fitted_n=x['fitted_n'], rwp_w=x['rwp_w'],
        fit_quality=x['fit_quality'],
    ) for x in multi_v_family],
    v_family_k_match_count=len([x for x in multi_v_family if x['k_match']]),
    v_family_k_mismatch_count=len([x for x in multi_v_family
                                   if x['k_match'] is False]),
    # 非 V 族（K 不可直接评价）
    non_v_family_not_evaluable=[dict(
        tag=x['tag'], truth_n=x['truth_n'], truth_K=x['truth_K'],
        chosen=x['chosen'], chosen_family=x['chosen_family'],
        note='非 V 族模型，K 编码不适用，不能评价 V 族 K 识别能力',
    ) for x in multi_non_v],
    # 明确说明
    interpretation_note=(
        '多弧 K 匹配统计仅针对 V 族模型。非 V 族（T/P/N 等）选中时，'
        '不能用 V-K 编码评价其弧数识别是否正确。'
        '当前 V 族可评价分母为 '
        f'{len(multi_v_family)} 条，其中 K 匹配 {len([x for x in multi_v_family if x["k_match"]])} 条。'
        '不能将"非 V 族选中"解释为"K 识别失败"。'
    ),
)

mixed_diff = [x for x in rcz_rows if x['truth_diff'] != 'none']
report['mixed_diffusion'] = dict(
    cases=[dict(tag=x['tag'], truth_diff=x['truth_diff'],
                chosen=x['chosen'], chosen_diff=x['chosen_diff'])
           for x in mixed_diff],
    diff_match=[x['tag'] for x in mixed_diff if x['diff_match']],
    # 新增：Ws/Wo 覆盖缺口说明
    coverage_gap_note=(
        '当前 RC/ZARC 专项中，扩散真值仅包含 W（半无限），'
        '未覆盖 Ws（传输型）和 Wo（阻塞型）的混合拓扑。'
        '这是已知的覆盖缺口。'
    ),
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

# ============ 8. 覆盖缺口总结（2026-12-14 新增） ============
report['coverage_gaps'] = dict(
    # 已确认的覆盖缺口
    confirmed_gaps=[
        'K=3/K=4 的 RC/ZARC 专项未覆盖',
        'Ws/Wo 扩散干扰真值专项未覆盖（仅有 W）',
        '弧重叠的专项真值标记未覆盖',
        '多弧混合 RC/ZARC 逐弧降维未被有效验证',
    ],
    # 多弧 K 匹配的正确解读
    multi_arc_k_interpretation=(
        '多弧 K=2 专项有 5 条（C59-C62, C64），其中只有 C64 进入 V 族并正确匹配 K=2。'
        '其余 4 条（C59-C62）选中非 V 族模型（T/P/N），K 无法直接评价。'
        '真正的缺口不是"已经证明 K=2 识别失败"，而是现有基线没有提供足够的 '
        'V 族内部多弧竞争结果，无法评价 V 族多弧识别能力。'
    ),
    # 建议
    recommendations=[
        '在后续基线中增加 V 族多弧混合拓扑案例',
        '增加 K=3/K=4 的 RC/ZARC 专项',
        '增加 Ws/Wo 扩散干扰的真值标记',
        '增加弧重叠的专项真值',
    ],
)

# ============ 汇总输出 ============
OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')

# 控制台摘要
print('=== P6 覆盖审查摘要（只读冻结 v2 基准，2026-12-14 修订版） ===')
print(f"总条数: {report['overall']['total']}  "
      f"分类: {report['overall']['by_category']}")
print(f"Manifest SHA256: {MAN_SHA256[:16]}...")
print(f"Baseline SHA256: {BASE_SHA256[:16]}...")
print()
print(f"RC/ZARC 专项: {report['rc_zarc_special']['n_cases']} 条")
print(f"  V 族 K 可评价: {len(report['rc_zarc_special']['v_family_k_evaluable'])} 条")
print(f"  V 族 K 匹配: {len(report['rc_zarc_special']['v_family_k_match'])} 条")
print(f"  非 V 族不可评价: {len(report['rc_zarc_special']['non_v_family_not_evaluable'])} 条")
print(f"  扩散匹配: {report['rc_zarc_special']['diff_match_count']} 条")
print()
print('n 档分组（非互斥，多弧谱可进入多个档）:')
for k, v in n_group_stats.items():
    print(f"  {k}: {v['count']} 条  RC={v['rc_chosen_count']} "
          f"ZARC={v['zarc_chosen_count']}")
print()
hn = report['high_n_098_099']
print(f"n>=0.98 专项: {len(hn['cases'])} 条")
print(f"  拓扑分类: RC={hn['rc_chosen']}  ZARC={hn['zarc_kept']}  其他={hn['other']}")
print(f"  拟合质量: 优秀={hn['fit_quality_excellent']}  "
      f"可接受={hn['fit_quality_acceptable']}  差={hn['fit_quality_poor']}")
print(f"  综合成功: {hn['success']}  失败: {hn['failure']}")
print()
ma = report['multi_arc']
print(f"多弧 K=2 专项: {ma['n_multi']} 条")
print(f"  V 族可评价: {len(ma['v_family_evaluable'])} 条  "
      f"K 匹配: {ma['v_family_k_match_count']} 条")
print(f"  非 V 族不可评价: {len(ma['non_v_family_not_evaluable'])} 条")
print()
print('覆盖缺口:')
for gap in report['coverage_gaps']['confirmed_gaps']:
    print(f"  - {gap}")
print()
print(f"输出: {OUT}")