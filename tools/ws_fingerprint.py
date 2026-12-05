# -*- coding: utf-8 -*-
"""低频扩散指纹扫描：判断每条谱的低频尾更像哪种接法。

背景：面板自动候选目前只比 none vs W(半无限)。要不要把有限长透射
(Wshort, tanh) 接进自动扫描，取决于实测谱里有没有 tanh 的指纹——
低频出现**有限阻性截距**（45° 尾走平接一个实数电阻）。三种形状在
低频段的相位角走向完全不同：

  · 半无限 Winf : |ImZ|/ReZ → 1，相位角稳定在 ≈45°
  · 透射 Wshort : tanh 走平，相位角向 0° 掉，ReZ 收敛到有限截距
  · 阻挡 Wo     : coth 容性发散，相位角向 90° 涨（ReZ → R_W/3）

判据用最低频段（末尾 ~35% 的点做末段）：
  ratio_last = 末段 |zim|/zre 中位数
  dphi       = 相位角低频趋势（末段 − 中段，度）
  re_flat    = 末段 ReZ 对 log f 斜率是否走平（不持续往下掉）

分类：
  TANH?  : ratio < 0.60 且 dphi < -10° 且 re_flat（相位向实轴走平）
  BLOCK? : ratio > 1.60 且 dphi > +10°（容性发散，Wo 形状）
  WARB   : 0.75 <= ratio <= 1.35 且 |dphi| <= 10°（45° 尾稳定）
  OTHER  : 其余（无扩散尾 / 感抗污染 / 形状混杂）

只读 numpy，不碰 jax，不写任何文件。用法：
    python tools/ws_fingerprint.py [session.json ...]
缺省扫 results/session_20261204_111803_10sp_10res.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / 'results' / 'session_20261204_111803_10sp_10res.json'

TAIL = 0.65          # 最低频段：排序后末尾 (1-0.65)=35% 的点
MID_LO = 0.40        # 中段 = [40%, 65%) 分位区间


def classify(f, zre, zim):
    o = np.argsort(f)                       # 快照是扫频降序，统一成 f 升序
    f, zre, zim = f[o], zre[o], np.abs(zim[o])
    n = len(f)
    k_mid = max(2, int(n * MID_LO))
    k_tail = max(2, int(n * TAIL))
    tail_f, tail_re, tail_im = f[k_tail:], zre[k_tail:], zim[k_tail:]
    mid_re, mid_im = zre[k_mid:k_tail], zim[k_mid:k_tail]
    edge = dict(f_lo=float(f[0]), f_hi=float(f[-1]))
    if len(tail_f) < 3 or np.any(tail_re <= 0):
        return dict(**edge, ratio=np.nan, dphi=np.nan,
                    cls='OTHER', note='末段有非正ReZ/点太少')
    ratio = float(np.median(tail_im / tail_re))
    phi_tail = float(np.median(np.degrees(np.arctan2(tail_im, tail_re))))
    phi_mid = float(np.median(np.degrees(np.arctan2(mid_im, mid_re))))
    dphi = phi_tail - phi_mid
    lf = np.log10(tail_f)
    slope = float(np.polyfit(lf, tail_re, 1)[0])
    scale = max(float(np.median(mid_re)), float(tail_re[-1]), 1e-12)
    re_flat = slope / scale > -0.30         # ReZ 没有持续往下掉 → 有限截距
    if ratio < 0.60 and dphi < -10.0 and re_flat:
        cls, note = 'TANH?', '低频相位向实轴走平：透射指纹'
    elif ratio > 1.60 and dphi > 10.0:
        cls, note = 'BLOCK?', '低频容性发散：阻挡(Wo)形状'
    elif 0.75 <= ratio <= 1.35 and abs(dphi) <= 10.0:
        cls, note = 'WARB', '45° 尾稳定：半无限形状'
    else:
        cls, note = 'OTHER', '形状混杂或无扩散尾'
    return dict(**edge, ratio=ratio, dphi=dphi, cls=cls, note=note)


def main(paths):
    rows, tanh_hits = [], []
    for p in paths:
        data = json.loads(Path(p).read_text(encoding='utf-8'))
        for sid, rec in (data.get('spectra') or {}).items():
            try:
                r = classify(np.asarray(rec['f'], float),
                             np.asarray(rec['zre'], float),
                             np.asarray(rec['zim'], float))
            except Exception as e:          # noqa: BLE001
                r = dict(cls='ERR', note=f'{type(e).__name__}: {e}',
                         ratio=np.nan, dphi=np.nan, f_lo=np.nan, f_hi=np.nan)
            r['id'] = sid
            rows.append(r)
            if r['cls'] == 'TANH?':
                tanh_hits.append(sid)
    w = max((len(r['id']) for r in rows), default=10)
    print(f'{"spectrum".ljust(w)}  {"class":6}  ratio   dphi   f_lo(Hz)  note')
    for r in rows:
        print(f'{r["id"].ljust(w)}  {r["cls"]:6}  '
              f'{r["ratio"]:5.2f} {r["dphi"]:6.1f}  {r["f_lo"]:8.4g}  {r["note"]}')
    print()
    print(f'共 {len(rows)} 条；TANH? 指纹命中 {len(tanh_hits)} 条: '
          + (', '.join(tanh_hits) if tanh_hits else '无'))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:] or [str(DEFAULT)]))
