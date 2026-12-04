# -*- coding: utf-8 -*-
"""出图样式层：主题 / 配色 / 轴装饰 / 导出（提案，未接入 server.py）。

为什么单独拆一层
----------------
现在"长什么样"是散在 server.py 的 15 个 if/elif 分支里的：
每张图各自 plt.subplots(figsize=...)、各自 ax.grid(alpha=.3)、各自
ax.legend(fontsize=7, framealpha=0)。想把"刻度朝内、四边框"改一遍，
要改 8 个地方，且永远不可能保证一致——这就是"调颜色做的不行"的根因：
不是审美问题，是没有样式层。

这一层把三件事从"画什么"里拆出来：
    1. 主题（THEMES）     —— 全局 rcParams，按目标介质选：屏幕 / Origin 风 / 期刊
    2. 语义色（C(role)）  —— 颜色按"角色"取（数据/拟合/置信带），不按索引取
    3. 装饰（decorate）   —— 一次调用补齐四边框、刻度朝内、次刻度、字号
    4. 导出（save）       —— 物理尺寸（mm）+ 矢量（pdf/svg）+ 高 dpi 位图

用法
----
    from figstyle import apply_theme, decorate, save, C, legend

    with apply_theme('origin'):
        fig, ax = plt.subplots(figsize=(3.35, 2.9))
        ax.plot(x, y, 'o', ms=3.2, color=C('data'), label='measured')
        ax.plot(xf, yf, '-', lw=1.1, color=C('fit'), label='fit')
        decorate(ax, "Z' (Ω)", "-Z'' (Ω)", equal=True)
        legend(ax)
        save(fig, 'nyq.pdf', w_mm=85)
"""
from __future__ import annotations

import contextlib
import copy
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.ticker import (AutoMinorLocator, LogLocator, NullFormatter,
                               ScalarFormatter)

# ---------------------------------------------------------------------------
# 1. 主题：一套 rcParams = 一次"风格切换"
# ---------------------------------------------------------------------------
# 关键差别不在颜色，在这 6 个量（Origin 与 matplotlib 默认值几乎是相反的）：
#   axes.linewidth      0.8  vs  0.8
#   xtick.direction     in   vs  out          ← 最显眼的一条
#   xtick.top           True vs  False        ← 四边框感
#   ytick.right         True vs  False
#   axes.spines.*       全开 vs 只左+下
#   legend.framealpha   1.0  vs  0.8（我们代码里是 0.0，等于图例文字直接压数据）
BASE = {
    'font.size': 9,
    'axes.titlesize': 10,
    'axes.labelsize': 9,
    'xtick.labelsize': 8,
    'ytick.labelsize': 8,
    'legend.fontsize': 8,
    'axes.linewidth': 0.8,
    'axes.unicode_minus': False,
    'figure.dpi': 150,          # 屏幕预览；导出走 save()
    'savefig.dpi': 600,
    'savefig.bbox': None,       # 不用 tight：物理尺寸要可控
    'lines.markersize': 3.4,
    'lines.linewidth': 1.1,
    'legend.handlelength': 2.2,
    'legend.borderpad': 0.35,
    'legend.labelspacing': 0.32,
    'legend.borderaxespad': 0.5,
}

# 图例底色：默认**透明**（没有底色块，文字直接压在图上）。
# 想看清楚就靠 leghalo 的白色文字描边，而不是整块白底——白底会挡住曲线，
# 在数据密集的 Nyquist 上尤其难看。需要框的时候用 legbg 显式打开。
_TRANSPARENT_LEGEND = {
    'legend.frameon': True,        # 保留内边距，只是不画底色
    'legend.framealpha': 0.0,
    'legend.edgecolor': 'none',
}

# Origin 风：四边框、刻度朝内、次刻度、Arial、透明图例
_ORIGIN = dict(BASE, **{
    # 字体写成**列表**：Arial 管西文与数字，缺字（中文）自动回落到雅黑。
    # 写单个 'Arial' 时中文会变成豆腐块，这是换主题最容易踩的坑。
    'font.family': ['Arial', 'Microsoft YaHei'],
    'xtick.direction': 'in', 'ytick.direction': 'in',
    'xtick.top': True, 'ytick.right': True,
    'xtick.minor.visible': True, 'ytick.minor.visible': True,
    'xtick.major.size': 3.6, 'ytick.major.size': 3.6,
    'xtick.minor.size': 2.0, 'ytick.minor.size': 2.0,
    'xtick.major.width': 0.8, 'ytick.major.width': 0.8,
    'xtick.minor.width': 0.6, 'ytick.minor.width': 0.6,
    'legend.fancybox': False,
    'axes.grid': False,
}, **_TRANSPARENT_LEGEND)

# 期刊（Nature/Science 单栏）：无网格、更细的线、更小的字
_JOURNAL = dict(BASE, **{
    'font.family': ['Arial', 'Microsoft YaHei'],
    'font.size': 7, 'axes.labelsize': 7, 'xtick.labelsize': 6.5,
    'ytick.labelsize': 6.5, 'legend.fontsize': 6.5,
    # 单栏 89mm 只有 3.5in 宽，12pt 的标题根本放不下（会被切）。期刊标题
    # 本来就该跟正文同号或略大，8pt 是投稿常见做法。
    'axes.titlesize': 8,
    'axes.linewidth': 0.6, 'lines.linewidth': 0.9,
    'xtick.direction': 'out', 'ytick.direction': 'out',
    'xtick.top': False, 'ytick.right': False,
    'xtick.major.size': 2.4, 'ytick.major.size': 2.4,
    'xtick.major.width': 0.6, 'ytick.major.width': 0.6,
    'axes.grid': False,
    'axes.spines.top': False, 'axes.spines.right': False,
}, **_TRANSPARENT_LEGEND)

# 屏幕（面板默认）：按用户实测调好的一套参数固化——
# 字号 12 / 刻度朝外且四边都有 / 次刻度开 / 网格关 / 图例透明、字号 9.5。
# 这套值就是默认值，不再依赖前端面板逐项下发（面板已删除）。
_SCREEN = dict(BASE, **{
    'font.family': ['Microsoft YaHei', 'Arial'],
    'font.size': 12, 'axes.titlesize': 14, 'axes.labelsize': 12,
    'xtick.labelsize': 11, 'ytick.labelsize': 11,
    'legend.fontsize': 9.5,
    'xtick.direction': 'out', 'ytick.direction': 'out',
    # 只保留左/下两侧刻度（四边框仍在，但上/右不画刻度）
    'xtick.top': False, 'ytick.right': False,
    'xtick.minor.visible': True, 'ytick.minor.visible': True,
    'xtick.major.size': 3.2, 'ytick.major.size': 3.2,
    'xtick.minor.size': 1.8, 'ytick.minor.size': 1.8,
    'legend.fancybox': False,
    'axes.grid': False, 'grid.alpha': 0.25, 'grid.linewidth': 0.6,
}, **_TRANSPARENT_LEGEND)

# 旧观感：改造前的 rcParams 逐字复制。唯一用途是"改结构不改外观"的回归对拍
# ——拿它出图和改造前的产物做像素比对，证明重构没动视觉。不要拿它当默认。
_LEGACY = dict(BASE, **{
    'font.family': ['Microsoft YaHei'],
    'font.size': 10, 'axes.titlesize': 12, 'axes.labelsize': 10,
    'xtick.labelsize': 10, 'ytick.labelsize': 10, 'legend.fontsize': 7,
    'figure.dpi': 130,
    'xtick.direction': 'out', 'ytick.direction': 'out',
    'xtick.top': False, 'ytick.right': False,
    'xtick.minor.visible': False, 'ytick.minor.visible': False,
    'xtick.major.size': 3.5, 'ytick.major.size': 3.5,
    'xtick.major.width': 0.8, 'ytick.major.width': 0.8,
    'legend.frameon': True, 'legend.framealpha': 0.0,
    'legend.edgecolor': 'none', 'legend.fancybox': True,
    'axes.grid': True, 'grid.alpha': 0.3, 'grid.linewidth': 0.8,
})

THEMES = {'origin': _ORIGIN, 'journal': _JOURNAL,
          'screen': _SCREEN, 'legacy': _LEGACY}

# rcParams 里没有"网格画主刻度还是连次刻度一起画"这一项，单独补一张表。
# 对数轴上 'both' 会画出每 decade 8 条细线：数据密时很吵，默认只画主网格，
# 要次网格就把对应主题改成 'both'。
GRID_WHICH = {'origin': 'major', 'journal': 'major',
              'screen': 'major', 'legacy': 'major'}

# ---------------------------------------------------------------------------
# 2. 配色：按"角色"取色，不按索引取色
# ---------------------------------------------------------------------------
# 现状是 AUTO_COLORS[idx % 10]，第 0 条永远是 tab10 的蓝、第 1 条永远是橙。
# 问题：同一条谱换个顺序就换颜色，"拟合线"在 9 张图里是 9 个颜色，读者无法
# 建立"蓝=实测、红=拟合"的稳定记忆。改成按角色取色后，颜色承载语义。
PALETTES = {
    # Okabe-Ito：色盲安全（红绿色盲可分辨），印刷黑白也能拉开灰度
    'okabe_ito': ['#0072B2', '#D55E00', '#009E73', '#CC79A7',
                  '#E69F00', '#56B4E9', '#F0E442', '#000000'],
    # Nature 系列常用（npg）：投稿最稳
    'npg': ['#E64B35', '#4DBBD5', '#00A087', '#3C5488',
            '#F39B7F', '#8491B4', '#91D1C2', '#DC0000'],
    'tab10': ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd',
              '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'],
    # 灰度 + 点型：纯黑白印刷 / 单色期刊用，靠 marker 而不是颜色区分
    'mono': ['#000000', '#4d4d4d', '#808080', '#b3b3b3',
             '#1a1a1a', '#666666', '#999999', '#cccccc'],
}

# 角色色：每个主题一套，保证"实测点/拟合线/置信带/次要"在全项目一致
ROLE = {
    'origin': {'data': '#000000', 'fit': '#C00000', 'band': '#C00000',
               'alt': '#2E5FA3', 'muted': '#808080', 'ref': '#C00000'},
    'journal': {'data': '#1a1a1a', 'fit': '#E64B35', 'band': '#E64B35',
                'alt': '#4DBBD5', 'muted': '#8c8c8c', 'ref': '#E64B35'},
    'screen': {'data': '#0072B2', 'fit': '#D55E00', 'band': '#D55E00',
               'alt': '#009E73', 'muted': '#8a93a2', 'ref': '#D55E00'},
}

_CURRENT = {'theme': 'screen', 'palette': 'okabe_ito'}


def C(role='data', alpha=None):
    """取当前主题下某个角色的颜色。role: data/fit/band/alt/muted/ref。"""
    hexv = ROLE.get(_CURRENT['theme'], ROLE['screen']).get(role, '#000000')
    if alpha is None:
        return hexv
    r, g, b = (int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return (r, g, b, alpha)


def series_color(i):
    """第 i 条谱的颜色：走调色板（按序），但保证跨图一致。"""
    pal = PALETTES.get(_CURRENT['palette'], PALETTES['okabe_ito'])
    return pal[i % len(pal)]


@contextlib.contextmanager
def apply_theme(name='screen', palette=None):
    """临时套用主题；退出时完整还原 rcParams（可嵌套）。

    用 rc_context 而不是 plt.style.use：后者是全局的，面板是多线程
    ThreadingHTTPServer，两个请求同时出图会互相改样式。
    """
    theme = THEMES.get(name) or THEMES['screen']
    old_pal = _CURRENT['palette']
    _CURRENT['theme'] = name if name in THEMES else 'screen'
    if palette:
        _CURRENT['palette'] = palette
    try:
        with mpl.rc_context(rc=copy.deepcopy(theme)):
            yield
    finally:
        _CURRENT['palette'] = old_pal


def set_theme(name='screen', palette=None):
    """进程级套用主题（不还原）。给服务启动时做兜底用。"""
    theme = THEMES.get(name) or THEMES['screen']
    mpl.rcParams.update(copy.deepcopy(theme))
    _CURRENT['theme'] = name if name in THEMES else 'screen'
    if palette:
        _CURRENT['palette'] = palette


# 逐项微调的键 → 生效方式。主题只是"一组默认值"，下面这些旋钮才是主体：
# 选完主题还能一项一项改，改完就是"自定义"。
# 图例底色：键必须是**完整 rcParam 名**（legend.frameon 等）。以前这里写成
# 短名 frameon/edgecolor，rcParams.update() 直接 KeyError，于是「图例底」
# 这个旋钮一按就崩（或被上层吞掉、表现为"没反应"）。
_LEGEND_BG = {
    # 透明：保留内边距、不画底色。和主题默认一致，列出来是为了显式可选
    'transparent': dict(_TRANSPARENT_LEGEND),
    'none':  dict(**{'legend.frameon': False, 'legend.framealpha': 0.0,
                     'legend.edgecolor': 'none'}),
    'white': dict(**{'legend.frameon': True, 'legend.framealpha': 1.0,
                     'legend.edgecolor': '0.75', 'legend.facecolor': 'white'}),
    'solid': dict(**{'legend.frameon': True, 'legend.framealpha': 1.0,
                     'legend.edgecolor': 'black', 'legend.facecolor': 'white'}),
    'clear': dict(**{'legend.frameon': True, 'legend.framealpha': 0.85,
                     'legend.edgecolor': '0.75', 'legend.facecolor': 'white'}),
}


def override(font=None, fs=None, tickin=None, box=None, minor=None,
             grid=None, lw=None, ms=None, legbg=None, legfs=None,
             ticklen=None, c_data=None, c_fit=None, leghalo=None,
             wmm=None, hmm=None, **kw):
    """在当前主题之上逐项覆盖 rcParams。必须在 apply_theme 的 with 块里调，
    退出时随 rc_context 一起还原，不会污染下一次出图。

    参数传 None 表示"这一项不动"，所以只改你想改的那一项。

    c_data / c_fit / leghalo / wmm / hmm 不落到 rcParams：它们由 server 出图时
    按语义直接取（单谱的实测色/拟合色、图例文字描边、画幅毫米），这里收下只是
    为了让 parse_style 的输出能整体 **kwargs 进来——以前少一个参数就 TypeError，
    表现为"改一下样式整张图 500"。**kw 兜住以后新增的键，不再炸。
    """
    if font:
        # 中文字体永远兜底在第二位：只写西文字体会让中文变成方块
        fam = [font] + ([c for c in ('Microsoft YaHei', 'SimSun')
                         if c != font])
        mpl.rcParams['font.family'] = fam
    if fs:
        mpl.rcParams.update({'font.size': float(fs),
                             'axes.labelsize': float(fs),
                             'axes.titlesize': float(fs) + 2,
                             'xtick.labelsize': float(fs) - 1,
                             'ytick.labelsize': float(fs) - 1})
    if tickin is not None:
        d = 'in' if tickin else 'out'
        mpl.rcParams.update({'xtick.direction': d, 'ytick.direction': d,
                             'xtick.top': bool(tickin),
                             'ytick.right': bool(tickin)})
    if box is not None:
        mpl.rcParams.update({'axes.spines.top': bool(box),
                             'axes.spines.right': bool(box)})
    if minor is not None:
        mpl.rcParams.update({'xtick.minor.visible': bool(minor),
                             'ytick.minor.visible': bool(minor)})
    if grid is not None:
        mpl.rcParams['axes.grid'] = bool(grid)
    if lw:
        mpl.rcParams['lines.linewidth'] = float(lw)
    if ms:
        mpl.rcParams['lines.markersize'] = float(ms)
    if ticklen:
        mpl.rcParams.update({'xtick.major.size': float(ticklen),
                             'ytick.major.size': float(ticklen)})
    if legfs:
        mpl.rcParams['legend.fontsize'] = float(legfs)
    if legbg in _LEGEND_BG:
        mpl.rcParams.update(_LEGEND_BG[legbg])


# 逐项覆盖表：默认值跟 screen 主题保持一致。前端样式面板已按用户要求删除，
# 这张表仍保留给 API 调用/对拍脚本用（传 style JSON 可临时覆盖，不改默认）。
STYLE_KEYS = {
    'font':    ('str', 'Microsoft YaHei'),
    'fs':      ('float', 12),
    'tickin':  ('bool', False),
    'box':     ('bool', True),
    'minor':   ('bool', True),
    'grid':    ('bool', False),
    'lw':      ('float', 2.0),
    'ms':      ('float', 3.5),
    'legbg':   ('str', 'transparent'),
    'legfs':   ('float', 9.5),
    'leghalo': ('float', 2.0),
    'ticklen': ('float', 3.2),
    # 画幅（mm）：0/留空 = 按图种默认。投稿基本只认毫米——单栏 89、双栏 183，
    # 按英寸给的图插进 Word 再缩放，字号和线宽就全乱了。
    'wmm':     ('float', 0),
    'hmm':     ('float', 0),
    # 颜色：单谱图"实测点/拟合线"两色；多谱图走 palette 依次取
    'c_data':  ('str', ''),
    'c_fit':   ('str', ''),
}


def parse_style(raw):
    """把前端传来的字符串字典转成 override() 能吃的类型。

    空串/缺省 = 不覆盖（返回里不出现这个键），这样"自动"和"关"能区分开。
    """
    out = {}
    for k, (typ, _) in STYLE_KEYS.items():
        v = (raw or {}).get(k)
        if v is None or v == '' or v == 'auto':
            continue
        try:
            if typ == 'bool':
                out[k] = str(v).lower() in ('1', 'true', 'yes', 'on')
            elif typ == 'float':
                out[k] = float(v)
            else:
                out[k] = str(v)
        except (TypeError, ValueError):
            continue
    return out


# ---------------------------------------------------------------------------
# 3. 轴装饰：一次调用补齐"期刊感"
# ---------------------------------------------------------------------------
def decorate(ax, xlabel=None, ylabel=None, title=None, *,
             equal=False, minor=None, grid=None, logx=None, logy=None,
             ncol_minor=4, hide_offset=False, grid_which=None):
    """把一张 ax 从 matplotlib 默认装饰成"能上期刊"的样子。

    做四件事（都是 matplotlib 默认不做、但 Origin/Igor 默认做的）：
      1. 四边框全开、刻度朝内、上下左右都有刻度
      2. 次刻度：线性轴每主刻度 4 分；对数轴每 decade 2..9
      3. 对数轴不显示 ×10^n 的 offset 文本（Origin 用 1E-6 直读）
      4. 轴标签与刻度之间留白（labelpad），避免标签贴刻度

    刻度方向、是否画次刻度、网格开不开、图例底色——全部从当前主题的
    rcParams 读，所以换主题只改 apply_theme('origin')，这里一行不用动。
    minor/logx/logy 传 None 表示自动（次刻度看 rcParams，对数看 ax 自己的 scale）。
    """
    if logx is None:
        logx = ax.get_xscale() == 'log'
    if logy is None:
        logy = ax.get_yscale() == 'log'
    if minor is None:
        minor = bool(mpl.rcParams.get('xtick.minor.visible', False))
    # 哪几条边框显示由主题决定（期刊单栏常去掉上/右框），不能一律 set_visible(True)
    for name, sp in ax.spines.items():
        sp.set_visible(bool(mpl.rcParams.get('axes.spines.' + name, True)))
        sp.set_linewidth(mpl.rcParams['axes.linewidth'])
        sp.set_color('black')
    # 上下左右刻度是否出现也跟主题走（期刊单栏常常不要上/右刻度）
    ax.tick_params(which='both', direction=mpl.rcParams['xtick.direction'],
                   top=mpl.rcParams.get('xtick.top', True),
                   right=mpl.rcParams.get('ytick.right', True))
    if minor:
        if logx:
            ax.xaxis.set_minor_locator(
                LogLocator(base=10, subs=tuple(range(2, 10)), numticks=100))
            ax.xaxis.set_minor_formatter(NullFormatter())
        else:
            ax.xaxis.set_minor_locator(AutoMinorLocator(ncol_minor))
        if logy:
            ax.yaxis.set_minor_locator(
                LogLocator(base=10, subs=tuple(range(2, 10)), numticks=100))
            ax.yaxis.set_minor_formatter(NullFormatter())
        else:
            ax.yaxis.set_minor_locator(AutoMinorLocator(ncol_minor))
    if hide_offset:
        for a in (ax.xaxis, ax.yaxis):
            f = a.get_major_formatter()
            if isinstance(f, ScalarFormatter):
                f.set_useOffset(False)
    if xlabel:
        ax.set_xlabel(xlabel)
    if ylabel:
        ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, pad=5)
    # 标签留白：只在已经有标签时补，避免给没标签的轴凭空造一个空标签
    _lp = mpl.rcParams.get('axes.labelpad', 4.0)
    if ax.get_xlabel():
        ax.xaxis.labelpad = _lp
    if ax.get_ylabel():
        ax.yaxis.labelpad = _lp
    if grid is None:
        grid = mpl.rcParams.get('axes.grid', False)
    if grid:
        which = grid_which or GRID_WHICH.get(_CURRENT['theme'], 'major')
        ax.grid(True, which=which,
                alpha=mpl.rcParams.get('grid.alpha', 0.25),
                lw=mpl.rcParams.get('grid.linewidth', 0.6))
    else:
        ax.grid(False)
    if equal:
        # Nyquist 必须 1:1：否则 45° 的扩散尾会被画成别的角度，弧的曲率也失真。
        # adjustable='box' 只收窄坐标框、不改数据范围，不会凭空补出一片空白。
        ax.set_aspect('equal', adjustable='box')
    return ax


def legend(ax, loc='upper left', ncol=1, frame=None, fontsize=None, **kw):
    """统一图例：默认白底细框（framealpha=1），不再让文字压数据。"""
    if frame is None:
        frame = mpl.rcParams.get('legend.frameon', True)
    leg = ax.legend(loc=loc, ncol=ncol, frameon=frame,
                    framealpha=mpl.rcParams.get('legend.framealpha', 1.0),
                    edgecolor=mpl.rcParams.get('legend.edgecolor', 'black'),
                    fancybox=mpl.rcParams.get('legend.fancybox', False),
                    fontsize=fontsize, **kw)
    if leg is not None and leg.get_frame() is not None:
        leg.get_frame().set_linewidth(0.6)
    return leg


# ---------------------------------------------------------------------------
# 4. 导出：物理尺寸 + 矢量
# ---------------------------------------------------------------------------
MM = 1 / 25.4
WIDTHS = {'single': 85, '1.5col': 114, 'double': 170, 'slide': 160}


def save(fig, path, w_mm=None, h_mm=None, dpi=600, formats=None,
         transparent=False, pad=0.02):
    """按物理尺寸导出；不给 w_mm 就沿用 fig 现有尺寸。

    formats: 默认按后缀；给 ('pdf','png') 就一次出两份（投稿用 pdf，预览用 png）。
    不用 bbox_inches='tight'：那会把画幅裁成内容外接框，同一批图宽度不一致，
    排版时对不齐。改用固定画幅 + 约束布局。
    """
    path = Path(path)
    if w_mm:
        w = w_mm * MM
        if h_mm:
            h = h_mm * MM
        else:  # 保持原宽高比
            fw, fh = fig.get_size_inches()
            h = w * fh / fw
        fig.set_size_inches(w, h)
    if fig.get_layout_engine() is None:
        fig.set_layout_engine('constrained')
        fig.get_layout_engine().set(w_pad=pad, h_pad=pad)
    outs = formats or (path.suffix.lstrip('.'),)
    made = []
    for ext in outs:
        p = path.with_suffix('.' + ext)
        kw = dict(dpi=dpi, transparent=transparent)
        if ext.lower() in ('png', 'jpg', 'jpeg', 'tif', 'tiff'):
            kw['facecolor'] = 'white'
        fig.savefig(p, **kw)
        made.append(p)
    return made
