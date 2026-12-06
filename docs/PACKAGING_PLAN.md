# bmdrt_fit 打包成软件（免安装 + 安装包）

**目标目录**：`D:\bmdrt_fit`（panel-only 子集仓库，与 `D:\bmdrt` 是"子集快照"关系）
**产出**：① 免安装 zip（解压双击即用）② Inno Setup 安装包（开始菜单 + 卸载）
**路线**：PyInstaller **onedir** + Inno Setup 6。不做 onefile，不做 Nuitka（理由见 §7）。
**关键结论**：这个项目比预想的容易——**单进程、无子进程、无 CLI 子命令、静态资源只有一个 html**。
真正要改的代码只有 **3 处路径常量（4 行）**。

---

## 1. 运行形态（本机实测）

| 项 | 实测 | 对打包的意义 |
|---|---|---|
| 入口 | `panel/server.py: main()` → `ThreadingHTTPServer` 127.0.0.1:8766 | 单入口，launcher 直接调 `server.main()` |
| 端口 | 读 `EIS_PANEL_PORT`，默认 8766 | 冲突时 launcher 改环境变量即可，源码不用动 |
| 拟合 | 在服务线程里直接 import `bm_real/bm_top/bm_core`（`fit_engine.py:1398/1527/1614`） | **全仓无 subprocess/multiprocessing**（已 grep 确认）→ 不需要 re-entry |
| 静态资源 | 只有 `panel/panel.html`（164 KB），**零外链/CDN**（已 grep `http(s)://`） | 天然离线，datas 放对目录即可 |
| 绘图 | 全部 `matplotlib.use('Agg')` | 不需要 GUI 后端，不会拉 Qt/Tk |
| 导出 | `openpyxl` 函数内 import（`export_data.py:649`） | 冻结时按字节码能分析到，仍显式列 hiddenimports |
| 依赖 | `requirements.txt` **全部 `==` 钉死** | 直接当 lock 用，产物可复现（比 `D:\bmdrt` 的 `>=` 强） |
| 体积 | 仓库 45 MB，其中源码 4.7 MB，其余是 `results/figures/EISmeasurements` | 打包只需代码 + panel.html + LICENSE |

`config.json` 在面板链路里**没有被读取**（只出现在 `bm_real` 注释里，阈值走内置默认），
所以不打进包，避免用户以为改了有用。

## 2. 必须改的代码：3 处（P0）

`__file__` 冻结后指向只读的 `_MEIPASS`，下面三处会在启动或首次拟合时炸：

| 位置 | 现状 | 冻结后后果 |
|---|---|---|
| `panel/server.py:56-59` | `PANEL=Path(__file__).parent`；`WS=PANEL/'workspace'`；`WS.mkdir()` | 往 `_MEIPASS` 建目录 → **PermissionError，启动即崩** |
| `panel/server.py:61` | `SNAP_DIR = ROOT/'results'` | 会话快照存不下来 |
| `panel/fit_engine.py:2036` | `outdir = Path(__file__).parent/'workspace'/'results'/'bmdrt_auto'` | 贝叶斯全自动写临时 csv 失败 |

**补丁（4 行，只动常量，不碰逻辑）**：

```python
# panel/server.py 顶部（WS / SNAP_DIR 之前）
HOME = Path(os.environ.get('BMDRT_FIT_HOME') or PANEL)
WS = HOME / 'workspace'
SNAP_DIR = HOME / 'results'
```

```python
# panel/fit_engine.py:2036
outdir = (Path(os.environ.get('BMDRT_FIT_HOME') or Path(__file__).resolve().parent)
          / 'workspace' / 'results' / 'bmdrt_auto')
```

**不用改的两处**：

- `server.py:2137` 读 `PANEL/'panel.html'` —— spec 已把 `panel.html` 放到
  `_MEIPASS/panel/`，结构对得上；
- `server.py:193 _code_mtime()` 扫 `PANEL/*.py` —— 冻结包里扫不到，但被 try/except 兜住，
  `_file_rev()` 退化成 `'?'`。副作用是 `_is_stale()` 恒 False，这恰好是想要的
  （打包版不存在"改了代码没重启"的问题）。

## 3. 打包工程（P1）

### 构建环境

```
py -3.10 -m venv .buildenv
.buildenv\Scripts\pip install -r requirements.txt     # 已 pin，直接复现
.buildenv\Scripts\pip install pyinstaller
```

**不要**往 `D:\dmdrt\env` 或 `D:\autoeis_env` 里装 PyInstaller：构建环境的
site-packages 会被整体分析，多一个包就多一份体积和一份误判。

### spec 要点（`packaging/bmdrt_fit.spec`）

- onedir；`console=False`（本项目无子进程，不需要控制台；日志落 `logs\panel.log`）；
- `collect_all`：`jax` `jaxlib` `numpyro` `arviz` `openpyxl`；
- `copy_metadata`：jax 用 `importlib.metadata.entry_points` 找后端插件
  （`jax/_src/xla_bridge.py:420`），缺 dist-info 会抛 `PackageNotFoundError`；
- `datas`：`panel/panel.html` → `panel/`，`LICENSE` → `.`；
- `excludes`：`tkinter`、`IPython`、`jupyter*`、`pytest`、`PyQt*`、`PySide*`、`dash`、`plotly`；
- **strip=False、upx=False**：jax 的 `.pyd/.dll` 处理后加载失败。

### 关于"函数内 import 抓不到"——更正

上一版方案（按 `D:\bmdrt` 写的）说延迟 import 会被漏掉，**这个说法不准确**：
PyInstaller 分析的是字节码里的 `import` 语句，写在函数体内照样能识别
（`fit_engine.py` 里 6 处 `import bm_real/bm_top/bm_core` 都能被收进来）。
真正漏的是 `importlib.import_module(变量)`、`__import__(字符串)`、按字符串加载的插件。
本项目没有这类用法，所以 bm_* 不需要靠手写 hiddenimports 兜底（spec 里仍显式列了一份，
图的是"少一个模块就在构建期失败"，而不是运行期才炸）。

### 体积

`jaxlib` 204 MB（`jax_common.dll` 单个 198 MB）是下限，成品预计 **350–450 MB**。
想再压只能在"跑通 NUTS"的前提下删 `jaxlib/mlir`、`jaxlib/triton`、`jaxlib/include`，
先删后验，不要反过来。

## 4. 免安装（P2）

- 产物：`dist\bmdrt_fit\` 打 zip；`portable.flag` 让数据写 exe 同级 `data\`；
- 双击 → 建 `data\{workspace,results,figures,logs}` → 起服务 → 等 `/api/health` 200 → 开浏览器；
- 已在运行时只把浏览器叫出来（`/api/health` 探测，不重复起服务）；
- 端口 8766 被占自动 +1（`EIS_PANEL_PORT`），界面上看到的地址永远是对的；
- 不写注册表、不写 Program Files，拷走即卸载。

## 5. 安装包（P3）

Inno Setup 6，脚本 `packaging/installer.iss`：

| 决策 | 取值 | 理由 |
|---|---|---|
| 安装位置 | `{localappdata}\Programs\bmdrt_fit`，`PrivilegesRequired=lowest` | 免 UAC |
| 数据位置 | `{localappdata}\bmdrt_fit` | 与安装目录分离，升级/卸载不碰结果 |
| 快捷方式 | 开始菜单 + 可选桌面 | — |
| 卸载 | 默认保留数据，弹窗询问是否删 | 结果比程序值钱 |
| 静默 | `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` | 内网批量 |
| 版本/图标 | `version_info.txt` + `.ico`（放好图标再取消 iss 里的注释） | 属性页像软件 |

## 6. 验收清单（干净机、无 Python）

1. 冷启动到页面可交互 ≤ 5 s；
2. 导入 `.xlsx`（走 openpyxl）+ `.csv`，符号自动判定正常；
3. LS 拟合出结果，`Rwp` 与源码版逐位一致；
4. **贝叶斯 NUTS 跑通**（jax 编译 + 线程内采样），这是冻结最大的不确定点；
5. DRT / 电路图 / 导出 xlsx + zip-csv / 会话快照保存+载入 / 删除撤销；
6. T04 并发互斥仍生效（同时提交两条谱不串结果）；
7. 中文用户名 + 含空格路径；非管理员账户安装/运行/卸载；
8. 断网全流程；
9. 端口被占时自动换端口；
10. Defender + 单位终端扫描不报毒。

## 7. 为什么不选另外两条路

- **onefile**：400 MB 每次自解压，冷启 10 s+，单文件是杀软误报重灾区；免安装用目录 zip 更实在。
- **Nuitka**：`jax_common.dll` 是 198 MB 的 JIT 运行时，编译链长、易失败，收益只是"看起来原生"。

## 8. 风险与退路

| 风险 | 概率 | 应对 |
|---|---|---|
| jax/jaxlib 冻结后 DLL 或 entry_points 失败 | 中 | **Plan B：sidecar 运行时**——官方 embeddable Python（自带 `python310.dll`）+ 真实 site-packages 放 `runtime\`，exe 只做启动器。**不要用 venv**（venv 的 `pyvenv.cfg` 指向本机绝对路径，拷机必挂） |
| 杀软误报 | 中 | onedir + 代码签名 + 误报申诉 |
| 用户数据迁移 | 高（必然遇到） | 源码版的 `panel/workspace/state.json`、`results/*.json` 要能一键导入 `%LOCALAPPDATA%\bmdrt_fit`；首次启动检测旧目录并提示 |
| 工作区有未提交改动 | 确定 | `panel/export_data.py`、`panel/panel.html`、`panel/server.py` 当前都是 modified；**出包前先提交**，否则产物对不上任何 commit |

## 9. 工作量

| 阶段 | 内容 | 人日 |
|---|---|---|
| P0 | 3 处路径常量 + 首启目录 | 0.5 |
| P1 | 构建 venv + spec 调通（含 jax 冻结 spike） | 2–3 |
| P2 | 便携包 + 单实例/端口/日志 | 0.5 |
| P3 | Inno 脚本 + 图标/版本 + 卸载 | 1 |
| 验收 | 干净机 10 项 + 数值一致性 | 1–1.5 |

**先做 1 天 spike**：只冻结 `launcher + server + jax + numpyro`，跑一次 NUTS。
过了就是工程量，过不了立刻转 Plan B，别等全部改完才发现打不出来。

## 10. 与上一版方案（按 `D:\bmdrt` 写的）的差异

上一版把 `D:\bmdrt`（含 `app/` 工程台、`bmdrt.py` CLI、`cmd_*.py` 动态子命令）当成了打包对象，
本项目**这三样都没有**，所以以下工作全部不需要：

- ❌ 单 exe re-entry（`[exe, "--cli", ...]`）—— 没有 `app/runner.py` 子进程；
- ❌ 静态 `CMD_MODULES` 注册表 —— 没有 `cmd_*.py` 动态发现；
- ❌ `--app` 第二种模式 —— 只有一个入口。

剩下的是真风险：路径、jax 冻结、静态资源、首启与迁移。

## 11. 2026-12-06 重启：Plan A 判死，转 Plan B

### 结论

**Plan A（PyInstaller onedir）在 jax 上不可救**：`dist/spike_jax/spike_jax.exe`
（已挂 `hook_jax_dll.py`）仍在 `import jaxlib.utils` 抛
`DLL load failed … 初始化例程失败`。exe 能起服务（`/api/health` 约 2 s），
但贝叶斯/NUTS 全部不可用。不再投入 Plan A。

**Plan B（sidecar）已跑通**：

- `packaging/runtime/`：embeddable Python 3.10.7 + 完整 site-packages，
  原生 `import jax 0.6.2 / numpyro 0.19.0` 正常；
- `packaging/build_sidecar.py`：组装 `dist/bmdrt_fit_sidecar/`（575 MB），
  `--reuse-runtime` 跳过 349 MB 运行时复制，`--zip` 产出 189 MB 便携包；
- `tools/verify_sidecar.py`：路径隔离 + 起服务 + 导入 + NUTS + 出图。

实测（2026-12-06）：

```
[0] isolation OK  server/bm_core/fit_engine 均从 dist/app 加载
[1] health OK     cold_start=3.9s
[2] import OK
[3] fit queued    K=2  500/1000x2
[4] job done      sampling=42.6s
[5] result        chosen=BAYES_V_K2  R̂=1.0023  ESS=1040  div=0
[6] plot OK       png=59 KB
PASS
```

改目录名后复测同样 PASS，说明产物可迁移、不依赖仓库绝对路径。

### 产物形态

```
bmdrt_fit_sidecar/
  bmdrt_fit.bat / bmdrt_fit_debug.bat
  portable.flag           → 数据写同级 data\
  app/                    bm_*.py + panel/ + launcher.py
  runtime/                Python 3.10.7 + site-packages
  BUILD_INFO.txt / 使用说明.txt / THIRD_PARTY_NOTICES.txt
```

`launcher.py` 新增两种识别：`app/` 与 `runtime/` 同级 → 便携；
存在 `installed.flag` → 安装模式，数据写 `%LOCALAPPDATA%\bmdrt_fit`。

### 安装包

`installer.iss` 已改为 sidecar 结构：快捷方式 = `runtime\pythonw.exe app\launcher.py`，
安装后写 `installed.flag`，卸载默认保留用户数据。

2026-12-06 已用 Inno Setup 6.7.3 编译出 `dist/bmdrt_fit_setup.exe`（112 MB），
并做静默安装/卸载实测：安装目录、快捷方式、`installed.flag`、
`data_root() → %LOCALAPPDATA%\bmdrt_fit`、安装版冷启动 1 s 均正常；
卸载后安装目录与快捷方式清除，用户数据未动。

启动器同时支持 Edge/Chrome `--app` 独立窗口（找不到则回退默认浏览器），
只换打开方式，不影响拟合速度；`--default-browser` 可强制走浏览器。

### 剩余验收（干净机）

无 Python / 断网 / 中文用户名与含空格路径 / 非管理员安装卸载 /
Defender 与单位终端扫描 / 冷启动 ≤ 5 s（本机 2.9–3.9 s）。
本机已覆盖“无 Python PATH”“中文+空格路径”“安装/卸载”，还差真正干净机。
