# 出图技术栈重构方案

> 触发：面板 03 页的「主题 / 配色」两个下拉看不出效果，且无法逐项编辑。
> 结论：**能重构，而且值得**——但要先把「渲染质量」和「编辑自由度」拆成两件事，
> 否则会选错方案（比如为了"能自由编辑"去上 Vega-Lite，结果丢掉投稿级排版）。

---

## 0. 先把三个具体问题说清楚

| 你看到的 | 实际原因 | 处理 |
|---|---|---|
| 配色下拉（okabe_ito/npg/...）选了没反应 | **设计缺陷**：单谱图里只有一条谱，`idx=0`，点和线都取 `palette[0]`，换调色板当然看不出差别 | 已改：单谱图（Nyquist/残差/KK 重建）改走「实测 vs 拟合」双色，`palette[0]` 给点、`palette[1]` 给线 |
| 图例变成白底了 | 我上一轮改的：原来 `framealpha=0`，图例文字直接压在数据点上 | 改成可选项（白底 / 半透 / 无框），默认白底 |
| 三个主题（screen/origin/journal）没什么用 | **设计缺陷**：主题只是三套预设，没有旋钮；而且三者差异集中在刻度方向与边框，单看一张 Nyquist 确实不明显 | 方案核心：主题降级为"起点"，真正的编辑面是一组可调参数（spec） |

第三条是根因：**给的是套餐，你要的是旋钮。**

---

## 1. 需求拆成两件事

| | A. 渲染质量 | B. 编辑自由度 |
|---|---|---|
| 要解决 | 图能不能直接投稿（字体、刻度、边框、图例、矢量导出、面板标签） | 能不能像 Origin 那样双击改任意元素 |
| 决定因素 | **渲染引擎** | **数据模型 + UI**，跟引擎关系不大 |
| 现状 | 手工补了 348 行 `figstyle.py` | 只有 3 个预设 + 6 个粗粒度开关 |

两件事必须分开选型。混在一起谈，最容易的结论是"上 Vega-Lite 全量重写"——那样 B 能解决，A 会倒退。

---

## 2. 候选方案对比

| 方案 | 定位 | 解决 A | 解决 B | 接入成本 | 风险 |
|---|---|---|---|---|---|
| **matplotlib + 自维护 figstyle**（现状） | 全手写样式层 | 中 | 否 | — | 样式代码自己养，越写越像半个绘图库 |
| **UltraPlot 2.7.x** | matplotlib 的封装层（ProPlot 后继，MIT，活跃） | **高** | 部分（`format()` 是编辑面） | 1–2 天 | 依赖增加；有默认行为坑（见 §4.2） |
| SciencePlots | 一批 `.mplstyle` 期刊样式表 | 中 | 否 | 2 小时 | 只管样式，不管布局/导出 |
| Vega-Lite + vl-convert + vega-embed | 声明式 spec，浏览器原生交互 | 中（排版控制弱） | **高** | 1–2 周 | 11 种图全重写；丢掉 matplotlib 的字体/次刻度/物理尺寸控制 |
| Plotly | 交互图 | 低（静态导出弱） | 中 | 3–5 天 | 投稿级静态图不达标（需 kaleido，字体嵌入差） |
| ECharts | Web 图表 | 低 | 中 | 3–5 天 | 同上，偏 dashboard 不偏论文 |
| LabPlot / Veusz / SciDAVis | 桌面软件，Origin 平替 | 高 | **高**（原生） | — | 解决不了"面板里批量出图"，要人工一条条画 |

**排除逻辑**：
- Vega-Lite 只在"目标是网页版 Origin（拖拽、缩放、tooltip）"时才成立，且要接受排版精度倒退。
- 桌面软件对"批量 9 条谱、11 种图、一键出图"这个场景是倒退。
- Plotly / ECharts 的强项是交互，不是印刷。

---

## 3. 推荐方案

**UltraPlot 作渲染后端 + 一份 style spec + 面板属性面板。**
保留现有 `figstyle` 的**接口**（`apply_theme / decorate / save`），只换**实现**——这样 `server.py` 的 11 个分支一行不用改。

```
数据 (STATE)
   ↓
opts['style']  ←── 面板属性面板（12–15 个旋钮，改完即时重绘）
   ↓
figstyle（薄壳，~120 行）
   ├─ 主题映射：screen/origin/journal → uplt.rc + meta 设置
   ├─ spec 解析：把 style dict 变成 format() 的参数
   └─ 导出：fig.save(w_mm=85, pdf/svg/png)
   ↓
UltraPlot（成熟库，负责排版/刻度/图例/面板标签/物理尺寸）
```

为什么是 UltraPlot 而不是继续自己写：

1. **`format()` 就是你要的"编辑面"**。一个方法 30+ 参数：`tickdir='in'`、`abc='a.'`（面板标签）、`xspineloc`/`yspineloc`、`grid`、`ticklabelsize`、`edgecolor`、`xreverse`……面板上每加一个旋钮 = spec 加一个键 = `format()` 加一个参数，**不用改绘图代码**。
2. **rc + meta 设置**：`uplt.rc['meta.edgecolor']` 这类元设置能一次改一批相关项，正好对应"主题"这个层级；`rc.context()` 做临时覆盖，跟现在的 `apply_theme` 同构。
3. **白送的东西**：a-b-c 面板标签、跨子图共享轴、Figure 级图例/colorbar 对齐、按物理尺寸（cm/mm）存 PDF。
4. **成熟度**：MIT、47 个 release、2026-11 仍在提交、支持 mpl ≥3.9。

---

## 4. PoC 结果（已跑通，`tools/ultraplot_poc.py`，72 行）

用你自己的 state.json 数据，72 行出双栏 PDF：`figures/_ultraplot_poc.pdf` / `.png`。

```python
fig, axs = uplt.subplots(ncols=2, width='17cm', height='7cm')   # 物理尺寸
ax.plot(z.real, -z.imag, 'o', mfc='none', label='measured')
ax.format(xlabel="Z′ (Ω)", ylabel="−Z″ (Ω)", title='Nyquist',
          tickdir='in', grid=False, xreverse=False)             # 一行定全部装饰
fig.save('x.pdf')                                               # 矢量，不用自己拼
```

对照：现在完成同样的事要 `_fig()` + `_finish()` + `figstyle.decorate()` + 手写 `savefig` 四处。

### 4.1 已验证可用
- 四边框 + 刻度朝内（像素级验证过：刻度落在边框内侧）
- `(a)(b)` 面板标签、物理尺寸、PDF 导出
- 中文：`uplt.rc['font.family'] = ['Arial', 'Microsoft YaHei']` 正常回落

### 4.2 已踩到的坑（写进方案，避免二次踩）

| # | 现象 | 原因 | 解法 |
|---|---|---|---|
| 1 | Nyquist 画成镜像 | x 单调递减时 UltraPlot 自动 `invert_xaxis()`；拟合曲线的 Z′ 随频率递减，必触发 | 显式 `xreverse=False`。**最阴的坑：图看着正常，其实反了** |
| 2 | 左/右数据点贴边、被坐标框切 | UltraPlot 默认数据边距为 0 | 显式 `xlim/ylim` 加 6–8% 留白 |
| 3 | `format(xmargin=0.06)` 不生效 | 在 `xreverse=False` 之后 xmargin 被忽略（2.7.6 实测），ymargin 却生效 | 别依赖 xmargin，直接算 xlim |
| 4 | 左面板的轴标签"消失" | 多个面板里**完全相同**的轴标签会被提成一个 figure 级居中标签，并清空各 ax 的标签 | `uplt.subplots(..., share=0)` 关掉合并 |
| 5 | 标题像被黑框框住 | 不是标题，是 `loc='ur'` 的图例框紧贴标题下方 | 图例改 `loc='lr'`；另 `rc['title.border']=False` 去掉标题描边 |
| 6 | `abc='b.'` 报错 | 参数必须含 `a`/`A` | 用 `abc='a.'`，自动递增 b、c |
| 7 | `rc['axes.xreverse']` 不存在 | 只能在 `format()` 里传 | — |
| 8 | 项目环境装不了包 | `D:\dmdrt\env` 没有 pip | 先 `python -m ensurepip`；PoC 在独立环境跑的，没动 `requirements.txt` |

### 4.3 格式怎么自己改

`tools/ultraplot_poc.py` 顶部有三个字典，改完重跑即可，**不用碰绘图逻辑**：

```python
PAD = 0.08                       # 数据四周留白
FORMAT = dict(tickdir='in',      # 'in' / 'out' / 'inout'
              grid=False,
              ticklabelsize=7, labelsize=8,
              titleloc='left')   # 'left' / 'center' / 'right'
LEGEND = dict(loc='lr', ncols=1, frameon=True, framealpha=1.0, fontsize=6.5)
```

这三个字典就是 S3 面板属性面板要暴露的控件清单——先在脚本里改，后面搬到面板上，同一批键。

---

## 5. 迁移四步

| 步 | 内容 | 验收门禁 | 估算 |
|---|---|---|---|
| **S1** | 项目环境装 `ultraplot`（先 `ensurepip`），锁版本进 requirements | `import ultraplot` 通过；mpl 仍为 3.10.9 | 0.5 天 |
| **S2** | 换 `figstyle` 实现：主题表映射到 `uplt.rc`，`decorate()` 内部改成 `ax.format(...)`；**接口不变** | 11 种图 × 3 主题全部出图；与现状逐像素比，差异只出现在预期的几处 | 1 天 |
| **S3** | style spec 固化 + 面板属性面板（字体/字号/刻度方向/四边框/次刻度/网格/线宽/点大小/图例底色·字号/配色/画幅 mm） | 改任一旋钮即时重绘；spec 能存盘、能复用到别的图 | 1 天 |
| **S4** | 导出 PDF/SVG 按钮 + 出图模板（每张图一套 spec） | 导出的 PDF 字体嵌入、尺寸符合投稿要求 | 0.5 天 |
| （可选 S5） | 若要浏览器内拖拽/缩放，再叠 Vega-Lite 交互层 | — | 1–2 周 |

> **S3 / S4 已在现有 matplotlib 后端上完成**（见 §8）。所以 S2 换后端时可以
> 直接拿面板当验收工具：同一个 style spec 在旧后端和新后端上各出一张图对拍。

**回滚**：S2 期间保留 `figstyle.py` 旧实现为 `figstyle_mpl.py`，`EIS_PLOT_BACKEND=mpl` 环境变量切换，出问题一条命令退回。

---

## 6. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| UltraPlot 的默认 rc 与现观感差异大 | S2 出图"全变了" | 主题表里显式写死每个值，不依赖库默认；用 `legacy` 主题做像素回归 |
| 自动反向等隐性行为 | 图画反了但看着正常 | 每种图做一张"数据方向断言"快照（x 递增、y 递增） |
| 依赖增加、与钉死版本冲突 | 环境不可复现 | 锁 `ultraplot==2.7.6`，requirements 里注明需要 mpl≥3.9 |
| 面板多线程共享 rc | 并发出图串样式 | 保留现在的 `PLOT_LOCK`（UltraPlot 的 rc 同样是全局的） |

---

## 7. 明确不做

- **不换掉 matplotlib 生态**。UltraPlot 是 matplotlib 的封装，`ax.plot` 那套 API 不变，现有 11 个分支的数据逻辑零改动。
- **不为了"能编辑"上 Vega-Lite**。除非确认目标就是网页版 Origin。
- **不引桌面软件**（LabPlot/Veusz）。它们是"人工一条条画"的工具，跟批量出图冲突。

---

## 8. 已落地（本轮，未换后端）

S3/S4 先在现有 matplotlib 后端上做完，理由是：**面板缺的是"可编辑"，不是"渲染引擎"**。
换 UltraPlot 解决的是排版细节，而"改一项样式没反应"是接线问题，先接线才能验收换后端。

### 8.1 三个真 bug（用户报的三个现象，根因都不是"主题没用"）

| 现象 | 根因 | 修法 |
|---|---|---|
| 换配色没反应 | 单谱图里点和线都取 `palette[0]`；多谱才是按序取色 | `_dual` 模式：单谱改按「实测 / 拟合」分色（`c_data` / `c_fit`），多谱仍按谱分色 |
| 图例变白底 | 上一轮把 `framealpha=0` 写死进 `_legend` | 底色改由 `legend.frameon` 决定，`legbg` 可配（none/white/solid/clear），默认无框 |
| 三个主题"没用" | **前端从来没发 `style`，服务端从来没读 `style`** —— `parse_style` 永远收到 `{}` | 请求加 `style` JSON；`_default_opts` 补 `style={}`；`/api/plot` 解析后进 `opts['style']` |

外加两个只有接上线才会炸的错：

- `_LEGEND_BG` 里写的是 `frameon`/`edgecolor` 短名，`rcParams.update()` 直接
  `KeyError: frameon is not a valid rc parameter` → 改成 `legend.frameon` 等全名。
- `override()` 缺 `c_data`/`c_fit`/`leghalo` 形参，`parse_style` 的输出一进来就
  `TypeError` → 补形参 + `**kw` 兜底，以后新增 `STYLE_KEYS` 不会再炸。

### 8.2 图例可拖

- 服务端 `_axes_rect()` 回 `X-Axes-Rect`（坐标框在最终 PNG 里的像素位置，
  已复现 `bbox_inches='tight'` 的裁剪），`_legend_rect()` 回 `X-Legend-Rect`
  （图例在**轴内归一坐标**里的矩形）。
- 锚点语义：`legendx/legendy < 0` = 自动（`loc='best'`）；`≥ 0` = 图例**左上角**
  钉在该点，且 `borderaxespad=0`，保证「设 0.30 就是 0.30」，拖起来不跟手慢。
- 前端只在 `X-Legend-Rect` 范围内按下才起拖（`overLegend`，带 2% 宽容度），
  抓取偏移按当前锚点算，自动档用图例矩形左上角，所以第一次拖不会跳。
- 坐标换算单测：`node tools/legend_math_test.js`（28 条，含 `object-fit:contain`
  的左右/上下留白、四角往返、半像素边界）。

### 8.3 无框图例的文字描边

默认 `legend.frameon=False` + `leghalo=2.0`：文字加白色 `withStroke`，压在曲线
或网格上仍然清楚，比整块白底干净。`leghalo=0` 可关，`legbg=white/solid` 可换回框。

### 8.4 面板「出图样式」

`<details id="stylepanel">`，14 个旋钮，全部对应 `figstyle.STYLE_KEYS`：
字号 / 线宽 / 点大小 / 刻度方向 / 四边框 / 次刻度 / 网格 / 图例底 / 图例字号 /
描边 / 数据色 / 拟合色。留空 = 跟随主题；改过的存 `localStorage['eis.gstyle.v1']`。

### 8.5 存图 PNG / PDF / SVG

`/api/plot` 加 `fmt=png|pdf|svg|eps`、`dpi=`、`dl=1`、`name=`：
预览走主题 dpi（150），`存图` 走 `dpi=300` 或矢量。前端三个小按钮和预览共用
`plotQuery()`，**存下来的图和屏幕上是同一套设置**，不会两边漂移。

### 8.6 验证

- `tools/plot_golden.py` 加第 4 个参数（style JSON）；11 图种 × 3 主题 = 33 张全过。
- 4 组样式覆盖 × 11 图种全过；全字段 style（14 键）逐图种 200。
- HTTP 层 11 图种 × 3 主题 = 33 次请求全 200。
- 配色对拍：`okabe_ito/npg/tab10/mono` 四种在单谱图与多谱图上 md5 全不同
  （修前单谱图四种完全一样，这就是"换配色没反应"）。

### 8.7 第二轮：按钮去重 + 图例透明 + 画幅毫米

用户截图指出「现在有两幅调节按钮」，并要「图例背景设置成透明」。

**去重**：工具条按**作用范围**分成三段（整张图 / 逐条 / 标题图例），每段带小标题和竖线；
面板里删掉 `线宽`/`点大小`——它们只该在「逐条」里出现一次，要一次改全部就用
「应用到全部」。两个同名旋钮会让人不知道该改哪个。

**图例透明**：`origin` 主题原来是白底黑框（`frameon=True, framealpha=1.0`），
和用户要的相反。现在三个主题统一走 `_TRANSPARENT_LEGEND`
（`frameon=True` 保留内边距 + `framealpha=0` + `edgecolor=none`），
即"背景透明、文字直接压在图上"。要框就 `legbg=white/solid` 显式打开。
配套修了描边判定：以前只看 `frame.get_visible()`，透明底是 visible 但 alpha=0，
会被漏掉 → 改成同时看 alpha，否则图例压在曲线上就是一团糊。

**画幅毫米**：`wmm` / `hmm` 两个 style 键 + 面板「画幅」组（含 单栏89 / 双栏183 快捷）。
两个坑：

1. 只给宽时按原比例缩放高度，不变形。
2. 指定毫米后**不能再用 `bbox_inches='tight'`**——它会把画幅改掉（设 89mm 实际
   输出 91.8mm）。`crop = _FIGSIZE_OVERRIDE[0] is None`，不裁时 `_axes_rect`
   也按整张画幅算坐标框。

**顺手挖出的三个真缺陷**：

| 缺陷 | 症状 | 修法 |
|---|---|---|
| 单谱 Nyquist **没有轴标签** | `kind='fit'` 分支只设标题、不设 xlabel/ylabel，出图没法用 | 补 `Z' (Ω)` / `-Z'' (Ω)` |
| 图例把 `tight_layout` 带偏 | 89mm + 6 条带模型名的图例宽 3.93in（比画幅宽）→ 坐标框被整个推右，左半边全空、刻度被切 | `leg.set_in_layout(False)` |
| 标题/图例超宽被切 | 89mm 单栏放 12pt 长标题 | `_shrink_title` 按画幅缩字号；`_shrink_legend` 按**坐标框宽度**缩字号（Legend 没有 `set_fontsize`，只能按新字号重建） |

约束是**坐标框宽度**而不是画幅宽度——图例画在坐标框里，坐标框左边还有刻度/轴标签
占位，按画幅宽度算出来的图例照样顶出右边界。

**单谱 Bode 也用短标签**：`_dual` 扩到 `bode` 且只有一条谱的情形。否则
「谱名 数据 / 谱名 拟合(模型)」两列图例在 89mm 里根本放不下。

### 8.8 画幅实测

11 图种在 `wmm=89` 下实际输出全部 88.9mm（300dpi，1051px）；`wmm=183` 为 183.0mm。

### 8.9 第三轮：控件收进抽屉 + 颜色合并为一套

用户反馈「样式组件又多又不好用、占了大部分页面、点线颜色还有两套」。

**布局**：常驻工具条只留 4 类高频控件（主题 / 配色 / 画幅快捷 / 标题）+「样式设置」按钮；
其余收进下方的样式面板。三个页签互斥：`逐条样式` / `整张图` / `颜色`，一次只显示一页。

> 用户随后要求"只退最近两轮布局改造"：**已回退页签/抽屉**，恢复上一版的两排
> 工具条（整张图 / 逐条 / 标题图例 / 批量动作）+ 展开的全局样式面板，位置仍在
> 图片上方。只退布局——合并后的一套颜色（`color_scope` 作用对象切换）保留。
> 教训压成一句：压缩篇幅 ≠ 移动控件位置；用户要"别占地方"时先用折叠/分段，
> 别上页签和浮层。

**颜色合并**：删掉逐条工具条里的 `style_color`，全页只剩 `g_c_data`/`g_c_fit` 两个取色器。
新增 `color_scope`（作用对象）：

- `整张图` → 写全局 `c_data`/`c_fit`，色板显示「数据 / 拟合」两个 + 各自的「自动」。
- `当前谱` → 只覆盖选中谱的 `styleMap[id].color`，色板只剩一个「该谱」+「自动」（勾上=撤销覆盖）。
- 当前谱模式下 `saveGlobalStyle()` 会把已存的全局颜色合并回去，不会冲掉。

「应用到全部」不再带颜色，只统一点形/大小/线宽/线型。

**回归**：`tools/ui_style_test.js`（jsdom，48 条）覆盖面板已删除、工具条控件齐全、
只有一个取色器、逐条颜色写入、服务端默认值与截图一致；页面无 JS 报错。
首次需 `npm i --no-save jsdom`，测试完不保留 node_modules。

### 8.10 最终态：删除样式面板，参数固化为默认

用户要求删掉「出图样式」面板，并把当时设好的那套参数变成默认值：

```
字号 12 / 刻度朝外 / 边框四边 / 次刻度开 / 网格关
图例背景透明 / 图例字号 9.5 / 描边自动(2.0)
```

落在 `figstyle._SCREEN`（面板默认主题）和 `STYLE_KEYS` 默认值里；
前端删掉 `stylepanel`、全部 `g_*` 控件、`globalStyle()` 与 `style` JSON 请求参数。
颜色收敛为工具条上一个取色器（`style_color`，作用于当前谱；整图走「配色」下拉）。

工具条压缩时踩了一次坑：第一版把字号压到 11px、padding 压到 1px，用户反馈
「有些字体被挡了，不用这么挤」。已恢复 12px + 2px padding + 正常 gap，
标签写全（数据 / 点大小 / Nyq/Bode 线型 / 图例 X / 应用到全部），放不下就换行。
**结论：用户说的"紧凑"是减少控件数量，不是压缩字号。**

验证：3 主题 × 11 图种全过；HTTP 11 次全 200；`ui_style_test.js` 48 条全过。

### 8.11 对比图同色：前端「应用到全部」把颜色钉死了

用户反馈对比图三条谱全蓝，换 `npg` 配色板也没用。服务端无问题——不传 `styles`
时三条谱分别是红/青/绿；强制三条同色时输出 md5 明显不同。

根因：`style_apply_all` 把 `style_color` 的同一个值写进每条谱的 `styleMap`，
`_series_style` 见到 `st.color` 就走 explicit 分支，配色板被盖掉。

修法：
1. `style_apply_all` 只统一点形/点大小/线宽/线型，**不再写颜色**。
2. 新增「清色」按钮：只删每条谱的 `color`/`pcolor`，保留其它逐条设置。
3. 取色器 tooltip 区分「配色板自动色」与「已手动指定颜色」。

已存在本机 `localStorage` 里的同色覆盖不会自动消失，需点一次「清色」。
`ui_style_test.js` 增至 52 条（含 apply_all 不写色、清色只删色）全过。

**更深一层的根因**（用户接着要求"默认每条谱不同颜色"时挖出）：`writeStyleEditor()`
在编辑**任何**逐条项（点大小/线宽/标记/模型/隐藏）时都无条件写回取色器当前值，
而那个值只是 `loadStyleEditor` 显示的"自动色"。于是随便改一次线宽就把自动色
钉成显式覆盖，配色板被悄悄盖掉——这才是同色问题的主因，apply_all 只是帮凶。

修法：`loadStyleEditor` 记 `dataset.baseline`（统一小写，`input[type=color]` 会规范化）；
`writeStyleEditor` 只在取色器值**真的不同于 baseline** 时才写 `st.color`，否则删掉。
同时前端 `AUTO_COLORS`（钉死 tab10）换成与 `figstyle.PALETTES` 完全一致的 `PALETTES`，
取色器显示的自动色与图上实际颜色一致；换配色板时刷新取色器。

`ui_style_test.js` 增至 56 条，含"只改线宽不写 color""自动色跟随配色板"全过。

### 8.12 固定主题/配色、点线同色、修「数据」下拉的联动 bug

用户要求：主题只留 `screen`；配色只留一套（`okabe_ito`，色盲安全）；
默认点线同色；去掉上方和右侧刻度。同时反馈「调对比图直接变成单条谱」。

**联动 bug**（截图里的现象）：`styleid`（「数据」下拉）的 `onchange` 里做了
`checkedIds.clear(); checkedIds.add(id)` —— 这个下拉本来只是"选哪条谱改样式"，
却顺手把出图勾选缩到一条。已删掉这段，改样式目标不再影响参与出图的谱。

其余改动：

- 前端删除 `plot_theme` / `plot_palette` 两个下拉及请求参数；`autoStyle()` 固定 okabe_ito。
- `_SCREEN`：`xtick.top=False`、`ytick.right=False`（四边框仍在，只去上/右刻度）。
- `_draw` 不再置 `_dual=True` → 实测点与拟合线同色；图例标签恢复完整谱名。

验证：3 主题 × 11 图种全过；HTTP 11 次全 200；PNG/PDF/SVG 导出正常；
`ui_style_test.js` 57 条全过（含"改『数据』不缩小出图勾选"）。

### 8.13 Nyquist 与对比图合并；单/多谱的「数据」下拉语义拆分

用户提出更一致的设计：**一条谱时「数据」下拉控制显示哪条谱；多条谱时它只改样式**，
并据此合并 Nyquist 与对比图。已实现：

- 服务端 `compare` / `fit` 走同一分支、`use=recs`（不再 `recs[:1]`），
  按 `len(use)==1` 决定单谱标题还是多谱对比标题。`fit` 留作别名，
  与 `compare` 单谱输出 md5 完全一致。
- 前端删掉 Nyquist 按钮，`对比图` 改名 `Nyquist`；拟合完成后直接 `show('compare')`；
  导出文案统一为 `Nyquist`。
- `styleid.onchange`：仅当当前只勾选了一条谱时，把勾选切到下拉选中的谱；
  多条谱时只 `loadStyleEditor()`，不动勾选集合。

`ui_style_test.js` 增至 61 条，含"多条不改勾选""单条可切换显示"全过。

### 8.14 零勾选时的兜底：切到谁就勾谁

用户反馈全不勾选时切「数据」下拉没反应，并提议要么初始默认勾一条、
要么"切换到谁就勾谁"。选后者——不破坏用户主动「清空」的意图，也不需要
每次刷新重新自动勾一条。

`styleid.onchange` 的介入条件从 `selectedIds().length===1` 放宽为 `<=1`：
零勾选或只勾一条时，切到谁就把勾选集合设为那一条；已勾多条时仍只改样式目标、
不动勾选。`ui_style_test.js` 增至 62 条全过。

### 8.15 KK 坏点：另存新谱并拟合（非破坏性）

用户反馈「应用建议为坏点对拟合和 KK 重建都没用」。诊断后确认这是设计使然：

- `/api/mask` 只把下标写进 `rec['mask']`，必须再点「重拟合这条」才影响拟合；
- `_kk_analyze` 和 KK 两张图**故意用全量数据**（模型无关检验，
  迭代流程就是「建议 → 屏蔽 → 再跑 KK」），所以应用 mask 后 KK 图不变。

用户提出「运用后把数据改名新增拟合」。已实现：

- 服务端 `POST /api/derive`：按坏点下标从 `f/zre/zim` 中**真正剔除**，
  生成 `原名_cleanN` / `原名_去N点.csv`，`data_hash` 重算，`mask=[]`；
  原谱和原结果完全不动。
- 前端 KK 工作台新增「另存新谱并拟合」按钮：优先用 `kkSug`，否则用手填的
  `ckmask`；derive 成功后刷新谱表并 `submitFit([newId])`，用当前电路设置拟合。
- 旧「应用建议为坏点」保留原语义（只写 mask）。

验证：derive 实测剔除 index 54/55 后新谱 n=54、原谱 n=56 不变；测试谱已清除，
状态恢复 9 条谱；`ui_style_test.js` 65 条全过。

### 8.16 坏点标记与取消的完整修复

用户反馈「手动坏点也要能生成新谱拟合、重拟合并没剔除坏点也没标空心、
运用坏点后不能取消」。逐条查实并修：

1. **空心坏点画不出来**：`_plot_data` 从 result 读 `mask`，但 mask 实际存在
   spectrum 上，result 只有 `nmask` 计数 → 永远为空。改为按 `rec['id']`
   回 `STATE['spectra']` 取下标，空心灰圈现在能画出来。
2. **手动坏点被忽略**：`ckderive` 优先用 `kkSug`，手填值被盖。改为优先解析
   `ckmask` 输入框，为空才回退 `kkSug`。
3. **KK 重建图没有坏点标记**：补灰圈（已屏蔽）+ 红圈（建议）并加入图例。
   顺带发现轴外图例（`bbox_to_anchor` y<0）被统一 `set_in_layout(False)` 后
   遭 `bbox_inches='tight'` 裁掉 → 加 `_eis_outside` 标记，轴外图例参与 tight bbox；
   `_shrink_legend` 重建时保留该标记。
4. **应用坏点后不能取消**：服务端 `/api/mask` 写入/清除都正确（实测能清到 `[]`），
   问题是前端 `setMask()` 成功后只 refresh、没重画 KK 图，灰叉还是旧的。
   加 `ckLastKind` 记住当前 KK 图，成功后 `ckPlot(ckLastKind)` 重画。

验证：手动 5 坏点 derive 实测 n=51（原谱 56 不变），测试谱已清；KK 重建图图例
完整；mask 写入/清除闭环正确；`ui_style_test.js` 69 条全过；3 主题×11 图种全过。

### 8.17 建议坏点明细表：由用户判断屏蔽哪个

用户发现屏蔽最差的那个点就能让整条谱恢复可识别，要求**不要一键屏蔽所有**，
而是写出每个坏点的残差让用户自己判断。

- KK 工作台新增「KK 建议坏点明细」表：勾选 / 下标 / 频率 / Re 残差 / Im 残差 /
  `|r|` / 是否已屏蔽，按 `|r|` 降序（最差排最前），默认**全不选**。
- 「应用建议为坏点」改名「应用所选坏点」，只写勾选的点；没勾选直接提示。
  勾选会同步写进「坏点」输入框，所以「写入」「另存新谱并拟合」用同一份值；
  「清除」同时清空勾选。
- `ckrun` 成功后 `renderSugTable(d)`，不再自动把全部建议塞进输入框。
- 服务端 `/api/kk` 本来就返回 `f/res_re/res_im/combo/suggested/mask`，无需改动。

实测这条谱：阈值 7.27%；55 号点 `|r|=18.17%`（Re −16.97 / Im 6.49）最差，
54 号 11.62%、7 号 11.55%、53 号 8.82%、8 号 8.61%。`ui_style_test.js`
增至 80 条（含排序、数值、默认全不选、勾选写回）全过。

### 8.18 拟合进度条（真进度 + 半伪装）

原有进度条只有 6px、每 450ms 轮询一次 job；单条谱扫多模型期间 `done` 不变，
进度条就卡死不动。用户要求"半伪装的都行"：

- 加粗到 10px，新增状态文字 `#progtxt` 与百分比 `#progpct`；
- `startFitFake()` 提交后立刻到 6%，每 250ms 缓慢爬升（上限 90%），
  进度条加流动条纹 CSS 动画（`fitstripe`）表示仍在工作；
- `poll()` 里真进度 `100*done/total` 只在大于假进度时覆盖（不倒退），
  完成/失败时停掉假进度并置 100% / 失败文字；清空谱时复位。

`ui_style_test.js` 增至 87 条全过。

### 8.19 候选页排序选择：采纳优先 · BIC 递进

用户反馈候选表按残差排、和出图工具栏「模型」下拉的顺序对不上，要求两种
排序可选。服务端 `_cand_rows` 给每行加 `sel_order`——`ranking`（采纳优先）
∪ `fits` 按 BIC 排的位次，与前端 `candModels()` 下拉同源。

前端候选页加 `#candsort` 六种排序：加权残差（默认）/ **采纳优先 · BIC 递进** /
BIC / AICc / 参数个数 k / 模型名。`#` 列显示当前序号，title 保留原残差排名
和下拉位次。用户追问"拟合页顺序没一个专业名称吗"，故不用"拟合页顺序"
这种口语叫法，正式命名为**采纳优先 · BIC 递进**（采纳模型排最前，其余按
BIC 从小到大补齐）。

实测 16 个候选：残差序第一 V-K3-ZARC-L，下拉序第一 V-K2-ZARC-L，
与截图下拉第一项一致。`ui_style_test.js` 增至 93 条全过。

**口径修正**：用户指出 bmdrt 有自己的排序，不该一律按 BIC。查实三种引擎口径：
最小二乘 `ranking.metric='BIC'`、bmdrt 全自动 `'ELPD'`（配对 LOO）、
贝叶斯混池 `'RMSE'`。`_cand_rows` 的 `sel_order` 改为 ranking 原样保留，
其余按 `ranking[0].metric` 的**同口径**补齐（ELPD 取 `params.elpd` 降序、
RMSE 取 `rmse` 升序、BIC 取 `bic` 升序），每行带 `sel_metric`。
前端按 `sel_metric` 动态显示「采纳优先 · BIC/ELPD/RMSE 递进」，保留专业叫法。
构造 ranking 只留 1 项验证：RMSE 口径第 4 名与 BIC 口径不同，三分支各自生效。
`ui_style_test.js` 增至 94 条全过。

**进度条微调**：用户嫌流动条纹晃眼、且 bmdrt 太慢时假进度涨得太快。已删掉
条纹动画；`startFitFake(engine)` 分档——bmdrt 起点 2%、每 900ms 涨 0.18%、
上限 70%，最小二乘 5% / 400ms / 0.5% / 90%。真进度只在大于假进度时覆盖。
`ui_style_test.js` 增至 95 条全过。

### 8.20 V 族候选不再只剩一条

用户："判到 V 族可以多来几个，不能拦得只剩一个" + 三张截图问"同一个电路曲线不一样"。

**曲线不一样是误会**：三张图是同一条 `T16_bmdrt_nested2` 在不同视图——
候选叠图放大后的低频局部、候选预览、结果页。数值核对 `rwp_w=8.42%`、
x∈[0.02,0.1097]、y∈[-0.1125,0.0389]，两页都读同一个 `zfits_plot`。
bmdrt/NUTS 自带曲线是 433 点，不是最小二乘的 1200 点统一网格。

**只剩一条的原因**：`fit_engine.py` bmdrt 多输出把 `grade=0`（R̂/ESS 未过）
的 K 候选直接丢弃不给曲线，加上 Rwp_w 1.5 倍门槛 + 最多 3 条；混池又按
RMSE 取前 4，n/a 支把名额占满。

修法：`grade=0` 的 K 也生成曲线，标 `unconverged=True` / verdict='未收敛对照
（不引用）'，排序上排到收敛候选之后、不参与胜出；Rwp_w 门槛放宽到 3 倍、
上限提到 5 条（总 6）；混池取前 5 并保证至少 2 条 V 族候选。已有结果需
重拟合才能看到新候选。

验证：构造 4 个 K 场景，V 族从 1 条变 2–4 条；`ui_style_test.js` 95 条
全过；3 主题 × 11 图种全过。

**判据保护**（用户明确要求："判据本身不能变，只是放宽候选的显示"）。审查发现
放宽显示引入两处会改判据的风险，已堵：

1. 混池 `chosen=order[0]` 会把 RMSE 假性最小的未收敛候选选成采纳 → 改为只在
   `eligible`（非 `unconverged`、非 `selection_status='rejected'`）里选；
2. `adopt_gate` 的“全池最优”基准若含未收敛候选的假性小 Rwp，会把原本可采纳的
   chosen 误判成不可采纳 → 改为只用收敛候选算基准。

构造未收敛候选 Rwp=原值 0.1 倍验证：进基准时 `adopt={'ok':False, ratio=10.0}`
（误判），排除后 `None`（正确，与原结果一致）。verdict 也保证未收敛候选
永远标“未收敛对照（不引用）”。教训：放宽显示时，喂给“胜出/门槛”函数的
候选集合必须单独过滤，不能和显示集合共用。

### 8.21 结果页与候选页曲线不一致：重算丢 L

用户："这整个区域都没拟合，候选模型里却拟合了" + 两页截图对比。

根因：结果页 `_plot_data` 有段优化——旧结果只存 400/441 点密网格时，
按已拟合参数重算 1200 点让线更顺（`server.py:1449`）。它按
`MODELS[m]['param_names']` 取参数，但 **T15–T17 的 param_names 不含
L/include_L**，而实际 NUTS 拟合带了 L（detect_L）。于是重算画出的是丢掉 L
的**另一条曲线**，和候选页直接读 `zfits_plot` 的结果对不上，左侧低频段
看起来像"没拟合"。

修法：n/a 族模型一律不重算，直接用已存 `zfits_plot`。验证两页曲线形状
一致；`ui_style_test.js` 95 条、3 主题×11 图种全过。

**澄清"没拟合到残差怎么小"**：Rwp 用复数模长归一化
`|Z_data−Z_fit|/|Z_data|`。0005mA 深谷点 Zim=−0.1135 但 |Z|=0.1582，
相对误差仅 0.7%（T17），残差小是对的；"没拟合"的观感来自上述重算 bug。
