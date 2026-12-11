# -*- coding: utf-8 -*-
"""组装 Plan B（sidecar）可分发目录。

结构（整个目录可拷走，路径全相对）：

    bmdrt_fit_sidecar/
      bmdrt_fit.bat          双击启动（pythonw，无控制台）
      bmdrt_fit_debug.bat    带控制台，排查用
      portable.flag          数据写同级 data\
      app/                   bm_*.py + panel/ + launcher.py（源码）
      runtime/               嵌入式 Python 3.10 + 完整 site-packages
      data/                  首次启动自动创建（workspace/results/figures/logs）

为什么不用 PyInstaller 冻结 jax：
    jaxlib 的 DLL 在 PyInstaller 的 _MEIPASS 下初始化失败
    （import jaxlib.utils → DLL load failed），加 runtime hook 也无效。
    sidecar 用官方 embeddable Python 原生加载 jaxlib，绕开这个问题。

用法（仓库根）：
    .buildenv\\Scripts\\python.exe packaging\\build_sidecar.py
    .buildenv\\Scripts\\python.exe packaging\\build_sidecar.py --reuse-runtime --zip
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
DIST_ROOT = ROOT / "dist"
DIST = DIST_ROOT / "bmdrt_fit_sidecar"
RUNTIME_SRC = PKG / "runtime"

BAT_MAIN = r"""@echo off
rem bmdrt_fit portable launcher (sidecar runtime)
setlocal
set "HERE=%~dp0"
if not exist "%HERE%runtime\pythonw.exe" (
  echo [bmdrt_fit] missing runtime\pythonw.exe
  pause
  exit /b 1
)
set "BMDRT_FIT_HOME=%HERE%data"
start "" "%HERE%runtime\pythonw.exe" "%HERE%app\launcher.py" %*
exit /b 0
"""

BAT_DEBUG = r"""@echo off
rem bmdrt_fit console launcher (for troubleshooting)
setlocal
set "HERE=%~dp0"
set "BMDRT_FIT_HOME=%HERE%data"
"%HERE%runtime\python.exe" "%HERE%app\launcher.py" %*
echo.
echo [bmdrt_fit] exited with code %errorlevel%
pause
"""


def git_rev() -> tuple[str, bool]:
    try:
        rev = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = bool(subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain"],
            capture_output=True, text=True, timeout=10).stdout.strip())
        return rev or "?", dirty
    except Exception:
        return "?", True


def copy_tree(src: Path, dst: Path) -> None:
    if not src.is_dir():
        raise SystemExit(f"missing: {src}")
    shutil.copytree(src, dst)


def write_notices(dist: Path) -> None:
    """从 dist-info 读真实包名/版本/许可证，不手写猜测。"""
    site = dist / "runtime" / "Lib" / "site-packages"
    lines = [
        "bmdrt_fit third-party notices",
        "=" * 32,
        "",
        "Python 3.10.7 — PSF License (see runtime\\LICENSE.txt)",
        "Microsoft Visual C++ Runtime (msvcp140.dll, vcruntime140.dll, "
        "vcruntime140_1.dll) — Microsoft Visual Studio redistributable terms",
        "",
    ]
    for di in sorted(site.glob("*.dist-info")):
        meta = di / "METADATA"
        if not meta.exists():
            continue
        name = version = lic = ""
        try:
            for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Name: ") and not name:
                    name = line[6:].strip()
                elif line.startswith("Version: ") and not version:
                    version = line[9:].strip()
                elif line.startswith("License ::") and not lic:
                    lic = line.split("::")[-1].strip()
                elif line.startswith("License: ") and not lic:
                    lic = line[9:].strip()
                elif line == "":
                    break
        except OSError:
            continue
        if name:
            lines.append(f"{name} {version}" + (f" — {lic}" if lic else ""))
    lines += ["", "完整许可证文本在各包的 .dist-info 目录内。"]
    (dist / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(lines) + "\n",
                                                  encoding="utf-8")


START_HERE = """bmdrt_fit 使用说明
==================

系统要求
--------
Windows 10 / 11，64 位。不需要安装 Python，也不需要单独装 VC++ 运行库
（msvcp140 / vcruntime140 已内置在 runtime\\ 里）。

首次使用
--------
把 zip 完整解压到可写目录（桌面、D 盘都行，不要放 C:\\Program Files）。
如果 zip 来自网络，右键 zip → 属性 → 勾选“解除锁定”再解压，
可以减少 SmartScreen / 杀软拦截。

启动
----
双击 bmdrt_fit.bat。浏览器会自动打开面板（默认 http://127.0.0.1:8766）。
8766 被占用时自动顺延到下一个空闲端口，以日志里的地址为准。

数据
----
所有数据都在本目录的 data\\ 下：
  data\\workspace\\   当前会话状态（state.json）
  data\\results\\     拟合结果、会话快照
  data\\figures\\     导出图片
  data\\logs\\        panel.log
拷走整个目录即完成迁移；删掉 data\\ 等于清空所有谱和结果。

升级
----
用新版本覆盖 app\\ 和 runtime\\ 即可，data\\ 必须保留。

排查
----
起不来时双击 bmdrt_fit_debug.bat，它会保留控制台并打印退出码；
更详细的堆栈在 data\\logs\\panel.log。

注意
----
不要只拷 bmdrt_fit.bat；runtime\\ 和 app\\ 必须一起拷走。
本目录不需要安装 Python，也不写注册表。
"""


def copy_vc_runtime(dist: Path) -> None:
    """把 VC++ 运行库补进 runtime/。

    embeddable Python 只带 vcruntime140/140_1，但 jaxlib 的 jax_common.dll
    还依赖 MSVCP140.dll。干净机没装 VC++ 2015-2022 运行库时，
    import jaxlib.utils 会直接 DLL load failed。
    三个 DLL 必须同版本（系统里的 msvcp140 往往比 embeddable 自带的
    vcruntime 新，混搭会缺导出符号），所以整组从 System32 复制。
    """
    src_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    dst = dist / "runtime"
    versions = []
    for name in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        src = src_dir / name
        if not src.exists():
            raise SystemExit(f"missing VC runtime: {src}")
        shutil.copy2(src, dst / name)
        versions.append(name)
    print(f"[build] vc runtime: {', '.join(versions)} (from System32)")


def verify_runtime(dist: Path) -> None:
    """构建后检查关键第三方文件，把「缺包」挡在安装之前。

    2026-12-07 安装版 arviz/data 被 Inno 的 Excludes 误删，
    import arviz 直接报 unknown location；这里保证 sidecar 产物本身完整。
    """
    site = dist / "runtime" / "Lib" / "site-packages"
    critical = ("arviz/data/__init__.py", "arviz/data/converters.py",
                "numpyro/__init__.py")
    missing = [rel for rel in critical if not (site / rel).is_file()]
    if missing:
        raise SystemExit("[build] runtime 缺少关键文件：" + ", ".join(missing))


def build(reuse_runtime: bool) -> None:
    cached_runtime = None
    if DIST.exists():
        # 只允许删 dist 下的构建产物
        if DIST_ROOT not in DIST.parents:
            raise SystemExit(f"refuse to remove: {DIST}")
        if reuse_runtime and (DIST / "runtime").exists():
            # runtime 349 MB，改代码时没必要每次重拷：先挪走再挪回来
            cached_runtime = DIST_ROOT / "_runtime_cache"
            if cached_runtime.exists():
                shutil.rmtree(cached_runtime)
            print("[build] runtime: cache existing")
            (DIST / "runtime").rename(cached_runtime)
        print(f"[build] clean {DIST}")
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    # ---- app/：内核 + 面板 + 启动器
    app = DIST / "app"
    app.mkdir()
    n_py = 0
    for p in sorted(ROOT.glob("*.py")):
        shutil.copy2(p, app / p.name)
        n_py += 1
    panel_dst = app / "panel"
    panel_dst.mkdir()
    for p in sorted((ROOT / "panel").glob("*.py")):
        shutil.copy2(p, panel_dst / p.name)
        n_py += 1
    html = ROOT / "panel" / "panel.html"
    if not html.exists():
        raise SystemExit(f"missing: {html}")
    shutil.copy2(html, panel_dst / "panel.html")
    shutil.copy2(PKG / "launcher.py", app / "launcher.py")
    print(f"[build] app: {n_py} py + panel.html")

    # ---- runtime/
    rt_dst = DIST / "runtime"
    if RUNTIME_SRC.is_dir():
        if cached_runtime is not None:
            cached_runtime.rename(rt_dst)
            print("[build] runtime: reused")
        elif reuse_runtime and rt_dst.exists():
            print("[build] runtime: reuse existing")
        else:
            print("[build] runtime: copying (this takes a while)")
            copy_tree(RUNTIME_SRC, rt_dst)
    else:
        raise SystemExit(f"missing runtime: {RUNTIME_SRC}")

    # jaxlib 额外依赖 MSVCP140（embeddable 不自带），见函数 docstring
    copy_vc_runtime(DIST)
    verify_runtime(DIST)

    # ---- 说明与标记
    for name in ("LICENSE", "README.md"):
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, DIST / name)
    ico = PKG / "bmdrt_fit.ico"
    if ico.exists():
        shutil.copy2(ico, DIST / "bmdrt_fit.ico")   # 安装包与快捷方式图标
    (DIST / "使用说明.txt").write_text(START_HERE, encoding="utf-8")
    write_notices(DIST)
    (DIST / "portable.flag").write_text("", encoding="ascii")
    (DIST / "bmdrt_fit.bat").write_text(BAT_MAIN, encoding="ascii", newline="\r\n")
    (DIST / "bmdrt_fit_debug.bat").write_text(BAT_DEBUG, encoding="ascii", newline="\r\n")

    rev, dirty = git_rev()
    ver = "0.1.0"
    info = [
        f"bmdrt_fit {ver} (sidecar)",
        f"built: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"commit: {rev}{' (dirty)' if dirty else ''}",
        f"python: {sys.version.split()[0]}",
        "runtime: embeddable Python 3.10.7",
        "",
        "启动：双击 bmdrt_fit.bat",
        "数据：data\\（谱、拟合结果、会话快照、日志）",
        "排查：bmdrt_fit_debug.bat 会保留控制台并打印退出码",
    ]
    (DIST / "BUILD_INFO.txt").write_text("\n".join(info) + "\n", encoding="utf-8")
    if dirty:
        print("[build] WARNING: working tree dirty, artifact will not match a commit")


def zip_dist() -> Path:
    out = DIST_ROOT / "bmdrt_fit_sidecar.zip"
    print(f"[build] zip -> {out}")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(DIST.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(DIST_ROOT)
            # 运行时数据与安装标记不属于便携包
            if rel.parts[:2] in (("bmdrt_fit_sidecar", "data"),
                                 ("bmdrt_fit_sidecar", "installed.flag")):
                continue
            z.write(p, rel)
    return out


def size_mb(p: Path) -> float:
    if p.is_file():
        return p.stat().st_size / 1024 / 1024
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1024 / 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-runtime", action="store_true",
                    help="runtime/ 已存在时跳过复制（改代码时快很多）")
    ap.add_argument("--zip", action="store_true", help="额外打一个 zip")
    args = ap.parse_args()

    t0 = time.time()
    build(args.reuse_runtime)
    print(f"[build] dist: {DIST}  ({size_mb(DIST):.0f} MB)")
    if args.zip:
        out = zip_dist()
        print(f"[build] zip: {out}  ({size_mb(out):.0f} MB)")
    print(f"[build] OK in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
