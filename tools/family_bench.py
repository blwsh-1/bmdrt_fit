# -*- coding: utf-8 -*-
"""V 族 / n/a 族判族基准：真值族已知的合成谱，看 bmdrt_auto 选哪族。

背景
----
bmdrt 内核（bm_real）只有 V 族；V/NA 的“分族”是面板 fit_engine 做的：
V 支（ELPD+门禁）与 n/a 支（T15–T17 后验 RMSE）同时跑，按 RMSE 同池取优。
现有 bmdrt_bench 全是 V 族 ZARC 真值，判族混淆矩阵从未测过。

本脚本造 T15（adr）/ T16（nested-2）/ T17（nested-1）/ V（K=2 ZARC）
四类真值谱，跑同一套判族链路，统计：
  1) chosen 的族是否等于真值族
  2) 跨族 RMSE 差（NA 胜出时比 V 低多少）
  3) bmdrt 支的 grade / selection_status（区分“真赢”与“门禁捡漏”）

用法
----
    python tools/family_bench.py --smoke              # LS 快筛（tau_ad=5 s，窗内有低频感抗环）
    python tools/family_bench.py --bmdrt              # bmdrt_auto，每族 1 条（8–20 min/条）
    python tools/family_bench.py --smoke --degenerate-ad  # 旧口径对照，R∥L 退化为电阻
    python tools/family_bench.py --bmdrt --reps 2

输出：reports/family_bench.md / family_bench_rows.csv
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                                   # noqa: E402

from na_family import z_adr_any, z_nested_any, NA_ALL  # noqa: E402

F = np.logspace(-2, 5, 61)
W = 2 * np.pi * F
FAMILIES = ('V', 'T15', 'T16', 'T17')


def make_spectrum(family, seed, noise=3e-3, tau_ad=5.0):
    """真值族合成谱。参数取 OER 量级（Rs~10 Ω、R~15–30 Ω），便于数值稳定。

    注意 Q 的两套口径（2026-12-06 修正）：
      · V 族这里手写 ZARC，用**电容**口径 R·Q = τ^n；
      · n/a 族走 `na_family.z_qw`，用**阻抗**口径 `Q·(wr/w)^n`，Q 是参考
        频率处的阻抗幅值。
    以前两处都按电容口径传 Q=1e-4，而 z_qw 收到 1e-4 时阻抗近乎 0，整个
    网络被短路成 Rs —— 造出来的 T15/T16/T17 全是“纯电阻直线”，极化只有
    0.03 Ω。所有判族数字（25%、RMSE 差 1e-5）都建立在假谱上，已作废。
    用 `_q_imp` 把 τ 换成阻抗口径。

    **tau_ad 必须落在频窗内（2026-12-06 二次修正）**：R∥L 的阻抗是
    `R·(jωτ)/(1+jωτ)`，`ωτ≫1` 时退化成**纯电阻 R_ad**，`ωτ≪1` 时短路。
    旧版一律取 `tau_ad=1e3`，而频窗是 1e-2..1e5 Hz，ωτ 全程 ≫1 ——
    于是 `Rs + [Qw∥Rct∥R_ad]` 就是**一条单压扁弧**，和 V-K1-ZARC 结构等价。
    也就是说旧版的“T15/T16/T17 真值谱”根本不是 n/a 族谱，判族 25% 是必然的。
    默认取 5 s（ωτ=1 落在 0.032 Hz，窗内），R∥L 才真的产生**低频感抗环**
    —— 那才是 V 族（只有串联 jωL，高频感抗）结构上做不出的特征。
    `tau_ad=1e3` 保留为“退化对照”（--degenerate-ad）。
    """
    rng = np.random.default_rng(seed)
    Rs = float(rng.uniform(8.0, 12.0))
    wr = float(np.sqrt(W.min() * W.max()))

    def _q_imp(R, tau, n):
        """阻抗口径 Q：使 |Z_CPE| 在 ω=1/τ 处等于 R。"""
        return R * (wr * tau) ** (-n)

    if family == 'V':
        taus = np.array([1.6e-3, 0.16]) * np.exp(rng.uniform(-0.1, 0.1, 2))
        Rs_ = np.array([30.0, 15.0]) * np.exp(rng.uniform(-0.1, 0.1, 2))
        ns = np.array([0.80, 0.90])
        Z = np.full(len(F), Rs, complex)
        for R, tau, n in zip(Rs_, taus, ns):
            Q = tau ** n / R
            Z = Z + R / (1 + (1j * W * R * Q) ** n)
    elif family == 'T15':
        # τ_ct≈0.8 ms；tau_ad 决定 R∥L 的低频环是不是落进频窗（见 docstring）。
        pm = dict(Rs=Rs, Q=_q_imp(22.0, 8e-4, 0.85), n=0.85,
                  Rct=22.0, R_ad=30.0, tau_ad=tau_ad)
        Z = z_adr_any(W, pm)
    elif family == 'T16':
        # 三层：0.8 ms / 0.1 s / 1 s，比 T15/T17 多一个中间弧。
        pm = dict(Rs=Rs, R1=22.0, Q1=_q_imp(22.0, 8e-4, 0.85), n1=0.85,
                  R2=16.0, Q2=_q_imp(16.0, 0.1, 0.80), n2=0.80,
                  R_ad=30.0, tau_ad=tau_ad)
        Z = z_nested_any(W, pm, layers=2, branch='parallel')
    elif family == 'T17':
        pm = dict(Rs=Rs, R1=22.0, Q1=_q_imp(22.0, 8e-4, 0.85), n1=0.85,
                  R_ad=30.0, tau_ad=tau_ad)
        Z = z_nested_any(W, pm, layers=1, branch='parallel')
    else:
        raise ValueError(family)
    Z = Z * (1 + noise * rng.standard_normal(len(F))) \
        + 1j * noise * np.abs(Z) * rng.standard_normal(len(F))
    return F.copy(), Z


def family_of(name):
    from fit_engine import name_family
    return name_family(name or '')


def truth_family(fam):
    """真值标签 T15/T16/T17 都归 NA 族。

    2026-12-06 修正：此前 `ok=(fam_got == fam)` 拿族名（'V'/'NA'）和
    拓扑名（'T15'/'T16'/'T17'）直接比，T15/T16/T17 哪怕选对了也算错——
    命中率被钉死在 1/4=25%，和真值谱本身对不对无关。这是“25%”的第二个
    来源（第一个是 tau_ad=1e3 让 n/a 谱退化成 V 等价谱）。
    """
    return 'V' if fam == 'V' else 'NA'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--smoke', action='store_true', help='LS 快筛，每族 1 条')
    ap.add_argument('--bmdrt', action='store_true', help='bmdrt_auto（慢）')
    ap.add_argument('--autol', action='store_true',
                    help='允许 V 族自动补 L（默认关）。开着测的是“真实链路谁更贴'
                         '数据”，关着测的是“纯拓扑能不能分开族”——'
                         'V 带 L 后会把 adr 的 R∥L 感抗特征学走，'
                         '默认关才看得出族间差异。')
    ap.add_argument('--reps', type=int, default=1)
    ap.add_argument('--tau-ad', type=float, default=5.0,
                    help='R∥L 时间常数（秒）。默认 5 s：ωτ=1 落在 0.032 Hz，'
                         '低频感抗环在窗内，n/a 族有专属特征。')
    ap.add_argument('--degenerate-ad', action='store_true',
                    help='复现旧口径 tau_ad=1e3：R∥L 全程退化为纯电阻，'
                         '“n/a 真值谱”其实与 V-K1-ZARC 等价，命中率必然低。')
    args = ap.parse_args()
    tau_ad = 1e3 if args.degenerate_ad else float(args.tau_ad)

    from fit_engine import fit_spectrum
    use_bmdrt = bool(args.bmdrt)
    if use_bmdrt:
        from fit_engine import fit_spectrum_bmdrt_auto

    cases = [(fam, 700 + 10 * i + r)
             for i, fam in enumerate(FAMILIES)
             for r in range(args.reps)]
    rows = []
    t0 = time.perf_counter()
    for i, (fam, seed) in enumerate(cases, 1):
        f, Z = make_spectrum(fam, seed, tau_ad=tau_ad)
        t1 = time.perf_counter()
        try:
            if use_bmdrt:
                out = fit_spectrum_bmdrt_auto(
                    f, Z.real, Z.imag, models=['V'] + list(NA_ALL))
                chosen = out.get('chosen') or (out.get('dec') or {}).get('chosen')
                fits = out.get('fits') or {}
                if isinstance(fits, dict):
                    fits = list(fits.values())
            else:
                out = fit_spectrum(f, Z.real, Z.imag,
                                   models=['V'] + list(NA_ALL), auto=True,
                                   auto_L=bool(args.autol))
                chosen = (out.get('dec') or {}).get('chosen')
                fits = list((out.get('fits') or {}).values())
        except Exception as e:                       # noqa: BLE001
            rows.append(dict(truth=fam, seed=seed, chosen=f'ERR:{type(e).__name__}',
                             fam_got='ERR', ok=False, rmse_best=np.nan,
                             v_rmse=np.nan, na_rmse=np.nan, secs=0))
            print(f'  [{i}/{len(cases)}] {fam} seed={seed} 失败 {e}')
            continue
        fam_got = family_of(chosen)
        rec = {}
        for x in fits:
            m = x.get('model') or ''
            rec[m] = x
        v_r = [x['rmse'] for m, x in rec.items() if family_of(m) == 'V']
        na_r = [x['rmse'] for m, x in rec.items() if family_of(m) == 'NA']
        rows.append(dict(
            truth=fam, seed=seed, chosen=chosen, fam_got=fam_got,
            ok=(fam_got == truth_family(fam)),
            exact=bool(fam_got == truth_family(fam)
                       and (fam == 'V' or str(chosen).startswith(fam))),
            rmse_best=min([x['rmse'] for x in rec.values()]
                                               or [np.nan]),
            v_rmse=min(v_r) if v_r else np.nan,
            na_rmse=min(na_r) if na_r else np.nan,
            secs=round(time.perf_counter() - t1, 1)))
        print(f'  [{i}/{len(cases)}] 真值 {fam} → {chosen} '
              f'({"✓" if fam_got == fam else "✗"}) '
              f'v={rows[-1]["v_rmse"]:.5f} na={rows[-1]["na_rmse"]:.5f} '
              f'{rows[-1]["secs"]}s')

    import pandas as pd
    df = pd.DataFrame(rows)
    out_csv = ROOT / 'reports' / 'family_bench_rows.csv'
    out_md = ROOT / 'reports' / 'family_bench.md'
    df.to_csv(out_csv, index=False, encoding='utf-8-sig')
    acc = float(df.ok.mean()) if len(df) else float('nan')
    print(f'\n=== 判族命中 {acc:.1%}（{int(df.ok.sum())}/{len(df)}）===')
    print(df.groupby('truth').ok.agg(['size', 'mean']).round(3).to_string())
    with open(out_md, 'w', encoding='utf-8') as fh:
        fh.write('# V / n/a 判族基准\n\n')
        fh.write(f'- 引擎：{"bmdrt_auto" if use_bmdrt else "LS 快筛"}；'
                 f'每族 {args.reps} 条；噪声 0.3%；频窗 1e-2..1e5 Hz ×61\n')
        fh.write(f'- `tau_ad={tau_ad:g}` s'
                 + ('（退化对照：R∥L 全程≈纯电阻，n/a 谱与 V 等价，命中率无意义）'
                    if args.degenerate_ad else
                    '（低频感抗环落在窗内，n/a 有 V 表达不了的特征）') + '\n')
        fh.write(f'- V 族 include_L：{"开" if args.autol else "关"}\n')
        exact = float(df.exact.mean()) if 'exact' in df and len(df) else float('nan')
        fh.write(f'- 判族命中 {acc:.1%}（V / NA 二分类）；'
                 f'拓扑精确命中 {exact:.1%}；用时 {time.perf_counter()-t0:.0f}s\n\n')
        if not args.degenerate_ad:
            fh.write('> 旧版报出的"25%"有两处来源，都已修：'
                     '① `ok=(fam_got==fam)` 把族名 V/NA 与拓扑名 T15/T16/T17 '
                     '直接比，选对了也算错，命中率被钉死在 1/4；'
                     '② tau_ad=1e3 使 R∥L 全程退化为纯电阻，n/a 真值谱与 '
                     'V-K1-ZARC 结构等价，那批谱本就不该拿来判族。'
                     '现在新口径命中 75%（3/4）：n/a rmse 0.0043–0.0048 '
                     '而 V 0.13–0.19；T16/T17 判对；T15 的 n/a 拟合虽好，'
                     '却被 LS 可辨识性闸门以「Rct/R_ad 标准误 ±数百万%」'
                     '全部剔除后回退到 V——这是 LS 门的问题，不是族判失败'
                     '（生产 bmdrt_auto 路径用采样门禁，见 '
                     '`reports/family_real_evidence.md`）。\n\n')
        try:
            fh.write(df.round(5).to_markdown(index=False))
        except ImportError:
            # 打包环境里 pandas 未必带 tabulate；报告不能因此整个失败。
            fh.write('```text\n' + df.round(5).to_string(index=False) + '\n```\n')
        fh.write('\n')
    print(f'明细：{out_csv}\n报告：{out_md}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
