# packaging — bmdrt_fit 出包说明

## 现状（2026-12-06）

| 路线 | 状态 | 说明 |
|---|---|---|
| A. PyInstaller onedir | **弃用** | 面板能起，但 `import jaxlib.utils` 在 `_MEIPASS` 下 DLL 初始化失败（加 runtime hook 也无效），贝叶斯/NUTS 不可用 |
| B. sidecar（embeddable Python） | **采用** | 原生加载 jaxlib，端到端验证通过 |

sidecar 产物：`dist/bmdrt_fit_sidecar/`（约 575 MB，zip 约 190 MB）。

## 构建

```bat
py -3.10 -m venv .buildenv
.buildenv\Scripts\pip install -r requirements.txt pyinstaller
packaging\build_sidecar.bat
```

或直接：

```bat
.buildenv\Scripts\python.exe packaging\build_sidecar.py --reuse-runtime --zip
```

- `--reuse-runtime`：`dist/` 里已有 `runtime/` 时先挪走再挪回，避免每次重拷 349 MB。
- `--zip`：额外生成 `dist/bmdrt_fit_sidecar.zip`。
- `BUILD_INFO.txt` 记录构建时间、commit、Python 版本；工作区不干净会标 `(dirty)`。

## 产物结构

```
bmdrt_fit_sidecar/
  bmdrt_fit.bat          双击启动（pythonw，无控制台）
  bmdrt_fit_debug.bat    带控制台，排查用
  portable.flag          数据写同级 data\
  使用说明.txt
  BUILD_INFO.txt
  THIRD_PARTY_NOTICES.txt
  app/                   bm_*.py + panel/ + launcher.py
  runtime/               embeddable Python 3.10.7 + site-packages
  data/                  首次启动创建（workspace/results/figures/logs）
```

`app/launcher.py` 的路径规则：`runtime/python.exe` 与 `app/` 同级 → 便携模式；
存在 `installed.flag` → 安装模式，数据写 `%LOCALAPPDATA%\bmdrt_fit`。

## 验证

```bat
.buildenv\Scripts\python.exe tools\verify_sidecar.py
```

做四件事：路径隔离（断言 `server/bm_core/fit_engine` 从 `dist/app` 加载）、
起服务、导入合成谱、跑 NUTS + `/api/plot` 出图。

2026-12-06 实测：冷启动 3.9 s，K=2 / 500+1000×2，
R̂=1.0023、ESS=1040、0 发散，出图 59 KB，PASS。改目录名后复测同样 PASS。

追加两项“别人电脑”测试，均 PASS：

- 放到 `dist/测试 目录/`（中文 + 空格路径），冷启动 2.9 s，NUTS 42.6 s；
- 把 PATH 砍到只剩 `C:\Windows\System32;C:\Windows`（没有 Python），同样跑通。

VC++ 运行库：`jax_common.dll` 依赖 `MSVCP140.dll`，而 embeddable Python
只带 vcruntime。干净机没装 VC++ 2015-2022 时 jax 会 DLL load failed。
`build_sidecar.py` 会把 `msvcp140.dll / vcruntime140.dll / vcruntime140_1.dll`
整组从 System32 复制进 `runtime/`（三者必须同版本，混搭会缺导出符号）。

## 分发

给别人**给 zip，不要给裸目录**：`dist/bmdrt_fit_sidecar.zip`（约 190 MB）。
裸目录容易漏 `runtime/` 里的隐藏文件，压缩包也方便校验完整性。

对方需要知道的只有三件事：

1. Windows 10/11 64 位，不需要装 Python 或 VC++ 运行库；
2. 解压到可写目录（桌面、D 盘），不要放 `C:\Program Files`；
3. 双击 `bmdrt_fit.bat`，默认用 Edge 的 `--app` 模式开独立窗口
   （没有 Edge/Chrome 时回退默认浏览器）。

zip 若经网络传输，右键属性勾“解除锁定”再解压，可减少 SmartScreen/杀软拦截。
升级时覆盖 `app/` 与 `runtime/`，**保留 `data/`**。

190 MB 用微信传可能不稳，建议网盘或企业微信/QQ 文件中转。

## 独立窗口

`launcher.py` 优先用 Edge（其次 Chrome）的 `--app=URL` 打开独立窗口，
不显示地址栏/标签页；都找不到时回退 `webbrowser`。只换打开方式，
不经过拟合代码，对速度没有影响。

```bat
bmdrt_fit.bat                     :: 独立窗口
bmdrt_fit.bat --default-browser   :: 强制走默认浏览器
```

2026-12-06 实测：窗口标题 `EIS Panel - LS / Bayes ...`，开窗成功，
关窗不影响服务。Edge/Chrome 外壳自带标题栏，页面内的
最小化/最大化/关闭按钮会自动隐藏（`html.browser-shell .winctl`），
不再出现两套窗口按钮。

## 安装包

已编译：`dist/bmdrt_fit_setup.exe`（112 MB，Inno Setup 6.7.3）。

- 快捷方式：开始菜单 + 可选桌面，指向 `runtime\pythonw.exe app\launcher.py`；
- 安装位置：`{localappdata}\Programs\bmdrt_fit`，免 UAC；
- 数据位置：`{localappdata}\bmdrt_fit`（安装时写 `installed.flag`，与安装目录分离）；
- 卸载：默认保留用户数据，弹窗询问是否删除。

编译命令：

```bat
packaging\build_installer.bat
```

或：

```bat
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

2026-12-06 静默安装/卸载实测（`/VERYSILENT /DIR=D:\...\_tmp_install`）：

- 安装成功，`installed.flag` 已写，开始菜单快捷方式出现；
- `data_root()` 正确返回 `C:\Users\<user>\AppData\Local\bmdrt_fit`；
- 安装版冷启动 1 s（`/api/health` 200）；
- 静默卸载后安装目录与快捷方式均清除，用户数据目录未动。

图标与中文界面（2026-12-07）：

- `packaging/make_icon.py` 生成 `bmdrt_fit.ico`（256/128/64/48/32/16 六种尺寸）：
  深蓝圆角底 + Nyquist 弧 + 频点 + `EIS` 字样；弧在横轴上方、
  低频 45° 尾巴在右侧（高频在左、低频在右）；
- `packaging/ChineseSimplified.isl`（Inno 官方 6.5.0+ 翻译）与脚本同目录，
  `[Languages]` 只保留简体中文，安装/卸载界面全中文，也不再出现语言选择页；
- setup 图标、开始菜单与桌面快捷方式图标都指向 `bmdrt_fit.ico`。

重新生成：

```bat
.buildenv\Scripts\python.exe packaging\make_icon.py
packaging\build_sidecar.bat
packaging\build_installer.bat
```

## 仍需完成

- 干净机验收：无 Python、断网、中文用户名/含空格路径、非管理员、Defender 扫描
  （本机已覆盖“无 Python PATH”“中文+空格路径”“安装/卸载”，还差真正干净机）。
- 代码签名（可选，需要证书；能明显降低 SmartScreen/杀软误报）。
- 对外分发方式：未签名时可直接发文件；若走 GitHub Releases，需单独确认后再上传。
