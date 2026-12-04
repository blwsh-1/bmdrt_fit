# -*- coding: utf-8 -*-
"""出图样式对拍：同一份数据，现网样式 vs 样式层（figstyle）。

跑：/d/dmdrt/env/Scripts/python.exe tools/plot_style_audit.py
出：figures/_style_audit.png

三块按各自的**真实物理尺寸**画（左 7.5×6 in = server.py 的 figsize，
中右 3.4×2.9 in ≈ 期刊单栏 85 mm），这样对比才诚实：字号是绝对磅值，
把大图塞进小面板会让"字号偏小"这个缺陷被抹掉。
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'panel'))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

import figstyle as FS

CJK = {'fontfamily': 'Microsoft YaHei'}
STATE = ROOT / 'panel' / 'workspace' / 'state.json'
RESULTS = json.loads(STATE.read_text(encoding='utf-8'))['results']
IDS = list(RESULTS)[:3]


def curve(rec):
    """实测点 + 采纳模型拟合曲线（与 server._plot_data 同口径）。"""
    z = np.asarray(rec['z'], float) + 1j * np.asarray(rec['zi'], float)
    m = rec.get('winner') or rec.get('chosen')
    pool = rec.get('zfits_plot') or rec.get('zfits') or {}
    if m in pool:
        zr, zi = pool[m]
        zf = np.asarray(zr, float) + 1j * np.asarray(zi, float)
    else:
        zf = np.asarray(rec['zfit'], float) + 1j * np.asarray(rec['zifit'], float)
    return z, zf, m


def short(rec):
    return Path(rec['name']).stem.split('_')[-1]


# ---------------------------------------------------------------- 现网样式
def draw_now(ax, rec):
    """逐字复刻 panel/server.py 的默认出图参数。"""
    plt.rcParams.update({'font.family': 'Microsoft YaHei',
                         'axes.unicode_minus': False,
                         'font.size': 10, 'figure.dpi': 130})
    z, zf, m = curve(rec)
    stem = Path(rec['name']).stem
    ax.plot(z.real, -z.imag, 'o', ms=3.5, lw=0, color='#1f77b4',
            label=f"{stem} 数据")
    ax.plot(zf.real, -zf.imag, '-', lw=2.0, color='#1f77b4',
            label=f"{stem} 拟合({m})")
    ax.grid(alpha=.3)
    ax.set_xlabel("Z' (Ω)"); ax.set_ylabel("-Z'' (Ω)")
    ax.legend(loc='upper right', bbox_to_anchor=(1.0, 1.0), fontsize=7,
              ncol=2, frameon=True, framealpha=0.0, edgecolor='none')


# ---------------------------------------------------------------- 样式层
def draw_styled(ax, rec):
    z, zf, m = curve(rec)
    ax.plot(z.real, -z.imag, 'o', ms=3.2, lw=0, mfc='none',
            mec=FS.C('data'), mew=0.9, label='measured')
    ax.plot(zf.real, -zf.imag, '-', lw=1.2, color=FS.C('fit'),
            label=f'fit · {m}')
    FS.decorate(ax, "Z′ (Ω)", "−Z″ (Ω)", equal=True)
    FS.legend(ax, loc='upper left')


def draw_multi(ax, recs):
    for i, rec in enumerate(recs):
        z, zf, _ = curve(rec)
        c = FS.series_color(i)
        ax.plot(z.real, -z.imag, 'o', ms=2.6, lw=0, mfc='none', mec=c,
                mew=0.8, label=short(rec))
        ax.plot(zf.real, -zf.imag, '-', lw=1.0, color=c)
    FS.decorate(ax, "Z′ (Ω)", "−Z″ (Ω)", equal=True)
    FS.legend(ax, loc='upper left', fontsize=6.5)


rec0 = RESULTS[IDS[0]]
W, H = 12.4, 7.6
fig = plt.figure(figsize=(W, H), facecolor='white')

# (a) 现网：7.5 × 6 in 原尺寸
ax1 = fig.add_axes([0.075, 0.078, 7.5 / W, 6.0 / H])
draw_now(ax1, rec0)
ax1.set_title('(a) 现网默认样式（server.py 原样）', fontsize=11, **CJK)

# (b)(c) 样式层：85 mm 单栏，右列上下排
w2, h2 = 3.4 / W, 2.75 / H
x2 = 0.075 + 7.5 / W + 0.042
y2 = 0.078 + 6.0 / H - h2
with FS.apply_theme('origin', palette='okabe_ito'):
    ax2 = fig.add_axes([x2, y2, w2, h2])
    draw_styled(ax2, rec0)
    ax2.set_title('(b) 样式层 · Origin 风（85 mm）', fontsize=10, **CJK)

with FS.apply_theme('origin', palette='okabe_ito'):
    ax3 = fig.add_axes([x2, y2 - h2 - 0.070, w2, h2])
    draw_multi(ax3, [RESULTS[i] for i in IDS])
    ax3.set_title('(c) 样式层 · 多谱对比', fontsize=10, **CJK)

out = ROOT / 'figures' / '_style_audit.png'
fig.savefig(out, dpi=170, facecolor='white')
print('saved', out)
