# -*- coding: utf-8 -*-
"""LS vs bmdrt 合成谱命中对照表（同一批谱：同 make_spectrum 同 seed）。

为什么单独写一个脚本
--------------------
`ls_bench.py` / `ls_bench_bayes.py` 各自的 `report()` 都把**未完成的条目**
（MemoryError / crash / timeout）算进命中率分母，于是
「bmdrt 的 K1 命中 91.7%」会被读成「判据在 K=1 上会错」——实际那 1 条是
NUTS 采样把 JAX 预分配池吃干净后崩掉，跟判据无关。

本脚本的口径：
  * 分母 = **有有效判定**的条数（status ∈ {converged, ...} 且 K_got 非空）
  * 未完成（err 非空 / K_got 为 None）**单列**，不进命中率，也不进耗时中位
  * 时段/内存失败归因单独打出来，不让它污染算法结论

用法
----
    python tools/bench_compare.py                # 读两边已落盘的行文件
    python tools/bench_compare.py --md out.md    # 顺便写 Markdown 表
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BMD_ROWS = ROOT / 'reports' / 'bmdrt_bench_rows'
LS_CSV = ROOT / 'reports' / 'ls_bench_rows.csv'

OK_STATUS = {'converged', 'max_tree_depth', 'divergent'}   # 有判定即算完成


def load_bmd():
    rows = []
    for p in sorted(glob.glob(str(BMD_ROWS / 'case*.json'))):
        try:
            rows.append(json.loads(Path(p).read_text(encoding='utf-8')))
        except Exception:
            continue
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df['algo'] = 'bmdrt'
    # 未完成判定：K_got 空 或 err 非空 或 status 不在完成集
    df['done'] = (df['K_got'].notna()
                  & df['err'].isna()
                  & df['status'].isin(OK_STATUS))
    return _add_group(df.sort_values('case').reset_index(drop=True))


def load_ls():
    if not LS_CSV.exists():
        return pd.DataFrame()
    df = pd.read_csv(LS_CSV)
    df['algo'] = 'LS'
    # ls_bench 的行文件没有 case 列，靠行序（= build_cases 的全局编号）对齐；
    # bmdrt 那边是 1-based 的 case 号，所以 +1 才同号。
    df['case'] = np.arange(1, len(df) + 1)
    # ls_bench 不落 diff_ok，用 diff_got/diff_true 现算（两列都是 'none'/'W'/'Ws'）
    if 'diff_ok' not in df:
        df['diff_ok'] = (df['diff_got'].astype(str)
                         == df['diff_true'].astype(str))
    df['done'] = df['K_got'].notna()
    df['err'] = None
    return _add_group(df)


def _add_group(df):
    """把扩散用例从 K 分组里拆出来，避免「LS K=1 有 14 条、bmdrt 只有 12 条」
    这种因 case37–40 还没跑到造成的假分歧。"""
    dt = df['diff_true'].astype(str).str.lower()
    has_w = ~dt.isin(['none', 'nan', '', 'false'])
    df['grp'] = ('K=' + df['K_true'].astype(int).astype(str)
                 + np.where(has_w, '+W', ''))
    return df


def summarize(df, name):
    d = df[df['done']]
    n_all, n_ok = len(df), len(d)
    out = dict(algo=name, n_all=n_all, n_done=n_ok, n_miss=n_all - n_ok)
    if n_ok:
        both = (d['K_ok'] & d['diff_ok'])
        out.update(
            K_ok=float(d['K_ok'].mean()),
            diff_ok=float(d['diff_ok'].mean()),
            both_ok=float(both.mean()),
            med_s=float(d['secs'].median()),
            mean_s=float(d['secs'].mean()),
            total_s=float(d['secs'].sum()),
        )
        kd = d['K_got'] - d['K_true']
        out.update(low=int((kd < 0).sum()), high=int((kd > 0).sum()),
                   even=int((kd == 0).sum()))
    return out


def by_k(df):
    d = df[df['done']].copy()
    g = d.groupby('grp').agg(
        n=('K_ok', 'size'), K_ok=('K_ok', 'mean'),
        diff_ok=('diff_ok', 'mean'), med_s=('secs', 'median'))
    return g


def by_layout(df):
    d = df[df['done']].copy()
    g = d.groupby(['grp', 'layout']).agg(
        n=('K_ok', 'size'), K_ok=('K_ok', 'mean'),
        diff_ok=('diff_ok', 'mean'), med_s=('secs', 'median'))
    return g


def pair_matrix(ls, bm):
    """逐条配对：同 case 编号即同一条谱。"""
    if ls.empty or bm.empty:
        return pd.DataFrame()
    a = ls[['case', 'K_true', 'layout', 'noise', 'done', 'K_ok', 'diff_ok',
            'secs', 'K_got']].rename(
        columns={'done': 'ls_done', 'K_ok': 'ls_K', 'diff_ok': 'ls_D',
                 'secs': 'ls_s', 'K_got': 'ls_Kgot'})
    b = bm[['case', 'done', 'K_ok', 'diff_ok', 'secs', 'K_got']].rename(
        columns={'done': 'bm_done', 'K_ok': 'bm_K', 'diff_ok': 'bm_D',
                 'secs': 'bm_s', 'K_got': 'bm_Kgot'})
    m = a.merge(b, on='case', how='outer').sort_values('case')
    # 外连接会引入 NaN，布尔取反在 object/float 列上直接 ~ 会炸；先两种都补 False
    for c in ('ls_K', 'bm_K', 'ls_D', 'bm_D', 'ls_done', 'bm_done'):
        if c in m:
            m[c] = m[c].astype('boolean').fillna(False).astype(bool)
    m['winner'] = np.select(
        [m.ls_K & ~m.bm_K, ~m.ls_K & m.bm_K,
         m.ls_K & m.bm_K, ~m.ls_K & ~m.bm_K],
        ['LS', 'bmdrt', 'tie(ok)', 'tie(bad)'], default='n/a')
    # 只有一边有判定的配对标 'n/a'，胜负统计要把它剔掉，否则「LS 独对 6 条」
    # 其实全是 bmdrt 还没跑到（K_got 为 NaN）的 case。
    m.loc[~(m.ls_done & m.bm_done), 'winner'] = 'n/a'
    return m


def render_md(sp, kg_ls, kg_bm, lg, pm):
    L = []
    L.append('## 总览（分母只含"有有效判定"的条目）\n')
    L.append('| 算法 | 总条数 | 有效判定 | 未完成 | K 命中 | 扩散档命中 | 双命中 | 单条中位耗时 | 总耗时 |')
    L.append('|---|---|---|---|---|---|---|---|---|')
    for r in sp:
        if r['n_done'] == 0:
            L.append(f"| {r['algo']} | {r['n_all']} | 0 | {r['n_miss']} | — | — | — | — | — |")
            continue
        L.append(f"| {r['algo']} | {r['n_all']} | {r['n_done']} | {r['n_miss']} | "
                 f"{r['K_ok']:.1%} | {r['diff_ok']:.1%} | {r['both_ok']:.1%} | "
                 f"{r['med_s']:.0f}s | {r['total_s']/60:.0f} min |")
    L.append('\n## 按真值 K\n')
    L.append('| 算法 | K_true | n | K 命中 | 扩散档命中 | 中位耗时 |')
    L.append('|---|---|---|---|---|---|')
    for nm, g in (('LS', kg_ls), ('bmdrt', kg_bm)):
        for k, r in g.iterrows():
            L.append(f"| {nm} | {k} | {int(r['n'])} | {r['K_ok']:.1%} | "
                     f"{r['diff_ok']:.1%} | {r['med_s']:.0f}s |")
    L.append('\n## 按真值 K × 布局\n')
    L.append('| 算法 | K_true | layout | n | K 命中 | 扩散档命中 | 中位耗时 |')
    L.append('|---|---|---|---|---|---|---|')
    for nm, g in (('LS', lg[0]), ('bmdrt', lg[1])):
        for (k, lay), r in g.iterrows():
            L.append(f"| {nm} | {k} | {lay} | {int(r['n'])} | {r['K_ok']:.1%} | "
                     f"{r['diff_ok']:.1%} | {r['med_s']:.0f}s |")
    if not pm.empty:
        w = pm.winner.value_counts().to_dict()
        L.append('\n## 逐条配对胜负\n')
        L.append(f'- LS 独对：{w.get("LS", 0)} 条')
        L.append(f'- bmdrt 独对：{w.get("bmdrt", 0)} 条')
        L.append(f'- 都对：{w.get("tie(ok)", 0)} 条')
        L.append(f'- 都错：{w.get("tie(bad)", 0)} 条')
    return '\n'.join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--md', default=None, help='Markdown 输出路径')
    args = ap.parse_args()

    ls, bm = load_ls(), load_bmd()
    sp, kgs, lgs = [], [], []
    for nm, df in (('LS', ls), ('bmdrt', bm)):
        if df.empty:
            sp.append(dict(algo=nm, n_all=0, n_done=0, n_miss=0))
            kgs.append(pd.DataFrame())
            lgs.append(pd.DataFrame())
            continue
        sp.append(summarize(df, nm))
        kgs.append(by_k(df))
        lgs.append(by_layout(df))

    print('=' * 78)
    print('LS vs bmdrt 合成谱命中对照（同批谱，同 seed）')
    print('=' * 78)
    for r in sp:
        print(f"\n[{r['algo']}] 总 {r['n_all']} 条，有效判定 {r['n_done']}，"
              f"未完成 {r['n_miss']}")
        if r['n_done']:
            print(f"  K 命中 {r['K_ok']:.1%}  扩散档 {r['diff_ok']:.1%}  "
                  f"双命中 {r['both_ok']:.1%}")
            print(f"  单条中位 {r['med_s']:.0f}s（总 {r['total_s']/60:.0f} min）"
                  f"  K 低估 {r['low']} / 相等 {r['even']} / 高估 {r['high']}")
    for nm, df, g, lg in (('LS', ls, kgs[0], lgs[0]),
                          ('bmdrt', bm, kgs[1], lgs[1])):
        if g.empty:
            continue
        print(f'\n--- {nm} 按真值分组（扩散单独成行） ---')
        print(g.round(3).to_string())
        print(f'--- {nm} 按 分组 × 布局 ---')
        print(lg.round(3).to_string())

    # 未完成条目逐条列出（归因，不参与命中率）
    for nm, df in (('LS', ls), ('bmdrt', bm)):
        if df.empty or 'done' not in df:
            continue
        bad = df[~df['done']]
        if len(bad):
            print(f'\n--- {nm} 未完成 {len(bad)} 条（不进分母）---')
            for _, r in bad.iterrows():
                print(f"  case{int(r['case']):03d} K_true={int(r['K_true'])} "
                      f"{r['layout']} n={r['noise']*100:.1f}% "
                      f"status={r['status']} err={str(r.get('err'))[:70]}")

    pm = pair_matrix(ls, bm)
    if not pm.empty:
        print('\n--- 逐条配对胜负 ---')
        print(pm.winner.value_counts().to_string())
        diff = pm[pm.ls_K != pm.bm_K]
        # 只在一边跑过（bmdrt 还没轮到）不算「结论不同」，必须两边都有判定
        diff = diff[diff.ls_done & diff.bm_done]
        if len(diff):
            print('\n两边结论不同的条目：')
            for _, r in diff.iterrows():
                print(f"  case{int(r['case']):03d} K_true={int(r['K_true'])} "
                      f"{r['layout']} n={r['noise']*100:.1f}%: "
                      f"LS K={r['ls_Kgot']}({'✓' if r['ls_K'] else '✗'}) "
                      f"{r['ls_s']:.0f}s | bmdrt K={r['bm_Kgot']}"
                      f"({'✓' if r['bm_K'] else '✗'}) {r['bm_s']:.0f}s")

    if args.md:
        Path(args.md).write_text(render_md(sp, kgs[0], kgs[1], lgs, pm),
                                 encoding='utf-8')
        print(f'\nMarkdown 写到 {args.md}')
    if not pm.empty:
        out = ROOT / 'reports' / 'bench_compare_pairs.csv'
        pm.to_csv(out, index=False, encoding='utf-8-sig')
        print(f'配对明细：{out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
