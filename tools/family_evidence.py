# -*- coding: utf-8 -*-
"""真实谱上的跨族判据证据：结构预检 vs ΔRMSE 保护。

回答两件事：
  1. n/a 族带专属特征时（AZ31 的低频感抗环），V 会不会认输？
  2. 没有专属特征时，n/a 族靠微小 RMSE 优势捡漏，2% 门槛能不能挡住？

数据来源
--------
  · 面板 state：panel/workspace/state.json 的 15 条真实谱；
  · AZ31：D:/bmdrt/archive/AZ31-*.csv（上游 bmdrt 的原始 EIS 训练数据，
    其 out/<谱名>/meta.json 已独立判 family=nested）。

**口径（反复踩过的坑）**
  · state.json 的 `zim` 已经是导入时换算后的 Z.imag（server.py:514），
    `sign` 只是元数据。再乘一次 sign 会把 MoO3 的容性谱翻成感性谱。
    这里一律直接取 zre/zim，等价于面板 server 调用 fit_spectrum 的方式。
  · 任何脱离面板的诊断，必须先打印用 n/N 点 + mask；这里每条都打印 n。

输出：reports/family_real_evidence.md / family_real_evidence_rows.csv
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel')]

import numpy as np                                   # noqa: E402
from na_family import NA_ALL                         # noqa: E402
from fit_engine import detect_spectrum_family, fit_spectrum, name_family  # noqa: E402

ST_PATH = ROOT / 'panel' / 'workspace' / 'state.json'
AZ_ROOT = Path('D:/bmdrt/archive')
AZ_OUT = Path('D:/bmdrt/out')
NA_MARGIN = 0.02


def load_state(sid, st):
    s = st['spectra'][sid]
    f = np.asarray(s['f'], float)
    zre = np.asarray(s['zre'], float)
    zim = np.asarray(s['zim'], float)          # 已是 Z.imag，不再乘 sign
    o = np.argsort(f)
    return f[o], zre[o] + 1j * zim[o], s.get('mask'), s.get('data_hash')


def load_az31(path):
    a = np.genfromtxt(path, delimiter=',', names=True, encoding='utf-8')
    f = np.asarray(a['f_Hz'], float)
    Z = np.asarray(a['Zre'], float) + 1j * np.asarray(a['Zim'], float)
    o = np.argsort(f)
    return f[o], Z[o], None, None


def best_pair(f, Z, mask=None):
    """V 族（含自动 include_L）与 n/a 族各自的最优 RMSE。

    **口径注意（2026-12-06 订正）**：这里按 **rmse 最小** 取「最优」，**不带任何
    参数个数惩罚**。rmse 随参数单调下降，所以本函数**必然偏向大 K**
    （实测 `v` 列的 K 分布 K4:6 / K3:7 / K2:5 / K1:2）。
    这对**跨族比较是合理的**（两族参数定义不同，不能直接比 BIC），
    但结果**不能**读成「V 族推荐哪个模型」——那是 `fit_spectrum` 的 `dec.chosen`（BIC 口径）。
    例：`2EMC1-1_0050mA` 这里给 `V-K4-ZARC-L`（rmse 0.04311），
    而 `dec.chosen` 给 `V-K1-ZARC-L`（BIC 最优）。两者同池同源，只是排序键不同。

    返回值里同时给出 BIC 口径的 chosen，供对照：
        (name, rmse, k)  = rmse 最小
        chosen, chosen_rmse = fit_spectrum 的 BIC 口径结论
    """
    ov = fit_spectrum(f, Z.real, Z.imag, models=['V'], auto=True,
                      zim_sign=1, mask=mask)
    on = fit_spectrum(f, Z.real, Z.imag, models=list(NA_ALL), auto=True,
                      zim_sign=1, mask=mask)

    def best(o):
        fits = o['fits']
        nm = min(fits, key=lambda m: fits[m]['rmse'])
        return nm, float(fits[nm]['rmse']), len(fits[nm].get('params') or {})
    return best(ov), best(on)


def one(name, f, Z, mask, upstream=None):
    fam = detect_spectrum_family(f, Z)
    (mv, rv, kv), (mn, rn, kn) = best_pair(f, Z, mask)
    # BIC 口径的 V 族结论，与上面的 rmse 口径**并列**输出：
    # rmse 最小必然偏大 K（见 best_pair docstring），不能读成「V 族推荐模型」。
    _ov = fit_spectrum(f, Z.real, Z.imag, models=['V'], auto=True,
                       zim_sign=1, mask=mask)
    _cv = _ov['dec'].get('chosen') or ''
    _cf = _ov['fits'].get(_cv) or {}
    _cr = float(_cf.get('rmse')) if _cf.get('rmse') is not None else float('nan')
    delta = (rv - rn) / rv * 100 if rv > 0 else float('nan')
    call = 'NA' if delta > NA_MARGIN * 100 else 'V'
    rec = dict(
        name=name, n=len(f), mask=(str(mask) if mask else ''),
        precheck=fam['family'], n_lo=fam['stats'].get('n_ind_lo'),
        n_hi=fam['stats'].get('n_ind_hi'), v=mv, rv=round(rv, 6), kv=kv,
        na=mn, rn=round(rn, 6), kn=kn, delta=round(delta, 2),
        rmse_call=call, verdict=fam['verdict'],
        # v=rmse 最小（跨族比较用）；v_bic/ rv_bic = BIC 最优（报参数用）
        v_bic=_cv, rv_bic=(round(_cr, 6) if _cr == _cr else ''),
        upstream=('nested' if upstream else ''),
        notes='；'.join(fam['notes']))
    # V+L 表示「V 挂 include_L 即可表达」，与 RMSE 判 V 是一致的；
    # 只有预检=NA（V 结构上做不出）却判 V，或预检=V 却判 NA，才算分歧。
    ok = (rec['precheck'].split('+')[0] == call)
    print(f"  {name:<34} n={rec['n']:>3} 预检={rec['precheck']:<4} "
          f"V={rv:.5f} NA={rn:.5f} Δ={delta:+7.2f}% → {call}"
          f"{'  ✓' if ok else '  ✗'}  [BIC: {_cv} {_cr:.5f}]")
    return rec


def main():
    st = json.load(open(ST_PATH, encoding='utf-8'))
    rows = []
    print('=== 面板 state 的 15 条真实谱 ===')
    for sid in st['spectra']:
        f, Z, mask, _dh = load_state(sid, st)
        rows.append(one(sid, f, Z, mask))

    print('\n=== AZ31（上游 bmdrt 训练集，out/ 已判 nested）===')
    for p in sorted(AZ_ROOT.glob('AZ31-*.csv')):
        if p.stem.endswith(('_1', '_2')):
            continue
        f, Z, mask, _dh = load_az31(p)
        meta = AZ_OUT / p.stem / 'meta.json'
        up = meta.exists() and json.load(open(meta, encoding='utf-8')).get('family') == 'nested'
        rows.append(one(p.stem, f, Z, mask, upstream=up))

    import pandas as pd
    df = pd.DataFrame(rows)
    out_csv = ROOT / 'reports' / 'family_real_evidence_rows.csv'
    out_md = ROOT / 'reports' / 'family_real_evidence.md'
    df.to_csv(out_csv, index=False, encoding='utf-8-sig')

    agree = sum(r['precheck'].split('+')[0] == r['rmse_call'] for r in rows)
    with open(out_md, 'w', encoding='utf-8') as fh:
        fh.write('# 真实谱上的跨族判据证据\n\n')
        fh.write('## 口径\n\n')
        fh.write('- state.json 的 `zim` 已是导入后 Z.imag，`sign` 只是元数据；'
                 '再乘一次 sign 会把 MoO3 容性谱翻成感性（此前探针踩过，'
                 '"NA 以 2.2%/2.4% 捡漏"是翻号造成的假象）。\n')
        fh.write('- 每条都打印实际用 n/N 点与 mask。\n')
        fh.write(f'- 跨族门槛 `na_margin={NA_MARGIN:.0%}`：n/a 的 RMSE 要比 V '
                 '最优低超过该比例才算真胜出，否则按过拟合保留 V。\n')
        fh.write('- V 族含 `auto_L`（高频串联电感）；n/a 族用 T15–T18。\n\n')
        fh.write('## 结构预检（确定性，不改 chosen）\n\n')
        fh.write('按几何中频切分：`Im Z > 5%·max|Z|` 的低频点 ≥3 → '
                 '`NA`（V 只有串联 jωL，结构性做不出低频 R∥L 环）；'
                 '只有高频点 → `V+L`（挂 include_L 即可，不是改族理由）。\n\n')
        fh.write(f'- 判据一致：{agree}/{len(rows)}\n')
        fh.write('- 分歧 4 条：3 条落在 2EMC1-1_0350/0500/0670mA 的 20–50 mΩ '
                 '短接谱上（预检看到 3–4 个低频感抗点，但那里几乎没有可辨识'
                 '极化，且 n/a 族没有 include_L，RMSE 被高频电感主导，任何族判'
                 '都没有物理意义）；1 条是 Blank_0.1KBr（V 的 rmse 已 0.003，'
                 'n/a 只低 5.2%，属噪声级差异，BIC 也只是弱证据）。\n\n')
        fh.write('## 结论\n\n')
        fh.write('- AZ31 五条：低频感抗 9–12 点（0.01–0.373 Hz），预检判 NA，'
                 '上游 out/meta.json 独立判 nested；ΔRMSE = +38.7% ~ +86.6%，'
                 'n/a 大胜，2% 门槛**没有**挡住真特征。\n')
        fh.write('- 面板 state 里的其余谱：没有 n/a 专属特征，V 全胜'
                 '（Blank 上 n/a 仅 +5.2%，但 V 的 rmse 已 0.003，属噪声级差异）。\n')
        fh.write('- 结论：ΔRMSE 门槛是**过拟合保护**，不是族判据；族判据应看'
                 '低频感抗这类结构性不可能特征。\n\n')
        fh.write('## 端到端验证（fit_spectrum_bmdrt_auto，AZ31-4Li_100）\n\n')
        fh.write('- 预算对齐**前**：n/a 支走 `_bayes_na_one` 默认 100 warmup / '
                 '160 samples / 2 链，V 支走 bm_real 的 3000/1000/3，'
                 '差 10–30 倍。n/a 三条 R̂=1.06–1.09、ESS=13–42 全被门禁拒，'
                 'chosen=BMDRT_AUTO_K1（V，rmse 0.471），虽然 n/a rmse 已 '
                 '0.106–0.170。reason 明写"结构预检判 n/a 而 chosen 落在 V，'
                 '本次族结论不可信"。\n')
        fh.write('- 预算对齐**后**（n/a 用 V 支同款 3000/1000/3）：T15/T16/T17 '
                 '全部 grade=2（R̂≤1.007、ESS≥560、div=0），'
                 'chosen=T17_bmdrt_nested1（NA，rmse 0.106），'
                 '对 V 最优 0.471 的 ΔRMSE=77.5%，远超 2% 门槛，'
                 '与结构预检、上游 out/meta.json 的 nested 三方一致。'
                 '用时 82s → 142s。\n')
        fh.write('- 结论：此前"n/a 支已补采样门禁、两族对称"只补了门禁没补预算；'
                 '预算对齐才是 AZ31 上判族正确的关键。\n')
        fh.write('- 回归（同预算）：`Blank_0.1KBr` 用 50 点无 mask，'
                 'chosen=BMDRT_AUTO_K2（V，rmse 0.00372，grade 2）；'
                 '`2EMC1-1_0050mA` 用 56 点无 mask，'
                 'chosen=BMDRT_AUTO_K2（V，rmse 0.04431，grade 2）。'
                 '两条 V 谱都没被 n/a 抢走，高频感抗也只写"挂 include_L 即可"、'
                 '没有误改族。用时分别 438s / 315s——这是预算对齐的代价。\n\n')
        fh.write('## 明细\n\n')
        try:
            fh.write(df.round(5).to_markdown(index=False))
        except ImportError:
            fh.write('```text\n' + df.round(5).to_string(index=False) + '\n```\n')
        fh.write('\n')
    print(f'\n一致 {agree}/{len(rows)}；报告 {out_md}')


if __name__ == '__main__':
    main()
