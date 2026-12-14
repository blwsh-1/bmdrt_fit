# -*- coding: utf-8 -*-
"""ZView 风格的等效电路图（黑线、无节点圆点、元件比例更大）。

图上只画元件符号（Rs / R1 / CPE1 / W / Ws / Wo / L），**元件数值统一写在图下方**，
按「符号=数值」排成若干行（工程计数法：20.4 mΩ / 62.5 nH / 34 μS·sⁿ）。

为什么不在元件旁边标：V-K4 这类电路有 4 个 R‖CPE 块 + 扩散 + L，内联小字必然
压到极板或导线上（实测过一版，CPE 的 Q/n 直接盖在极板上）。统一放底下既不
遮挡，也方便和 ZView 的报表口径对照。

CPE 写 Q 与 n：Q 是 CPE 幅值，单位 S·sⁿ（不是法拉）；n=1 时才退化成理想电容，
这时才写 C=Q。

三种扩散元件必须都能画、都能出数值，且符号本身要能读出来：
  W  = 半无限          三道 45° 斜线，无边界
  Ws = 有限长**透射**   斜线 + 带缝的墙（导线从缝里穿过，tanh，x=L 处浓度固定）
  Wo = 有限长**阻挡**   斜线 + 实墙（coth，x=L 处无通量）
识别走两路：模型名后缀（LS 用连字符 V-K1-ZARC-Ws-L，bmdrt 贝叶斯用下划线
BAYES_V_K1_Ws）∪ 参数名（sigma/Aw → W；Rws+taus 或 Rws+tauD → Ws；
Rw/Rwo+taud/tauD → Wo）。只认后缀会漏掉带 -L 的模型，只认参数名分不清
Wo 与 Wshort（两者都叫 tauD）。
"""
from __future__ import annotations

import re

import numpy as np
from matplotlib.patches import Arc

#: 工程计数法前缀，从大到小；命中第一个 v/s ≥ 0.999 的档位
_ENG = ((1e9, 'G'), (1e6, 'M'), (1e3, 'k'), (1.0, ''),
        (1e-3, 'm'), (1e-6, 'μ'), (1e-9, 'n'), (1e-12, 'p'))


def _eng(v, unit=''):
    """1.234e-4 Ω → '123.4 μΩ'。None/非数值 → ''。"""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ''
    if not np.isfinite(v):
        return ''
    if v == 0.0:
        return ('0 ' + unit).strip()
    for s, p in _ENG:
        if abs(v) >= s * 0.999:
            return f'{v / s:.3g} {p}{unit}'.strip()
    return f'{v / 1e-15:.3g} f{unit}'.strip()


def _eng_q(v):
    """CPE 幅值 Q 的工程计数：1.15 S·sⁿ / 34 μS·sⁿ（n≠1 时量纲不是法拉）。"""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ''
    for s, p in _ENG:
        if abs(v) >= s * 0.999:
            return f'{v / s:.3g} {p}S·sⁿ'
    return f'{v / 1e-15:.3g} fS·sⁿ'


def _num(params, *keys):
    """按顺序取第一个能转成有限浮点的参数（兼容 Rct/R_ad 这类别名）。"""
    for k in keys:
        try:
            v = float(params.get(k))
        except (TypeError, ValueError):
            continue
        if np.isfinite(v):
            return v
    return None


def _lad(params):
    """吸附电感 L_ad：有就用，没有由 R_ad·tau_ad 算（bm_ad 的恒等式）。"""
    v = _num(params, 'L_ad')
    if v is not None:
        return v
    r = _num(params, 'R_ad')
    t = _num(params, 'tau_ad')
    return None if (r is None or t is None) else r * t


#: 扩散参数的排版名（下角标用 mathtext，否则 'τ_D' 里的下划线会缩成一个小台阶）
_RW_TXT = r'$R_\mathrm{W}$'
_TAU_TXT = r'$\tau_\mathrm{D}$'
_RAD_TXT = r'$R_\mathrm{ad}$'
_LAD_TXT = r'$L_\mathrm{ad}$'
_TAUAD_TXT = r'$\tau_\mathrm{ad}$'


def _diff_kind(model, params):
    """判这条拟合用的是哪种扩散 → 'W' / 'Ws' / 'Wo' / None。

    model 传大写名（内部自己 upper）。后缀匹配允许 `-W`/`-WS`/`-WO`/`_W`…
    并在其后接 `-L`（`V-K1-ZARC-Ws-L`）或 `_L` 的情形，所以分隔符与 L 都做可选。
    """
    m = str(model).upper()
    keys = [str(k) for k in (params or {})]
    suf = re.search(r"[-_](W[SO]?)(?:[-_]L)?$", m)
    tag = suf.group(1) if suf else None
    # bmdrt 结果显式写了 diffusion=None，别再从其它键名（如 sigma_mode）
    # 猜出一个扩散元件来。模型名后缀优先，所以只在没有后缀时短路。
    if tag is None and 'diffusion' in (params or {}):
        dv = params.get('diffusion')
        if dv is None or str(dv).strip().lower() in ('', 'none', 'null'):
            return None

    def has(*names):
        # 只认参数名本身或 sigma1/Aw2 这种带序号的变体。旧实现用
        # startswith('sigma')，把 bmdrt 的 sigma_mode='free' 当成扩散幅值，
        # 于是 diffusion=None 的 T16 也被画出一个 W。
        low = {k.lower() for k in keys}
        for n in names:
            nl = n.lower()
            if nl in low or any(re.fullmatch(re.escape(nl) + r'\d+', k)
                                for k in low):
                return True
        return False

    # 模型名后缀优先（它是显式的）：bmdrt 贝叶斯用下划线 BAYES_V_K1_Ws，
    # 最小二乘用连字符 V-K1-ZARC-Ws。以前把参数名判据放在前面，而 bm_core
    # 的**半无限** W 采样名恰好是 `Rw`（不是 Aw），于是 BAYES_V_K1_W 被
    # 误判成 Wo、画成带实墙的有限长扩散。
    if tag == 'WS':
        return 'Ws'
    if tag == 'WO':
        return 'Wo'
    if tag == 'W':
        return 'W'
    # 后缀没写才看参数名：Rws+taus → Ws；只有 Rwo（不是 Rw）+ tauD → Wo
    if has('Rws', 'taus'):
        return 'Ws'
    if has('Rwo', 'taud'):
        return 'Wo'
    if has('sigma', 'Aw'):
        return 'W'
    if re.search(r"(^|_)W$|_W_|RW", m):     # 旧模板 M3_arc_W / T05_RQ_Wo 之外的兜底
        return 'W'
    return None


def _diff_item(kind, params):
    """扩散元件在数值行里的那一段：'Wo: R_W=352 mΩ, τ_D=21 ms' / 'W: σ=1.24 Ω·s⁻½'。"""
    if kind == 'Wo':
        rw = _num(params, 'Rw1', 'Rwo1', 'Rwo', 'Rw')
        td = _num(params, 'taud1', 'taud', 'tauD')
    elif kind == 'Ws':
        rw = _num(params, 'Rws1', 'Rws')
        td = _num(params, 'taus1', 'taus', 'tauD')
    else:
        sg = _num(params, 'sigma1', 'sigma', 'Aw')
        return f'W: σ={sg:.3g} Ω·s⁻½' if sg is not None else ''
    parts = []
    if rw is not None:
        parts.append(f'{_RW_TXT}={_eng(rw, "Ω")}')
    if td is not None:
        parts.append(f'{_TAU_TXT}={_eng(td, "s")}')
    return f'{kind}: ' + ', '.join(parts) if parts else ''


def _cpe_txt(params, i, name):
    """'CPE1: Q=0.815 S·sⁿ, n=0.670'；n≈1 时写 'CPE1: C=68.6 mF'。

    i=0 表示 adr 族那种只有一个 CPE、参数名不带序号的写法（Q / n）。
    """
    q = _num(params, f'Q{i}', 'Q') if i else _num(params, 'Q')
    n = _num(params, f'n{i}', 'n') if i else _num(params, 'n')
    if q is None:
        return ''
    if n is not None and abs(n - 1.0) < 0.02:
        return f'{name}: C={_eng(q, "F")}'
    s = f'{name}: Q={_eng_q(q)}'
    if n is not None:
        s += f', n={n:.3f}'
    return s


def _wrap(items, width=104):
    """把 'A=1 · B=2 · …' 按行宽折行（不切断单项）。"""
    lines, cur = [], ''
    for it in [x for x in items if x]:
        if not cur:
            cur = it
        elif len(cur) + 3 + len(it) <= width:
            cur += ' · ' + it
        else:
            lines.append(cur)
            cur = it
    if cur:
        lines.append(cur)
    return lines


def _line_dy(ax, pt=13.0):
    """参数文字的行距（数据单位）。

    原来写死 0.25，只在默认画幅下刚好：电路越矮（y 轴数据跨度越小），
    0.25 数据单位对应的物理高度就越小，两行文字直接叠在一起——9 参数的
    自定义电路就是三行参数挤成一坨。改成按轴高折算：13 pt ≈ 9.2 pt 字号
    的 1.4 倍行距。
    """
    try:
        h_in = ax.get_position().height * ax.figure.get_size_inches()[1]
        lo, hi = ax.get_ylim()
        if h_in > 0:
            return max(pt * (hi - lo) / (h_in * 72.0), 1e-6)
    except Exception:                    # pragma: no cover
        pass
    return 0.25


def _chars_per_line(ax, fontsize=9.2):
    """按轴的**物理宽度**折算每行可容纳的字符数。

    原来写死 104 字，只在面板默认的 10 in 画布上刚好；画布一窄（或图被塞进
    小容器）文字就横向溢出画框。等宽近似取 0.58·fontsize，留 8% 余量。
    """
    try:
        w_in = ax.get_position().width * ax.figure.get_size_inches()[0]
    except Exception:                    # pragma: no cover
        w_in = 9.0
    return max(40, int(0.92 * w_in * 72.0 / (0.58 * fontsize)))


def _norm_params(model, params):
    """把 bmdrt voigt 的后验参数名翻译成面板口径（画图与数值行共用）。

    bm_core 的 V 族用 (R_inf, W, π_i, τ_i, φ_i, ζ_i) 参数化，图上要的是
    R_i‖CPE_i 的 (R, Q, n)。新结果已经在 fit_engine._bayes_voigt 里按逐样本
    换算、以 R1..RK/Q1..QK/n1..nK 落盘，这里只做名字映射；**旧结果**没有
    这些键时，至少把 Rs 与扩散项补上——原来整行数值全空，就是因为只认 Rs。
    """
    p = dict(params or {})
    if not re.match(r"BAYES_V_K\d+", str(model).upper()):
        return p
    if 'Rs' not in p and 'R_inf' in p:
        p['Rs'] = p['R_inf']
    if 'L1' not in p and 'L' in p:
        p['L1'] = p['L']
    return p


def draw_circuit(ax, model, params=None, stem="", show_values=True):
    """按 ZView 常见比例画电路：Rs 后紧跟 L，再是 R/CPE 弧，W 在最右。

    show_values=True 且 params 非空时，在图下方按「符号=数值」列出所有元件值。

    电路串优先从 `params['result_meta']['circuit_spec']` 读取；旧结果退回
    `params['spec']`。不再从模型名猜 X 特殊弧位置——X 换序后位置由 spec 决定。
    """
    import bm_circuit as C

    params = _norm_params(model, params or {})
    meta = params.get("result_meta") or {}
    spec = str(meta.get("circuit_spec") or params.get("spec") or "").strip()
    if spec and _draw_custom(ax, spec, params, stem=stem,
                             show_values=show_values):
        return
    if model.upper() == 'CUSTOM' and not spec:
        # 旧版 LS 结果没存 spec，不能拿固定模板硬画成错的电路。
        _of = C.set_circuit_font()
        ax.text(0.5, 0.5, '旧结果缺少自定义电路串\n请重新拟合后查看电路图',
                ha='center', va='center', transform=ax.transAxes,
                fontsize=11, color='#a32d2d')
        ax.axis('off')
        C.restore_font(_of)
        return
    old_font = C.set_circuit_font()
    INK = "#111111"
    items = []                 # 下方数值行的条目，按画图顺序追加
    try:
        m = model.upper()
        is_na = (m.startswith("T15") or m.startswith("T16") or
                 m.startswith("T17") or m.startswith("T18") or
                 "ADR" in m or "NESTED" in m)

        def wire(x0, y0, x1, y1=0.0, lw=1.6):
            ax.plot([x0, x1], [y0, y1], color=INK, lw=lw,
                    solid_capstyle="round", zorder=2)

        def res_h(x0, x1, y=0.0):
            C._wire(ax, x0, x0 + 0.12, y)
            C._resistor(ax, x0 + 0.12, x1 - 0.12, y, amp=0.12, n=6)
            C._wire(ax, x1 - 0.12, x1, y)

        def ind_h(x0, x1, y=0.0):
            C._wire(ax, x0, x0 + 0.12, y)
            C._inductor(ax, x0 + 0.12, x1 - 0.12, y, n=3, amp=0.12)
            C._wire(ax, x1 - 0.12, x1, y)

        def warburg_sym(x0, x1, y=0.0, kind='W', half=0.15):
            """三道 45° 斜线 + 边界标记：Ws 是带缝的墙（透射）、Wo 是实墙（阻挡）。

            缝留在导线高度上，视觉上「线穿过去了」；实墙则是「线到墙为止」。
            这比只换标签可靠 —— 打印成黑白也分得清。
            """
            span = x1 - x0
            d = span * 0.11
            xa = x0 + span * 0.16
            for i in range(3):
                xi = xa + i * span * 0.19
                ax.plot([xi, xi + d], [y - half, y + half],
                        color=INK, lw=1.9, zorder=3)
            last = xa + 2 * span * 0.19 + d
            # 必须显式传 y：wire 的签名是 wire(x0,y0,x1,y1=0.0)，
            # 少写一个参数就会从 (x0,y) 斜拉到主轴 y=0 —— n/a 族的 W 不在主轴上，
            # 于是每张图都多出两条斜贯全图的线（「异形电路图」的真凶）
            wire(x0, y, xa, y)
            wire(last, y, x1, y)
            if kind == 'Wo':
                xw = last + 0.09
                ax.plot([xw, xw], [y - half, y + half],
                        color=INK, lw=2.4, zorder=4)
            elif kind == 'Ws':
                xw = last + 0.09
                g = half * 0.55          # 缝开大一点：黑白打印也要能看出「线穿过去」
                ax.plot([xw, xw], [y - half, y - g], color=INK, lw=1.8, zorder=4)
                ax.plot([xw, xw], [y + g, y + half], color=INK, lw=1.8, zorder=4)

        def cpe_h(x, y, w=0.62, h=0.38):
            """水平支路里的 CPE：两块平行斜板 `//`，导线止于板外侧。

            **CPE 的符号就是 //**（两块板同向倾斜），不是「竖板 + 斜板」，也
            不是倒八 `\ /`（那是可变电容）。后端 _draw_custom.plates()、前端
            cbGlyph('Q') 都按这一个符号画，三处必须一致——早先前端画成 `|/`，
            同一个电路在弹窗和图里长得不一样。
            两块板对称放在 ±0.14 处，板间留 0.28 的白，2pt 线宽下也读得出是
            电容而不是短接。
            """
            p, d = 0.14, 0.05
            wire(x - w/2, y, x - p - 0.02, y)
            wire(x + p + 0.02, y, x + w/2, y)
            xs = d
            for off in (-p, p):            # 两块板同向倾斜 → //
                ax.plot([x + off - xs, x + off + xs], [y - h/2, y + h/2],
                        color=INK, lw=2.0, zorder=3)

        def res_v(x, y0, y1):
            n = 6
            ys = np.linspace(y0, y1, n + 2)
            xs = [x] + [x + (0.07 if i % 2 == 0 else -0.07)
                        for i in range(n)] + [x]
            ax.plot(xs, ys, color=INK, lw=1.6, zorder=3)

        def ind_v(x, y0, y1):
            n = 3
            h = (y1 - y0) / n
            for i in range(n):
                ax.add_patch(Arc((x, y0 + h*(i + 0.5)), 0.20, h,
                                 theta1=90, theta2=270, color=INK, lw=1.6))

        def lab(x, y, s, ha="center", size=11.5):
            ax.text(x, y, s, ha=ha, va="center", fontsize=size,
                    color=INK, zorder=5)

        def r_item(name, val):
            return f'{name}={_eng(val, "Ω")}' if val is not None else ''

        if not is_na:
            # ---- 串联族：Rs → L → (R1∥CPE1) → … → W ----
            # L 是串联电感（线缆/接触），按惯例紧挨 Rs 画；拟合电路串仍把
            # L 写在末尾（串联可交换），这里只改画的顺序，不动参数顺序。
            x = 0.40
            wire(x, 0, x + 0.35)
            res_h(x + 0.35, x + 1.50)
            lab(x + 0.92, 0.34, "Rs")
            items.append(r_item('Rs', _num(params, 'Rs', 'R1')))
            x += 1.50
            has_l = ("L" in params or "_L" in m
                     or bool(re.search(r"[-_]L$", m))
                     # bmdrt 全自动把判 L 的结论写在 include_L 里，模型名
                     # BMDRT_AUTO_K2 / BMDRT_K3 不带 -L 后缀。以前只认名字，
                     # 于是 detect_L 明明命中（include_L=1）图上却不画 L。
                     or bool(params.get("include_L"))
                     or any(re.fullmatch(r"L\d+", k) for k in params))
            wire(x, 0, x + 0.30)
            x += 0.30
            if has_l:
                ind_h(x, x + 1.00)
                lab(x + 0.50, 0.36, "L")
                _lv = _num(params, "L1", "L")
                # bmdrt 全自动只落 include_L 布尔标志，不落 L 的后验逐值；
                # 数值行别留一个空 "L="，明确写「已判含」。
                # 数值行走电路图字体（Times New Roman），中文会变方块，
                # 所以这里用 ASCII 标记，中文解释放在图外标题/说明里。
                items.append(f'L={_eng(_lv, "H")}' if _lv is not None
                             else 'L=detected (no value)')
                x += 1.00
                wire(x, 0, x + 0.30)
                x += 0.30
            nx = 1
            mm = __import__("re").search(r"(\d+)RQ", m)
            # 新规范名 V-K<n>-ZARC…：弧数直接从 K 读
            mk = __import__("re").match(r"V-K(\d+)-", m)
            # bmdrt 贝叶斯结果叫 BAYES_V_K<n>[_W|_Ws|_Wo][_L]，K 也要认出来，
            # 否则 K≥2 的贝叶斯电路会被画成单弧（旧结果里已经出现过）
            mb = __import__("re").match(r"BAYES_V_K(\d+)", m)
            # bmdrt 全自动的候选叫 BMDRT_AUTO_K<n> / BMDRT_K<n>，不带
            # V-K<n>- 前缀；以前没认出来，K1 与 K3 都回落到单弧，图一模一样。
            ma = __import__("re").match(r"BMDRT_(?:AUTO_)?K(\d+)", m)
            if mb:
                nx = int(mb.group(1))
            elif ma:
                nx = int(ma.group(1))
            elif mk:
                nx = int(mk.group(1))
            elif mm:
                nx = int(mm.group(1))
            elif "M2" in m or "_2RQ" in m:
                nx = 2
            nx = max(1, min(nx, 4))
            for i in range(nx):
                x0, x1 = x, x + 2.6
                ytop, ybot = 0.90, -0.90
                mid = (x0 + x1) / 2
                wire(x0, ytop, x0, ybot)
                wire(x1, ytop, x1, ybot)
                wire(x0, ytop, x0 + 0.55, ytop)
                res_h(x0 + 0.55, x1 - 0.55, ytop)
                wire(x1 - 0.55, ytop, x1, ytop)
                wire(x0, ybot, mid - 0.30, ybot)
                cpe_h(mid, ybot)
                wire(mid + 0.30, ybot, x1, ybot)
                # bm_topo 自动命名下弧电阻就是 R{i+1}（Rs 是串联电阻；
                # Q 计数与 R 独立，CPE{i+1} 读 Q{i+1}/n{i+1} 不变）
                lab(mid, ytop + 0.34, f"R{i+1}")
                items.append(r_item(f'R{i+1}', _num(params, f'R{i+1}')))
                lab(mid, ybot + 0.70, f"CPE{i+1}")
                items.append(_cpe_txt(params, i+1, f'CPE{i+1}'))
                x = x1
            # 扩散元件：W（半无限）/ Ws（tanh 透射）/ Wo（coth 阻挡），
            # 判定见 _diff_kind —— 后缀 + 参数名两路，带 -L 的模型也认
            kind = _diff_kind(m, params)
            if kind:
                wire(x, 0, x + 0.35)
                warburg_sym(x + 0.35, x + 1.55, 0.0, kind)
                lab(x + 0.95, 0.34, kind)
                items.append(_diff_item(kind, params))
                x += 1.55
            wire(x, 0, x + 0.45)
            x_end = x + 0.45
            y_low = -1.25                 # CPE 极板最低点
            ax.set_ylim(-1.65, 1.65)
        else:
            # ---- n/a 族：adr（三支路并联）+ nested（梯形） ----
            # 画法参照《一些复杂阻抗谱可能对应的电路图及参考文献》第 9、28 页：
            # 并联支路一律**向右**汇到同一根竖直母线，CPE 画在**横轨**上
            # （两块竖板 →||→），串联 R 落在下一层横轨，节点用短竖线接下一层。
            # 这样 CPE 不再挂在竖线上，也就不存在「竖线穿过极板」的歧义。
            Y = 0.0
            x = 0.38
            wire(x, Y, x + 0.32, Y)
            res_h(x + 0.32, x + 1.47, Y)
            lab(x + 0.90, Y + 0.34, "Rs")
            items.append(r_item('Rs', _num(params, 'Rs')))
            x += 1.47
            # 顶层串联 L（include_L 时才拟合）：按惯例紧挨 Rs 右侧，
            # 并联块整体右移；这里只改画的顺序，不改拟合参数顺序。
            _ltop = _num(params, 'L1', 'L')
            # 与 V 族一致：bmdrt 可能只落 include_L 标志而没有 L 逐值
            if _ltop is not None or bool(params.get('include_L')):
                wire(x, Y, x + 0.32, Y)
                x += 0.32
                ind_h(x, x + 1.00, Y)
                lab(x + 0.50, Y + 0.36, "L")
                items.append(f'L={_eng(_ltop, "H")}' if _ltop is not None
                             else 'L=detected (no value)')
                x += 1.00
            wire(x, Y, x + 0.40, Y)
            x += 0.40                    # 第一个节点
            is_adr = m.startswith("T15") or "ADR" in m
            if is_adr:
                # Rs + [CPE1 ∥ (Rct) ∥ (R_ad∥L_ad)]：三条支路挂同一对母线
                x0 = x
                xc = x0 + 2.65
                x1 = x0 + 5.30
                yt, ym, yb = 0.98, 0.0, -0.98
                bi = 0.32                # 第三支路方框的子横轨到支路轴线的距离
                wire(x0, yt, x0, yb)
                wire(x1, yt, x1, yb)
                # 支路 1：CPE1（上边）—— 横轨在极板处断开，不能一条直线穿过去
                wire(x0, yt, xc - 0.30, yt)
                cpe_h(xc, yt, h=0.50)
                wire(xc + 0.30, yt, x1, yt)
                # 极板顶到 yt+0.25，标签中心给到 +0.46，否则文字下缘压板
                lab(xc, yt + 0.46, "CPE1")
                items.append(_cpe_txt(params, 0, 'CPE1'))
                # 支路 2：Rct（中线，与进线同高；锯齿处同样不压直线）
                # adr 的扩散串在 Rct 之后（Qw ∥ Rct+Z_diff ∥ RL），以前
                # 只画 Rct，带扩散的 adr 结果会少一个 W。
                kind_adr = _diff_kind(m, params)
                r_end = xc + (0.20 if kind_adr else 0.58)
                wire(x0, ym, xc - 0.58, ym)
                res_h(xc - 0.58, r_end, ym)
                if kind_adr:
                    w0, w1 = r_end + 0.10, r_end + 1.10
                    wire(r_end, ym, w0, ym)   # 别在 Rct 与 W 之间留断线
                    warburg_sym(w0, w1, ym, kind_adr)
                    lab((w0 + w1) / 2, ym + 0.34, kind_adr)
                    items.append(_diff_item(kind_adr, params))
                    wire(w1, ym, x1, ym)
                else:
                    wire(r_end, ym, x1, ym)
                lab(xc - (0.19 if kind_adr else 0.0), ym + 0.32, "Rct")
                items.append(r_item('Rct', _num(params, 'Rct', 'R1')))
                # 支路 3：R_ad ∥ L_ad —— 方框（上边 R_ad、下边 L_ad），
                # 模型里 z_rl_parallel 是 R∥L，不是 R+L 串联。
                # 方框宽度取 1.16，与上面 Rct 的锯齿同长，上下对齐。
                xs, xe = xc - 0.58, xc + 0.58
                wire(x0, yb, xs, yb)
                wire(xs, yb - bi, xs, yb + bi)
                wire(xe, yb - bi, xe, yb + bi)
                res_h(xs, xe, yb + bi)
                ind_h(xs, xe, yb - bi)
                wire(xe, yb, x1, yb)
                lab(xc, yb + bi + 0.32, _RAD_TXT)
                lab(xc, yb - bi - 0.32, _LAD_TXT)
                items.append(r_item(_RAD_TXT, _num(params, 'R_ad', 'R2')))
                _tad = _num(params, 'tau_ad')
                if _tad is not None:
                    items.append(f'{_TAUAD_TXT}={_eng(_tad, "s")}')
                items.append(f'{_LAD_TXT}={_eng(_lad(params), "H")}')
                x = x1
                y_low, y_hi = -1.82, 1.62
            else:
                layers = 3 if "T18" in m else (1 if "T17" in m else 2)
                kind = _diff_kind(m, params)
                _has_p = any(k in params for k in ('R_ad', 'tau_ad'))
                _lad_only = (not _has_p) and _num(params, 'L_ad') is not None
                # 横轨竖向间距：W 的斜线要 ±0.15、R_ad∥L_ad 的方框要 ±0.32，
                # 挤在 0.56 里会顶到上一根横轨（实测 CPE 极板和 W 斜线糊在一起）
                dyy = 0.56 if not (kind or _has_p) else 0.92
                cell = 1.70                  # 相邻节点的水平间距
                xs = [x + cell * i for i in range(layers)]
                # 末条横轨的终点：有 W 时多留一格放斜线
                xT = xs[-1] + cell + (1.45 if kind else 0.0)
                # R_ad ∥ L_ad 是**串联**在 R_L 之后的（拓扑 R+(Qw|(R+RL))），
                # 画在同一根横轨上：上下两条子轨 + 左右竖线的小方框。
                # 以前另起一层横轨、再用两根竖线吊下去 —— 那就是「悬空大框」的异形图。
                if _has_p or _lad_only:
                    box_w = 1.30
                elif 'Q_b' in params:
                    box_w = 1.60
                else:
                    box_w = 0.0
                # 方框右边到右母线多留一点，否则两条竖线贴在一起看着像重线
                xR = xT + (0.10 + box_w if box_w else 0.0) + (0.65 if box_w else 0.45)

                def rc(i):
                    return -2.0 * i * dyy           # CPE_i 所在横轨

                def rr(i):
                    return -(2.0 * i + 1.0) * dyy   # R_i 所在横轨

                for i, xi in enumerate(xs):
                    # 节点竖线：i=0 从入口横轨下来，i>0 从上一层的 R 横轨下来
                    wire(xi, rc(i) if i == 0 else rr(i - 1), xi, rr(i))
                    # 并联 CPE 走横轨到右母线（CPE 在横线上，不在竖线上）
                    xc = xi + 1.05
                    wire(xi, rc(i), xc - 0.30, rc(i))
                    cpe_h(xc, rc(i))
                    wire(xc + 0.30, rc(i), xR, rc(i))
                    lab(xc, rc(i) + 0.46, f"CPE{i+1}")
                    items.append(_cpe_txt(params, i + 1, f'CPE{i+1}'))
                    # 串联 R_i：i<L-1 到下一个 CPE 节点，i=L-1 到末节点（可带扩散）
                    xto = xs[i + 1] if i < layers - 1 else xT
                    r0 = xi + 0.15
                    r1 = min(xi + 1.25, xto - 0.15)
                    wire(xi, rr(i), r0, rr(i))
                    res_h(r0, r1, rr(i))
                    lab((r0 + r1) / 2, rr(i) + 0.30, f"R{i+1}")
                    items.append(r_item(f'R{i+1}', _num(params, f'R{i+1}')))
                    if i == layers - 1 and kind:
                        # 扩散元件串在 R_L 与末节点之间（模型里它在最内层节点）。
                        # 从 r1 直接起画：以前留 0.15 的缝、又不补线，图上 R1 和 W 是断开的
                        w0, w1 = r1, r1 + 1.10
                        warburg_sym(w0, w1, rr(i), kind)
                        lab((w0 + w1) / 2, rr(i) + 0.34, kind)
                        items.append(_diff_item(kind, params))
                        wire(w1, rr(i), xto, rr(i))
                    else:
                        wire(r1, rr(i), xto, rr(i))
                yl = rr(layers - 1)
                if _has_p:
                    # 末条横轨上串一个 R_ad ∥ L_ad 方框（与 adr 支路 3 同一画法）
                    bi = 0.32
                    xs_, xe_ = xT + 0.10, xT + 0.10 + box_w
                    wire(xT, yl, xs_, yl)
                    wire(xs_, yl - bi, xs_, yl + bi)
                    wire(xe_, yl - bi, xe_, yl + bi)
                    res_h(xs_, xe_, yl + bi)
                    ind_h(xs_, xe_, yl - bi)
                    # 偏移要压过电阻锯齿/电感弧的高度（0.12）再留白，
                    # 0.26 在层数多、纵向被压扁时会贴到符号上
                    lab((xs_ + xe_) / 2, yl + bi + 0.34, _RAD_TXT)
                    lab((xs_ + xe_) / 2, yl - bi - 0.34, _LAD_TXT)
                    items.append(r_item(_RAD_TXT, _num(params, 'R_ad')))
                    _tad = _num(params, 'tau_ad')
                    if _tad is not None:
                        items.append(f'{_TAUAD_TXT}={_eng(_tad, "s")}')
                    items.append(f'{_LAD_TXT}={_eng(_lad(params), "H")}')
                    wire(xe_, yl, xR, yl)
                    # 母线只到横轨（yl）为止：再往下拉到 yl-bi 会在方框右下角
                    # 留一截悬空竖线（图上「多出来的一条线」）
                    ybot = yl
                elif _lad_only:
                    # 串联支路：L_ad 直接接在 R_L 之后的同一根横轨上
                    ind_h(xT + 0.10, xR - 0.05, yl)
                    lab((xT + xR) / 2, yl + 0.30, _LAD_TXT)
                    items.append(f'{_LAD_TXT}={_eng(_num(params, "L_ad"), "H")}')
                    ybot = yl
                elif 'Q_b' in params:
                    yrad = yl - dyy
                    wire(xT, yl, xT, yrad)
                    xcb = (xT + xR) / 2
                    wire(xT, yrad, xcb - 0.30, yrad)
                    cpe_h(xcb, yrad)
                    wire(xcb + 0.30, yrad, xR, yrad)
                    lab(xcb, yrad + 0.30, 'CPE_b')
                    _nb = params.get('n_b')
                    items.append('CPE_b: Q=' + _eng_q(params['Q_b'])
                                 + (f', n={_nb:.3f}' if _nb is not None else ''))
                    ybot = yrad
                else:
                    ybot = yl
                # 公共右母线：从入口横轨一路拉到最下面那条支路
                wire(xR, 0.0, xR, ybot)
                x = xR
                # 画幅下沿按**实际画到的最低处**算：R_ad∥L_ad 方框比右母线低，
                # 用 ybot 会把它和 L_ad 标签裁掉
                _lowest = (yl - bi) if _has_p else ybot
                y_low, y_hi = _lowest - 0.55, 0.55
            wire(x, Y, x + 0.40, Y)
            x_end = x + 0.40
            ax.set_ylim(y_low, y_hi)

        # ---- 元件数值：统一放在图下方，一行一个「符号=数值」列表 ----
        ax.set_xlim(0, x_end)
        lines = _wrap(items, width=_chars_per_line(ax)) if show_values else []
        if lines:
            y0 = y_low - 0.30
            dy = _line_dy(ax)
            x_txt = 0.02 * x_end
            for i, ln in enumerate(lines):
                # 续行缩进，读起来知道还是同一串参数
                ax.text(x_txt + (0.03 * x_end if i else 0.0), y0 - dy * i, ln,
                        ha="left", va="top", fontsize=9.2, color="#333333")
            need = y0 - dy * (len(lines) - 1) - 0.18
            lo, hi = ax.get_ylim()
            if need < lo:
                ax.set_ylim(need, hi)
        ax.axis("off")
    finally:
        C.restore_font(old_font)


# --------------------------------------------------------------------------
# 任意电路串的通用画法（自定义电路）
# --------------------------------------------------------------------------
# 布局规则和 ZView 画复杂电路的习惯一致：
#   串联 → 元件横排，中间用短导线连；
#   并联 → 上下堆叠，左右各一根竖母线，支路从母线进出。
# 全部在「块」（宽 × 高）上递归：先 measure 再 render，父块只关心子块的
# 外框，所以任意嵌套深度都能画，不需要为每个拓扑写一份硬编码坐标。
_EL_W = {'R': 1.26, 'C': 0.66, 'Q': 0.66, 'Qw': 0.66,
         'L': 1.26, 'W': 1.06, 'Wo': 1.06, 'Ws': 1.06, 'RL': 1.42}
_EL_H = {'R': 0.26, 'C': 0.46, 'Q': 0.46, 'Qw': 0.46,
         'L': 0.30, 'W': 0.36, 'Wo': 0.36, 'Ws': 0.36, 'RL': 1.30}
_LAB_H = 0.40          # 元件符号上方给标签留的高度
_S_GAP = 0.34          # 串联相邻元件之间的导线长度
_BUS_W = 0.42          # 并联块左右母线到支路内容的留白
_B_GAP = 0.30          # 并联相邻支路之间的竖向间距


def _warb_sym(ax, x0, x1, y, kind='W', ink='#111111', half=0.15):
    """三道 45° 斜线；Ws 加带缝的墙，Wo 加实墙（与 V 族画法同一符号）。"""
    span = x1 - x0
    d = span * 0.11
    xa = x0 + span * 0.16
    for i in range(3):
        xi = xa + i * span * 0.19
        ax.plot([xi, xi + d], [y - half, y + half],
                color=ink, lw=1.9, zorder=3)
    last = xa + 2 * span * 0.19 + d
    ax.plot([x0, xa], [y, y], color=ink, lw=1.6, zorder=2)
    ax.plot([last, x1], [y, y], color=ink, lw=1.6, zorder=2)
    if kind == 'Wo':
        xw = last + 0.09
        ax.plot([xw, xw], [y - half, y + half], color=ink, lw=2.4, zorder=4)
    elif kind == 'Ws':
        xw = last + 0.09
        g = half * 0.55
        ax.plot([xw, xw], [y - half, y - g], color=ink, lw=1.8, zorder=4)
        ax.plot([xw, xw], [y + g, y + half], color=ink, lw=1.8, zorder=4)


def _draw_custom(ax, spec, params, stem="", show_values=True):
    """按电路串递归画图。成功返回 True；解析失败返回 False（调用方退回旧画法）。"""
    import bm_circuit as C
    import bm_topo as T

    try:
        root = T.parse(spec)
        T.assign_params(root)      # 挂上参数名，和拟合时 build_circuit 完全一致
    except Exception:
        return False

    INK = "#111111"
    old_font = C.set_circuit_font()
    items = []
    try:
        # 显示名与面板统一：Q/Qw → CPE1、CPE2…（文档顺序，共用计数），
        # 其余元件参数名本身就是显示名（Rs / R1 / R2 / C1 / L1 / sigma1…）
        disp = {}
        _qc = 0
        for _nd in T._iter_nodes(root):
            if _nd.elem in ('Q', 'Qw'):
                _qc += 1
                disp[id(_nd)] = f'CPE{_qc}'
        # 改名前的旧结果兜底：参数键名对不上（旧 R1/R2/Rrl1… vs 新 Rs/R1/R2…）
        # 且个数一致时，**整体**按文档顺序对位取值。不能逐名回退——旧字典里的
        # R1/R2 与新名字部分重叠，按名直查会拿错值（实测 R1 显示成了 Rs 的值）。
        _all_names = [p[0] for _nd in T._iter_nodes(root) for p in _nd.params]
        _numkeys = {k for k, v in params.items()
                    if isinstance(v, (int, float, np.floating))
                    and not isinstance(v, bool) and np.isfinite(v)}
        _pvals = [float(params[k]) for k in params
                  if k in _numkeys and np.isfinite(float(params[k]))]
        _use_pos = (_numkeys != set(_all_names)
                    and len(_pvals) == len(_all_names))
        _pos = (dict(zip(_all_names, _pvals)) if _use_pos else {})

        def gv(nm):
            v = None if _use_pos else _num(params, nm)
            return v if v is not None else _num(_pos, nm)

        def wire(x0, y0, x1, y1=None, lw=1.6):
            if y1 is None:
                y1 = y0
            ax.plot([x0, x1], [y0, y1], color=INK, lw=lw,
                    solid_capstyle="round", zorder=2)

        def res_h(x0, x1, y):
            wire(x0, y, x0 + 0.12, y)
            C._resistor(ax, x0 + 0.12, x1 - 0.12, y, amp=0.12, n=6)
            wire(x1 - 0.12, y, x1, y)

        def ind_h(x0, x1, y):
            wire(x0, y, x0 + 0.12, y)
            C._inductor(ax, x0 + 0.12, x1 - 0.12, y, n=3, amp=0.12)
            wire(x1 - 0.12, y, x1, y)

        def plates(x0, x1, y, tilted=True, h=0.46):
            r"""CPE = 两块平行斜板 `//`（与 V 族 cpe_h 同一符号）；理想电容 = 直板。

            **// 就是 CPE 的约定符号**，不是可变电容的倒八 `\ /`。三处必须
            同一个符号：这里、V 族的 cpe_h()、前端的 cbGlyph('Q')。
            导线止于板外侧。
            """
            xc = (x0 + x1) / 2.0
            p, d = 0.13, 0.05
            wire(x0, y, xc - p - 0.02, y)
            wire(xc + p + 0.02, y, x1, y)
            xs = (d if tilted else 0.0)
            for off in (-p, p):            # 两块板同向倾斜 → //
                ax.plot([xc + off - xs, xc + off + xs],
                        [y - h / 2, y + h / 2],
                        color=INK, lw=2.0, zorder=3)

        def lab(x, y, s, size=11.0):
            ax.text(x, y, s, ha="center", va="center", fontsize=size,
                    color=INK, zorder=5)

        def kids_of(n):
            """画图顺序：顶层串联 L 紧挨 Rs 右侧（只影响画法，不改电路串）。

            拟合电路串仍写 'R + … + L'，参数顺序与旧结果保持一致；这里只把
            Rs 所在串联支路上的 L 前移。bm_topo 会把 'R + ARC + W + L' 解成
            「(R + ARC + W) + L」两层串联，所以先摊平同一串联链再重排。
            没有 Rs 的串联（例如 R1∥L 支路内部）保持原顺序。
            """
            if n.kind != 'series':
                return n.children

            def flat(m):
                out = []
                for c in m.children:
                    if c.kind == 'series':
                        out.extend(flat(c))
                    else:
                        out.append(c)
                return out

            kids = flat(n)

            def pnames(c):
                return [str(p[0]).upper() for p in getattr(c, 'params', [])]

            rs_i = next((i for i, c in enumerate(kids)
                         if c.kind == 'elem' and c.elem == 'R'
                         and 'RS' in pnames(c)), None)
            if rs_i is None:
                return kids
            li = [i for i, c in enumerate(kids)
                  if c.kind == 'elem' and c.elem == 'L'
                  and any(k in ('L', 'L1') for k in pnames(c))]
            if not li:
                return kids
            ls = [kids[i] for i in li]
            rest = [c for i, c in enumerate(kids) if i not in set(li)]
            ri = rest.index(kids[rs_i])
            return rest[:ri + 1] + ls + rest[ri + 1:]

        def measure(n):
            if n.kind == 'elem':
                return _EL_W[n.elem], _EL_H[n.elem] + _LAB_H
            ws, hs = zip(*[measure(c) for c in kids_of(n)])
            if n.kind == 'series':
                return sum(ws) + _S_GAP * (len(ws) - 1), max(hs)
            # 支路内容与母线之间留 0.26 的导线：不留的话最宽的那条支路会
            # 正好贴到母线上，看上去像画了两道并行竖线
            return max(ws) + 2 * (_BUS_W + 0.26), sum(hs) + _B_GAP * (len(hs) - 1)

        def value_items(n):
            """按电路串顺序生成「符号=数值」，用与面板统一的显示名。"""
            names = [p[0] for p in n.params]
            t = n.elem
            v = [gv(nm) for nm in names]
            if t == 'R':
                if v[0] is not None:
                    return [f'{names[0]}={_eng(v[0], "Ω")}']
            elif t in ('Q', 'Qw'):
                if v[0] is not None:
                    s = f'{disp.get(id(n), names[0])}: Q={_eng_q(v[0])}'
                    if len(v) > 1 and v[1] is not None:
                        s += f', n={v[1]:.3f}'
                    return [s]
            elif t == 'C':
                if v[0] is not None:
                    return [f'{names[0]}={_eng(v[0], "F")}']
            elif t == 'L':
                if v[0] is not None:
                    return [f'{names[0]}={_eng(v[0], "H")}']
            elif t == 'W':
                if v[0] is not None:
                    return [f'W: σ={v[0]:.3g} Ω·s⁻½']
            elif t in ('Wo', 'Ws'):
                parts = [f'{names[i]}={_eng(v[i], "Ω" if i == 0 else "s")}'
                         for i in range(len(v)) if v[i] is not None]
                if parts:
                    return [f'{t}: ' + ', '.join(parts)]
            elif t == 'RL':
                if v[0] is not None:
                    s = f'{names[0]} || L: R={_eng(v[0], "Ω")}'
                    if len(v) > 1 and v[1] is not None:
                        s += f', τ={_eng(v[1], "s")}'
                    return [s]
            return []

        def elem(n, x0, yc, w):
            t = n.elem
            names = [p[0] for p in n.params]
            x1 = x0 + w
            xc = (x0 + x1) / 2.0
            if t == 'R':
                res_h(x0, x1, yc)
                lab(xc, yc + 0.32, names[0])
            elif t in ('Q', 'Qw'):
                plates(x0, x1, yc, tilted=True)
                lab(xc, yc + 0.40, disp.get(id(n), names[0]))
            elif t == 'C':
                plates(x0, x1, yc, tilted=False)
                lab(xc, yc + 0.40, names[0])
            elif t == 'L':
                ind_h(x0, x1, yc)
                lab(xc, yc + 0.32, names[0])
            elif t in ('W', 'Wo', 'Ws'):
                _warb_sym(ax, x0, x1, yc, t, INK)
                lab(xc, yc + 0.38, t)
            elif t == 'RL':
                # R∥L：上边 R、下边 L，两侧竖母线接回主线（adr 族同一画法）
                xa, xb = x0 + 0.10, x1 - 0.10
                yt, yb = yc + 0.34, yc - 0.34
                wire(xa, yb, xa, yt)
                wire(xb, yb, xb, yt)
                wire(x0, yc, xa, yc)
                wire(xb, yc, x1, yc)
                res_h(xa, xb, yt)
                ind_h(xa, xb, yb)
                lab((xa + xb) / 2, yt + 0.32, names[0])
                lab((xa + xb) / 2, yb - 0.30, "L", size=10.5)
            items.extend(value_items(n))

        def render(n, x0, yc, w, h):
            if n.kind == 'elem':
                elem(n, x0, yc, w)
                return
            if n.kind == 'series':
                cur = x0
                for c in kids_of(n):
                    cw, ch = measure(c)
                    render(c, cur, yc, cw, ch)
                    cur += cw
                    if cur < x0 + w - 1e-9:
                        wire(cur, yc, cur + _S_GAP, yc)
                        cur += _S_GAP
                return
            # 并联：支路从上到下依次排，左右母线跨满整块
            inner = w - 2 * _BUS_W
            kids = [(measure(c), c) for c in n.children]
            total = sum(k[0][1] for k in kids) + _B_GAP * (len(kids) - 1)
            # 按电路串里的书写顺序自上而下排（| 左边在上），读图和读串一致
            y = yc + total / 2.0
            y_top = y_bot = None
            for (cw, ch), c in kids:
                yb = y - ch / 2.0
                cxc = x0 + _BUS_W + (inner - cw) / 2.0
                wire(x0 + _BUS_W, yb, cxc, yb)
                render(c, cxc, yb, cw, ch)
                wire(cxc + cw, yb, x0 + w - _BUS_W, yb)
                if y_top is None:
                    y_top = yb
                y_bot = yb
                y -= ch + _B_GAP
            wire(x0 + _BUS_W, y_top, x0 + _BUS_W, y_bot)
            wire(x0 + w - _BUS_W, y_top, x0 + w - _BUS_W, y_bot)
            # 进出线：块边缘 ↔ 母线。不补这一段，母线和块边界之间是空白，
            # 看着像断线（嵌套时尤其明显）
            wire(x0, yc, x0 + _BUS_W, yc)
            wire(x0 + w - _BUS_W, yc, x0 + w, yc)

        w, h = measure(root)
        x_lead = 0.45
        wire(x_lead - 0.35, 0.0, x_lead, 0.0)
        render(root, x_lead, 0.0, w, h)
        x_end = x_lead + w + 0.45
        wire(x_lead + w, 0.0, x_end - 0.10, 0.0)

        y_lo, y_hi = -h / 2 - 0.45, h / 2 + 0.45
        ax.set_xlim(0, x_end)
        ax.set_ylim(y_lo, y_hi)

        lines = _wrap(items, width=_chars_per_line(ax)) if show_values else []
        if lines:
            y0 = y_lo - 0.30
            dy = _line_dy(ax)
            x_txt = 0.02 * x_end
            for i, ln in enumerate(lines):
                ax.text(x_txt + (0.03 * x_end if i else 0.0), y0 - dy * i, ln,
                        ha="left", va="top", fontsize=9.2, color="#333333")
            need = y0 - dy * (len(lines) - 1) - 0.18
            lo, hi = ax.get_ylim()
            if need < lo:
                ax.set_ylim(need, hi)
        ax.axis("off")
        return True
    finally:
        C.restore_font(old_font)
