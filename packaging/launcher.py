# -*- coding: utf-8 -*-
"""bmdrt_fit 打包入口（单进程面板服务）。

    bmdrt_fit.exe              起服务 + 开独立窗口（端口 8766，被占自动 +1）
    bmdrt_fit.exe --port 8800  指定端口
    bmdrt_fit.exe --no-browser 只起服务（调试/被别的壳调用）
    bmdrt_fit.exe --default-browser  不用 Edge/Chrome 的 --app 窗口，走默认浏览器
    bmdrt_fit.exe --version

与源码运行的差别只有三件事：路径根、日志、单实例。拟合逻辑一行不改。

依赖 P0 补丁（见 docs/PACKAGING_PLAN.md §2）：panel/server.py 的 WS / SNAP_DIR
和 panel/fit_engine.py 的 outdir 必须读 BMDRT_FIT_HOME，否则会往只读的
_MEIPASS 里写。本文件负责设置该变量。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "bmdrt_fit"
VERSION = "0.1.0"
DEFAULT_PORT = 8766


# ---------------------------------------------------------------- 路径

def resource_root() -> Path:
    """只读资源根（panel.html 等）。

    三种形态：
      frozen        → _MEIPASS（PyInstaller）
      sidecar 分发  → launcher.py 与 panel/ 同级（app/），资源根就是 app/
      仓库内运行    → packaging/ 的上一级（仓库根，panel/ 在根下）
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    here = Path(__file__).resolve().parent
    if (here / "panel" / "server.py").exists():
        return here
    return here.parent


def data_root() -> Path:
    """可写数据根：workspace / results / figures / logs。"""
    env = os.environ.get("BMDRT_FIT_HOME")
    if env:
        return Path(env).expanduser()
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.flag").exists():
            return exe_dir / "data"
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    here = Path(__file__).resolve().parent
    # 安装版：installer.iss 在 {app}\ 下写 installed.flag，数据放 LOCALAPPDATA
    if (here.parent / "installed.flag").exists():
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    # sidecar 便携版：<root>/app/launcher.py + <root>/runtime/python.exe
    if (here.parent / "runtime" / "python.exe").exists():
        return here.parent / "data"
    return here.parent


def prepare_home(home: Path) -> None:
    for sub in ("workspace", "workspace/results", "results", "figures", "logs"):
        (home / sub).mkdir(parents=True, exist_ok=True)


def setup_logging(home: Path) -> None:
    """窗口模式 sys.stdout 是 None，print 会抛 AttributeError。"""
    log = home / "logs" / "panel.log"
    try:
        f = open(log, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f
    print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start =====", flush=True)


def fatal(msg: str) -> None:
    """无控制台时用户看不到 traceback，弹个框。"""
    print(msg, flush=True)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg[:2000], APP_NAME, 0x10)
        except Exception:
            pass


# ---------------------------------------------------------------- 控制台

def hide_own_console() -> None:
    """双击启动时藏控制台；从已有 cmd 启动时不动。"""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        if k32.GetConsoleProcessList((ctypes.c_uint * 2)(), 2) <= 1:
            ctypes.windll.user32.ShowWindow(k32.GetConsoleWindow(), 0)
    except Exception:
        pass


# ---------------------------------------------------------------- 端口

def _serving(port: int, timeout: float = 0.6) -> bool:
    """该端口上已经有本面板在跑吗（判 /api/health 而不是只看端口占用）。"""
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def free_port(preferred: int, span: int = 20) -> int:
    for p in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit(f"[{APP_NAME}] {preferred}..{preferred + span} 全被占用")


def _open_app_window(url: str) -> bool:
    """用 Edge/Chrome 的 --app 模式开独立窗口，失败返回 False。

    只是换一种打开方式，不经过任何拟合代码，对速度没有影响。
    """
    if os.name != "nt":
        return False
    roots = [os.environ.get("ProgramFiles(x86)"),
             os.environ.get("ProgramFiles"),
             os.environ.get("LOCALAPPDATA")]
    rels = [("Microsoft", "Edge", "Application", "msedge.exe"),
            ("Google", "Chrome", "Application", "chrome.exe")]
    for root in roots:
        if not root:
            continue
        for rel in rels:
            exe = Path(root).joinpath(*rel)
            if not exe.exists():
                continue
            try:
                subprocess.Popen(
                    [str(exe), f"--app={url}"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000)          # CREATE_NO_WINDOW
                return True
            except OSError:
                continue
    return False


def open_when_ready(port: int, timeout_s: float = 90.0,
                    app_window: bool = True) -> None:
    """等端口真的能连上再开窗口：jax 首次导入要几秒。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                url = f"http://127.0.0.1:{port}"
                if app_window and _open_app_window(url):
                    return
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.3)


# ---------------------------------------------------------------- 主流程

def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # 先落日志再 print：窗口模式下 sys.stdout 是 None，先 print 会崩。
    home = data_root()
    os.environ["BMDRT_FIT_HOME"] = str(home)
    prepare_home(home)
    setup_logging(home)

    if argv and argv[0] in ("--version", "-V"):
        print(f"{APP_NAME} {VERSION}")
        return 0

    want_browser = "--no-browser" not in argv
    app_window = "--default-browser" not in argv
    port = DEFAULT_PORT
    if "--port" in argv:
        try:
            port = int(argv[argv.index("--port") + 1])
        except (IndexError, ValueError):
            print(f"[{APP_NAME}] --port 需要一个整数")
            return 2

    os.chdir(home)                                  # 兜底：仍用相对路径的旧代码
    sys.path.insert(0, str(resource_root()))
    sys.path.insert(0, str(resource_root() / "panel"))
    hide_own_console()

    # 单实例：已经在跑就只把浏览器叫出来，不重复起服务。
    if _serving(port):
        print(f"[{APP_NAME}] 已在运行：http://127.0.0.1:{port}", flush=True)
        if want_browser:
            url = f"http://127.0.0.1:{port}"
            if not (app_window and _open_app_window(url)):
                webbrowser.open(url)
        return 0

    port = free_port(port)
    os.environ["EIS_PANEL_PORT"] = str(port)
    print(f"[{APP_NAME}] home={home} port={port}", flush=True)
    if want_browser:
        threading.Thread(target=open_when_ready, args=(port,),
                         kwargs={"app_window": app_window}, daemon=True).start()

    try:
        import server                                # panel/server.py
    except Exception as exc:                         # noqa: BLE001
        fatal(f"加载 panel/server.py 失败：{exc!r}")
        return 1

    try:
        server.main()
    except Exception as exc:                         # noqa: BLE001
        import traceback
        fatal("面板服务异常退出：\n\n" + traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        fatal("启动失败：\n\n" + traceback.format_exc())
        sys.exit(1)
