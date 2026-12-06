# -*- coding: utf-8 -*-
"""PyInstaller runtime hook：冻结后把 jaxlib 的 DLL 目录加进搜索路径。

jaxlib/jax_common.dll 有传递依赖，bootloader 只登记了 numpy/pandas/scipy/
ml_dtypes 的 libs，漏了 jaxlib，导致 import jaxlib.utils 时
"DLL 初始化例程失败"(ERROR_DLL_INIT_FAILED)。本 hook 在任何 jax 导入前
把 _MEIPASS/jaxlib 与 mlir/_mlir_libs 注册进去。
"""
import os
import sys

if getattr(sys, "frozen", False):
    base = sys._MEIPASS
    for sub in ("jaxlib",
                os.path.join("jaxlib", "mlir", "_mlir_libs"),
                os.path.join("jaxlib", "cpu"),
                "ml_dtypes.libs"):
        d = os.path.join(base, sub)
        if os.path.isdir(d):
            try:
                os.add_dll_directory(d)
            except (AttributeError, OSError):
                # 兜底：老版本或注册失败时并进 PATH
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
