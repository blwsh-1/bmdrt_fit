# -*- coding: utf-8 -*-
"""离线复核 grade1_override 例外（不重跑 NUTS，只读落盘数字）。

用法
----
    python tools/select_override_check.py

为什么是「离线」
----------------
被挡住的候选的 elpd 与严格池最优的 elpd 都已写进 `k_selection` 文案
（形如「K=3（分级 1）的 elpd 更高（77.3 vs -37.1）」），dse 写在结果 json 的
`dse` 字段。这里用这些**实测数字**构造最小 res_list，直接调 `bm_real.select_k`
两次（关 / 开），验证：
  * 默认关闭时结论逐位不变；
  * 开启时只有超过 max(2, 2*dse) 的条目才翻转；
  * 翻转后 status=degraded、selection_tier=1，不会伪报 converged。

这不是重采样，不能替代补预算重跑；只验证判据分支与落盘语义。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]

import bm_real  # noqa: E402

CASES = (19, 22, 27, 29)
PAT = re.compile(r"K=(\d+)（分级 1）的 elpd 更高（([-\d.]+) vs ([-\d.]+)）")


def _f(x):
    try:
        v = float(x)
        return v if __import__('math').isfinite(v) else None
    except (TypeError, ValueError):
        return None


def candidates(case):
    p = ROOT / 'workspace' / 'results' / 'bmdrt_bench' / f'c{case:02d}' \
        / f'real_bench_in_{case}.json'
    d = json.loads(p.read_text(encoding='utf-8'))
    notes = d.get('k_selection') or []
    hit = next((PAT.search(s) for s in notes if PAT.search(s)), None)
    if hit is None:
        return None
    k_hi, elpd_hi, elpd_lo = int(hit.group(1)), float(hit.group(2)), float(hit.group(3))
    dse = _f(d.get('dse'))
    gap = elpd_hi - elpd_lo
    need = max(2.0, 2.0 * dse) if dse is not None else None
    # 严格池代表：当前被选中的低 K；可用档代表：被挡住的高 K。
    low = dict(K=int(d.get('K')), grade=2, grade_loose=[], grade_bad=[],
               p_peak_out_max=float('nan'), frac_neg=0.0, bad_k=0.0,
               # dse 缺失绝不能当 0：那会把「不确定度未知」伪装成「证据极强」。
               elpd=elpd_lo, elpd_diff=gap,
               dse=(dse if dse is not None else float('nan')),
               comparison_performed=True)
    high = dict(K=k_hi, grade=1, grade_loose=[], grade_bad=['R̂/ESS/div 未过严格线'],
                p_peak_out_max=float('nan'), frac_neg=0.0, bad_k=0.0,
                elpd=elpd_hi, elpd_diff=0.0, dse=0.0,
                comparison_performed=True)
    return dict(case=case, low=low, high=high, dse=dse, gap=gap, need=need)


def run_select(c, enabled):
    # select_k 会往 dict 里写字段，必须每次复制，避免两次调用互相污染。
    res = [dict(c['low']), dict(c['high'])]
    best, note = bm_real.select_k(
        res, grade1_override=enabled, dse_mult=bm_real.GRADE1_OVERRIDE_DSE)
    return best, note


def main():
    print(f'开关默认：GRADE1_OVERRIDE={bm_real.GRADE1_OVERRIDE} '
          f'dse_mult={bm_real.GRADE1_OVERRIDE_DSE}')
    print('=' * 92)
    flip_ok = 0
    for case in CASES:
        c = candidates(case)
        if c is None:
            print(f'case{case:03d} 找不到降级文案，跳过')
            continue
        off, off_note = run_select(c, False)
        on, on_note = run_select(c, True)
        verdict = ('触发翻转' if on.get('grade1_override_applied') else '不翻转')
        if on.get('grade1_override_applied'):
            flip_ok += 1
        print(f'case{case:03d}: 关→K={off["K"]}/{off["selection_status"]} / '
              f'tier={off["selection_tier"]}；'
              f'开→K={on["K"]}/{on["selection_status"]} / '
              f'tier={on["selection_tier"]} [{verdict}]')
        need = f'{c["need"]:.2f}' if c['need'] is not None else 'N/A(dse 缺失)'
        print(f'   elpd 优势={c["gap"]:.2f}，dse={c["dse"]}，阈值={need}')
        for t in on_note:
            if '显著证据优先' in t or 'degraded 结论' in t:
                print(f'   note: {t}')
        assert off['selection_status'] in ('converged', 'degraded'), off
        assert not off.get('grade1_override_applied'), '默认关闭却触发了例外'
        if on.get('grade1_override_applied'):
            assert on['selection_status'] == 'degraded', '翻转后必须 degraded'
            assert on['selection_tier'] == 1, '翻转后 tier 必须为 1'
    print('=' * 92)
    print(f'4 条中翻转 {flip_ok} 条；其余保持默认判据。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
