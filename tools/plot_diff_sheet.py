# -*- coding: utf-8 -*-
"""重构前后对拍表：同数据、同 kind，左旧右新，拼成一张图。

跑：/d/dmdrt/env/Scripts/python.exe tools/plot_diff_sheet.py
依赖 figures/_golden_before（改造前出图）与 figures/_golden_after（改造后）。
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
BEFORE = ROOT / 'figures' / '_golden_before'
AFTER = ROOT / 'figures' / '_golden_after'
OUT = ROOT / 'figures' / '_refactor_before_after.png'

KINDS = [('fit', 'Nyquist（单谱）'), ('bode', 'Bode'),
         ('drt', 'DRT'), ('compare', '多谱对比')]
W = 620          # 每格宽
BAR = 34         # 标题条高
GAP = 12


def load(p):
    im = Image.open(p).convert('RGB')
    h = round(im.height * W / im.width)
    return im.resize((W, h), Image.LANCZOS)


rows = []
for k, label in KINDS:
    a, b = load(BEFORE / f'{k}.png'), load(AFTER / f'{k}.png')
    rows.append((label, a, b))

row_h = max(max(a.height, b.height) for _, a, b in rows) + BAR
H = len(rows) * row_h + GAP * (len(rows) + 1)
sheet = Image.new('RGB', (W * 2 + GAP * 3, H), 'white')
d = ImageDraw.Draw(sheet)
# PIL 默认位图字体没有中文，必须显式加载雅黑，否则标题全是方块
FONT = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 17)

for i, (label, a, b) in enumerate(rows):
    y = GAP + i * (row_h + GAP)
    for j, (im, cap) in enumerate(((a, f'{label} · 改造前'), (b, f'{label} · 改造后'))):
        x = GAP + j * (W + GAP)
        d.text((x + 6, y + 7), cap, fill=(40, 40, 40), font=FONT)
        sheet.paste(im, (x, y + BAR))

sheet.save(OUT)
print('saved', OUT, sheet.size)
