# -*- coding: utf-8 -*-
"""把 _make_plot 的每种 kind 各出一张，存到指定目录（重构前后对拍用）。

跑：python tools/plot_golden.py <输出目录> [theme] [palette] [styleJSON]

styleJSON 是全局样式覆盖，例如 '{"grid":"0","leghalo":"0","fs":"12"}'。
四种参数都是可选的，只给前一个就够日常对拍。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'panel'))
sys.path.insert(0, str(ROOT))

import server as S

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / 'figures' / '_golden')
THEME = sys.argv[2] if len(sys.argv) > 2 else None
PALETTE = sys.argv[3] if len(sys.argv) > 3 else None
STYLE = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
OUT.mkdir(parents=True, exist_ok=True)

ids = list(S.STATE['results'])[:3]
KINDS = ['fit', 'compare', 'bode', 'drt', 'tafel', 'rpol',
         'resid', 'kkrec', 'kkres', 'candall', 'circuit']

for k in KINDS:
    opts = dict(show_data=True, show_fit=True, order='1', linecolor='auto',
                linestyle='auto', pointcolor='auto', marker='auto',
                model='auto', xaxis='auto', models='', resms='',
                styles={}, style=dict(STYLE), legendx=-1.0, legendy=-1.0,
                title='', legend={},
                theme=THEME or 'screen', palette=PALETTE or 'okabe_ito')
    try:
        png = S._make_plot(k, ids, opts)
    except Exception as e:
        print(f'{k:9s} ERROR {type(e).__name__}: {e}')
        continue
    if not png:
        print(f'{k:9s} None')
        continue
    p = OUT / f'{k}.png'
    p.write_bytes(png)
    print(f'{k:9s} {len(png)/1024:7.1f} KB -> {p.name}')
