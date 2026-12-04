# BM-DRT · EIS 拟合内核 + 批量面板

从 `D:\bmdrt` 抽出的**拟合专用子集**：只保留「导入谱 → 选电路 → 拟合 → 判据 → 出图导出」这条链路真正被 import 的代码。
依赖闭包是算出来的（AST 静态闭包 ∪ 运行时 `sys.modules` 追踪，LS 与 bmdrt 贝叶斯全自动两条路径都跑过），不是凭印象挑的。

公开仓库只含源码与脚本，**不含原始 xlsx 测量数据、运行快照和面板截图**：这几类文件按 `.gitignore` 排除，本地仍能正常使用。

## 项目结构

```
bmdrt_fit/
├── 拟合内核（根目录）
│   ├── bm_real.py          主流程：K 扫描 + NUTS 采样 + 机制判别 + 门禁
│   ├── bm_core.py          参数化与正演：model_z / sample_params / HN-ZARC
│   ├── bm_diff.py          扩散阻抗 W / Ws / Wo 与退化诊断
│   ├── bm_circuit.py       电路元件与电路图基元
│   ├── bm_top.py           嵌套并联拓扑（M1 正演 + fit_top）
│   ├── bm_ad.py            低频吸附电感 Z_ad
│   ├── bm_kk.py            拟合前 Lin-KK 门禁
│   ├── bm_ws.py            Ws 判据候选诊断量
│   ├── bm_grade.py         证据资格分档 A/B/C（只贴标签，不参与决策）
│   ├── bm_corr.py          全参数后验相关矩阵 + 置信区间
│   ├── bm_experiments.py   实验诊断脚本
│   ├── bm_ref_rwp.py       参考性 Rwp（独立 LS，跨工具对照）
│   ├── drt.py              三角帽基 DRT 粗解
│   ├── fit_store.py        谱文件读取器（drt.py 命令行兼容层）
│   ├── sampling_hook.py    采样构造点中立钩子
│   ├── spectrum_io.py      谱文件解析（表头 / |Z|-phase / xlsx 多 sheet / 符号判定）
│   └── spectrum_metrics.py 残差指标、逐点噪声与 ELPD 可比性
├── 数据准备
│   ├── convert_2e.py       Gamry 2E xlsx（97 行元数据 + ZCURVE）→ 三列 CSV，需 openpyxl
│   └── convert_3e.py       3E xlsx（zip+xml 直读，零依赖）→ 三列 CSV
├── panel/                  浏览器批量拟合面板
│   ├── server.py           本地 HTTP 服务（8766）：导入 / 拟合 / 出图 / 导出 / 快照
│   ├── fit_engine.py       加权复数最小二乘、模型库、判据剪枝、贝叶斯封装
│   ├── export_data.py      按图拆表的 xlsx / zip-csv 导出
│   ├── figstyle.py         出图主题、字号、边框、图例等样式表
│   ├── circuit_builder.py  电路串 → 阻抗函数
│   ├── circuit_draw.py     ZView 风格电路图
│   ├── drt_gaussian.py     DRTtools-Lite / pyDRTtools 同款 Gaussian-RBF DRT
│   ├── na_family.py        n/a 族（nested / adr）模型注册
│   ├── panel.html          单页前端
│   └── README.md           面板用法（模型族、门判据、DRT、导出等细节）
├── config.json / requirements.txt / LICENSE
├── docs/  代码审查计划
├── reports/  进程方案与基线核对记录
└── tools/   import 闭包、并跑、样式核对等开发脚本
```

运行态产物（不入库）：`panel/workspace/state.json` 自动保存谱与结果；`results/session_*.json` 是用户手动保存的会话快照；`figures/` 放面板出图。

## 面板能做什么

- **批量导入**：csv/tsv/txt/dat/log/exp/z/xlsx；自动判虚部符号、按文件名识别电位/电流、按内容哈希去重。
- **拟合引擎**：最小二乘（多起点 + BIC + 门判据 + C4 剪枝）、bmdrt 全自动、贝叶斯 NUTS；V 族与 n/a 族可跨族同池比较。
- **诊断与出图**：Nyquist / 对比 / Bode / 残差 / DRT 曲线与逐峰表 / KK 残差与重建 / 伪 Tafel / Rpol / 电路图；逐条样式、图标题与图例可编辑。
- **导出**：按图拆成干净表，xlsx（一表一 sheet）或 zip-csv（按图分文件夹，UTF-8 BOM），可直接拖进 Origin；DRT/KK 按当前页面参数现算。
- **会话快照**：一键把谱 + 拟合结果存成 JSON 到 `results/`；删除谱后载入即可继续，不必重导仪器文件或重跑拟合。删除会先进回收站，可撤销。

详见 `panel/README.md`。

## 模型命名

`V-K<K>-<弧类型>[-<扩散>][-L]`，例：`V-K2-ZARC-W` = Rs + (R‖Q) + (R‖Q) + Warburg。

- 弧类型：`ZARC`（R‖CPE，bmdrt `zeta=1` 基底）、`RC`（理想电容）
- 扩散：`W` 半无限 · `Ws` 有限长透射（tanh）· `Wo` 有限长阻挡（coth）
- `L` 串联感抗（默认池按 `detect_L` 自动补 `-L`）
- 旧名对照：`M1/T03 → V-K1-ZARC`、`M3/T04 → V-K1-ZARC-W`、`T08 → V-K2-ZARC`、`T09 → V-K3-ZARC`、`T05/M4 → V-K1-ZARC-Wo`

**⚠ 扩散命名两套体系（同名不同物，代码里已显式翻译）**

| 物理 | 本仓库/面板 | bmdrt 内核（`bm_core` / `bm_top`） | 函数 |
|---|---|---|---|
| 半无限 | `W` | **`"Ws"`** | `bm_diff.j_z_winf` |
| 有限长透射 | `Ws` | `"Wshort"`（CLI 未暴露） | `bm_diff.j_z_wshort` |
| 有限长阻挡 | `Wo` | `"Wo"` | `bm_diff.j_z_wopen` |

跨库调用一律经 `fit_engine._to_bmd_diff` / `_from_bmd_diff` 翻译，别把字符串直接透传。

UI 下拉三个族：`V`（K=1–4 × 无/W/Ws/Wo，默认）、`NA`（adr + nested）、`MIX`（跨族同池比较）。
`V:all` / `V:legacy` / `NA:all` 保留 key 供旧结果对照与脚本显式调用。

## 快速开始

**面板**：双击 `panel/启动面板.bat` → 浏览器开 `http://127.0.0.1:8766`。用法见 `panel/README.md`。

**命令行（最小二乘）**：

```python
import sys; sys.path[:0] = ['.', 'panel']
import numpy as np, pandas as pd, fit_engine

raw = pd.read_csv('your_spectrum.csv')
f = raw.freq_Hz.values
z = raw.Zre_ohm.values + 1j * raw.Zim_ohm.values

d = fit_engine.fit_spectrum(f, z.real, z.imag, models=['V'], auto=True)
print(d['chosen'], d['dec']['reason'])
```

**bmdrt 贝叶斯全自动**：

```python
o = fit_engine.fit_spectrum(f, z.real, z.imag, models=None,
                            engine='bmdrt_auto', bayes={'fast_k': True})
print(o['dec']['chosen'])          # 例：BMDRT_AUTO_K2
```

## 运行环境

Python 3.10，需要 `numpy scipy pandas matplotlib`（LS 与出图）以及 `jax numpyro`（贝叶斯）。
本机用 `D:\dmdrt\env\Scripts\python.exe`；`启动面板.bat` 会依次尝试 `D:\dmdrt\env` → `D:\autoeis_env` → `python`。

## 原始测量数据

`EISmeasurements/` 的 36 份 Gamry xlsx 是实验记录（不随仓库发布）。如需样例数据，把 xlsx 放进该目录后用：

```
python convert_2e.py     # 需要 openpyxl
python convert_3e.py     # 纯标准库
```

生成到 `EISmeasurements/csv_2e/`、`csv_3e/`，格式说明见各自目录的 `README.md`。

## 已验证

抽库后在新目录跑过（不是原目录）：23 个模块逐个 import 0 失败；LS 1.2V OER 与原项目逐位一致；bmdrt 全自动 1.2V 选出 `BMDRT_AUTO_K2`；面板服务、DRT、电路图、导出与会话快照链路均正常。

## 与原项目的关系

`D:\bmdrt` 原样未动。本仓库是它的**子集快照**：内核模块逐字复制；后续若在两边都改，需手动同步。源码约 1.3 MB（不含原始 xlsx 与运行产物），拿来即用。
