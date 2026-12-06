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

## 安装包

`installer.iss` 已按 sidecar 结构写好：快捷方式指向
`runtime\pythonw.exe app\launcher.py`，安装时写 `installed.flag`，
卸载默认保留 `%LOCALAPPDATA%\bmdrt_fit` 的用户数据。

**尚未编译**：本机没装 Inno Setup 6（`ISCC.exe` 不存在）。
装好后运行：

```bat
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

图标（`bmdrt_fit.ico`）和简体中文语言包仍是注释状态，放好文件再取消注释。

## 仍需完成

- 干净机验收：无 Python、断网、中文用户名/含空格路径、非管理员、Defender 扫描。
- 安装包编译与卸载流程实测。
- 代码签名（可选，降低 SmartScreen/杀软误报）。
