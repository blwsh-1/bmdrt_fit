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
3. 双击 `bmdrt_fit.bat`，浏览器会自动打开 `127.0.0.1:8766`。

zip 若经网络传输，右键属性勾“解除锁定”再解压，可减少 SmartScreen/杀软拦截。
升级时覆盖 `app/` 与 `runtime/`，**保留 `data/`**。

190 MB 用微信传可能不稳，建议网盘或企业微信/QQ 文件中转。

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
