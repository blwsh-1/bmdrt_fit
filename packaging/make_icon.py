# -*- coding: utf-8 -*-
"""生成 bmdrt_fit.ico：Nyquist 弧（EIS 特征图）+ EIS 字样。

用 4x 超采样再缩小，保证 16/32 px 下也清楚。
运行：.buildenv\\Scripts\\python.exe packaging\\make_icon.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "bmdrt_fit.ico"
S = 1024                     # 4x 超采样
BG = (13, 31, 51, 255)       # 深蓝底
AXIS = (83, 112, 143, 255)   # 坐标轴
ARC = (46, 224, 200, 255)    # 青色 Nyquist 弧
DOT = (255, 176, 32, 255)    # 琥珀色频点
WHITE = (245, 250, 255, 255)


def font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("seguisb.ttf", "arialbd.ttf"):
        p = Path("C:/Windows/Fonts") / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def main() -> None:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 圆角底板
    m = 40
    d.rounded_rectangle((m, m, S - m, S - m), radius=190, fill=BG)

    # 坐标轴（Re Z 向右，-Im Z 向上；高频在左、低频在右）
    x0, y0, x1, y1 = 190, 830, 850, 330
    d.line((x0, y0, x1, y0), fill=AXIS, width=14)
    d.line((x0, y0, x0, y1), fill=AXIS, width=14)
    d.polygon([(x1, y0), (x1 - 34, y0 - 20), (x1 - 34, y0 + 20)], fill=AXIS)
    d.polygon([(x0, y1), (x0 - 20, y1 + 34), (x0 + 20, y1 + 34)], fill=AXIS)

    # Nyquist 容性弧：横轴上方半圆 + 低频端（右侧）45° 尾巴
    cx, cy, r = 490, 830, 230
    pts = []
    for i in range(121):
        t = i / 120
        pts.append((cx - r * math.cos(math.pi * t),
                    cy - r * math.sin(math.pi * t)))
    d.line(pts, fill=ARC, width=26, joint="curve")
    d.line((cx + r, cy, cx + r + 90, cy - 90), fill=ARC, width=18)

    # 频点：高频端、弧顶、低频端、低频尾巴末端
    for x, y in ((cx - r, cy), (cx, cy - r), (cx + r, cy), (cx + r + 90, cy - 90)):
        d.ellipse((x - 26, y - 26, x + 26, y + 26), fill=DOT)

    # 字样移到上方
    f = font(140)
    box = d.textbbox((0, 0), "EIS", font=f)
    tw = box[2] - box[0]
    d.text(((S - tw) / 2 - box[0], 100), "EIS", font=f, fill=WHITE)

    # 多尺寸 ICO
    sizes = [256, 128, 64, 48, 32, 16]
    frames = [img.resize((s, s), Image.Resampling.LANCZOS) for s in sizes]
    frames[0].save(OUT, format="ICO", sizes=[(s, s) for s in sizes])
    print(f"[icon] {OUT}  {OUT.stat().st_size} bytes  sizes={sizes}")


if __name__ == "__main__":
    main()
