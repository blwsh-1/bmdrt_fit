# -*- mode: python ; coding: utf-8 -*-
"""最小 jax 冻结 spike（onedir）：只测 jax/numpyro 在冻结环境能否采样。"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

RTHOOK = str(Path(SPECPATH).resolve() / "rthooks" / "hook_jax_dll.py")

datas, binaries, hiddenimports = [], [], []
for pkg in ("jax", "jaxlib", "numpyro"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
for pkg in ("jax", "jaxlib", "numpyro", "ml_dtypes", "scipy", "numpy"):
    try:
        datas += copy_metadata(pkg)
    except Exception as exc:
        print(f"[spike-spec] copy_metadata({pkg}) skipped: {exc}")

a = Analysis(
    ["..\\tools\\spike_jax.py"],
    pathex=[".."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[RTHOOK],
    excludes=["tkinter", "IPython", "matplotlib", "pandas", "arviz"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="spike_jax",
          debug=False, strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
               upx_exclude=[], name="spike_jax")
