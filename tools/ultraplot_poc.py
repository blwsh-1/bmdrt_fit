# -*- coding: utf-8 -*-
"""UltraPlot 可行性验证：用同一份 EIS 数据出双栏图（abc 面板标签 + 物理尺寸）。

跑：C:/Users/chiyu/.workbuddy-ai/binaries/python/envs/default/Scripts/python.exe tools/ultraplot_poc.py
出：figures/_ultraplot_poc.png / .pdf

**改格式只改下面这三个字典**（FORMAT / LEGEND / PAD），不用碰绘图逻辑。
FORMAT 里的键直接透传给 ax.format()，常用项见注释。
"""
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / 'panel' / 'workspace' / 'state.json'

import ultraplot as uplt

# --------------------------------------------------------------------------
# 1. 格式：这里改，改完重跑即可
# --------------------------------------------------------------------------
PAD = 0.08          # 数据四周留白比例（0.08 = 8%），防止边缘点被坐标框切掉

FORMAT = dict(
    tickdir='in',        # 刻度朝内（'out' / 'in' / 'inout'）
    grid=False,          # 网格
    xreverse=False,      # ★ 必须显式关掉：x 递减时 UltraPlot 会自动反转坐标轴
    yreverse=False,
    ticklabelsize=7,     # 刻度字号
    labelsize=8,         # 轴标签字号
    titleloc='left',     # 标题靠左（'left' / 'center' / 'right'）
)

LEGEND = dict(
    # 位置二选一：loc 给九个方位（lr/ur/ul/ll/c…），或 bbox 给精确的轴内坐标
    # （左上角 = (0,1)、右下角 = (1,0)）。给了 bbox 就忽略 loc。
    loc='lr',
    bbox=None,           # 例：(0.62, 0.18) —— 想要"拖到哪就是哪"就填这里
    ncols=1,
    frameon=False,       # 默认不画框
    framealpha=1.0,
    fontsize=6.5,
    halo=2.0,            # 无框图例压在数据上时的白描边宽度（0 = 不描）
)

# 颜色：点/线分开，语义化。单谱用 data/fit 两色，多谱用 cycle 依次取。
COLORS = dict(
    data='#0072B2',      # 实测点
    fit='#D55E00',       # 拟合线
    cycle=['#0072B2', '#D55E00', '#009E73', '#CC79A7',
           '#E69F00', '#56B4E9'],   # 多谱对比时按顺序取
)

# --------------------------------------------------------------------------
# 2. 样式：rc 级别的设置（全局，一次生效）
# --------------------------------------------------------------------------
# 中文字体在本机项目环境里可用；这个验证环境没注册雅黑，先用 DejaVu 兜底
uplt.rc['font.family'] = ['Arial', 'DejaVu Sans']
uplt.rc['font.size'] = 8
uplt.rc['axes.linewidth'] = 0.8
uplt.rc['abc'] = 'a.'            # 面板标签，自动递增 a/b/c
uplt.rc['title.border'] = False  # 标题不要描边/底框
uplt.rc['abc.border'] = False

RES = json.loads(STATE.read_text(encoding='utf-8'))['results']
IDS = list(RES)[:3]


def curve(rec):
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


def pad_axes(ax, pad=PAD):
    """按实际画上去的数据算留白，再显式写 xlim/ylim。

    不能靠 ax.margins()/format(xmargin=)：UltraPlot 的 xmargin 在
    xreverse=False 之后不生效（2.7.6 实测），只有显式 xlim 可靠。
    """
    xs, ys = [], []
    for ln in ax.lines:
        x, y = ln.get_xdata(), ln.get_ydata()
        if len(x):
            xs += [np.nanmin(x), np.nanmax(x)]
            ys += [np.nanmin(y), np.nanmax(y)]
    if not xs:
        return
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    dx = (x1 - x0) * pad or abs(x1) * pad or 1
    dy = (y1 - y0) * pad or abs(y1) * pad or 1
    ax.format(xlim=(x0 - dx, x1 + dx), ylim=(y0 - dy, y1 + dy), **FORMAT)


# --------------------------------------------------------------------------
# 3. 画图
# --------------------------------------------------------------------------
# share=0：关掉 UltraPlot 的「同名轴标签自动合并」。默认它会把两个面板里
# 完全相同的 xlabel 提成一个 figure 级居中标签、并清空各面板的标签，
# 结果看起来像左图没标轴。这里两个面板是各自独立的图，要逐面板标。
fig, axs = uplt.subplots(ncols=2, width='17cm', height='7cm', share=0)

# (a) 单谱 Nyquist：实测 vs 拟合分色
ax = axs[0]
z, zf, m = curve(RES[IDS[0]])
ax.plot(z.real, -z.imag, 'o', ms=3, mfc='none', mec=COLORS['data'], mew=0.9,
        label='measured')
ax.plot(zf.real, -zf.imag, '-', lw=1.2, color=COLORS['fit'], label=f'fit · {m}')
pad_axes(ax)
ax.set_xlabel("Z′ (Ω)"); ax.set_ylabel("−Z″ (Ω)")
ax.format(title='Nyquist')

# (b) 三条谱对比
ax = axs[1]
for i, sid in enumerate(IDS):
    z, zf, _ = curve(RES[sid])
    c = COLORS['cycle'][i % len(COLORS['cycle'])]
    ax.plot(z.real, -z.imag, 'o', ms=2.6, mfc='none', mec=c, mew=0.8,
            label=short(RES[sid]))
    ax.plot(zf.real, -zf.imag, '-', lw=1.0, color=c)
pad_axes(ax)
ax.set_xlabel("Z′ (Ω)"); ax.set_ylabel("−Z″ (Ω)")
ax.format(title='three spectra')

def put_legend(ax, **cfg):
    """放图例：支持 loc / bbox 两种定位，默认无框 + 文字白描边。

    无框的代价是文字压在数据/网格上会看不清，所以给文字加一圈白色描边
    （path_effects），视觉上等于"随形状裁剪的底色"，比整块白底更干净。
    """
    import matplotlib.patheffects as pe
    cfg = dict(cfg)
    halo = cfg.pop('halo', 0)
    bbox = cfg.pop('bbox', None)
    if bbox:
        cfg.update(loc='upper left', bbox_to_anchor=bbox,
                   bbox_transform=ax.transAxes)
    leg = ax.legend(**cfg)
    if halo:
        for t in leg.get_texts():
            t.set_path_effects([pe.withStroke(linewidth=halo, foreground='white')])
    return leg


for ax in axs:
    put_legend(ax, **LEGEND)

out = ROOT / 'figures' / '_ultraplot_poc'
fig.save(out.with_suffix('.png'), dpi=300)
fig.save(out.with_suffix('.pdf'))
print('saved', out.with_suffix('.png'), '|', out.with_suffix('.pdf'))
