# -*- mode: python ; coding: utf-8 -*-
"""bmdrt_fit PyInstaller spec（onedir，单进程面板）。

用法（仓库根、构建 venv 的解释器）：
    .buildenv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean packaging\\bmdrt_fit.spec
产出：
    dist\\bmdrt_fit\\bmdrt_fit.exe

四条硬约束：
1. onedir，不要 onefile：jaxlib 200 MB，自解压每次启动 10 s+，杀软误报重灾区；
2. 不要 strip / 不要 UPX：jax 的 .pyd/.dll 处理后加载失败；
3. jax / jaxlib 必须 copy_metadata：jax 用 importlib.metadata 查版本和插件；
4. panel/panel.html 要落到 _MEIPASS/panel/ 下——server.py 用
   Path(__file__).parent/'panel.html' 读它，结构必须对上。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path(SPECPATH).resolve().parent
PKG = ROOT / "packaging"

datas, binaries, hiddenimports = [], [], []

# ---- 第三方整包收集：jaxlib 的 DLL / MLIR 数据、numpyro 子模块、openpyxl 等
for pkg in ("jax", "jaxlib", "numpyro", "arviz", "openpyxl"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# ---- dist-info：jax/_src/xla_bridge.py 用 importlib.metadata.entry_points 找后端插件，
#      缺元数据会抛 PackageNotFoundError，不是"降级"而是直接失败。
for pkg in ("jax", "jaxlib", "numpyro", "arviz", "ml_dtypes",
            "scipy", "numpy", "matplotlib", "pandas", "openpyxl"):
    try:
        datas += copy_metadata(pkg)
    except Exception as exc:
        print(f"[spec] copy_metadata({pkg}) skipped: {exc}")

# ---- 项目模块
# 内核在函数内 import（fit_engine.py:1398 `import bm_real` 等），PyInstaller 的
# 字节码分析照样能看到，不必手写；这里显式列出是为了"少一个模块就早失败"。
hiddenimports += [p.stem for p in ROOT.glob("bm_*.py")]
hiddenimports += [p.stem for p in (ROOT / "panel").glob("*.py") if p.stem != "server"]
hiddenimports += ["server"]

# ---- 只读静态资源
for rel, dest in (
    ("panel/panel.html", "panel"),
    ("LICENSE", "."),
):
    src = ROOT / rel
    if src.exists():
        datas.append((str(src), dest))

a = Analysis(
    [str(PKG / "launcher.py")],
    pathex=[str(ROOT), str(ROOT / "panel")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(PKG / "rthooks" / "hook_jax_dll.py")],
    excludes=[
        "tkinter", "IPython", "jupyter", "jupyter_client", "jupyter_core",
        "notebook", "ipykernel", "pytest", "sphinx", "dash", "plotly",
        "PyQt5", "PyQt6", "PySide2", "PySide6", "wx",
        "matplotlib.backends.backend_qt5agg",
        "matplotlib.backends.backend_qtagg",
        "matplotlib.backends.backend_tkagg",
        "pandas.tests",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="bmdrt_fit",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,                 # 约束 2
    upx=False,                   # 约束 2
    console=False,               # 本项目无子进程，不需要控制台；日志落 logs\panel.log
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PKG / "bmdrt_fit.ico") if (PKG / "bmdrt_fit.ico").exists() else None,
    version=str(PKG / "version_info.txt") if (PKG / "version_info.txt").exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="bmdrt_fit",
)
