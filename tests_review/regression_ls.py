# -*- coding: utf-8 -*-
"""修复前后回归基线：真实 EIS 数据 LS 拟合结果快照。

用法：python regression_ls.py <输出json>
读取 EISmeasurements 前 3 个 xlsx，走面板同款 LS 链路（spectrum_io.parse →
fit_engine.fit_spectrum models=['V'] auto=True），记录 chosen/参数/rmse/bic。
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent   # 测试副本（代码）
DATA = Path(r"D:\bmdrt_fit\EISmeasurements")     # 真实数据（只读）
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "panel"))

import spectrum_io  # noqa: E402
import fit_engine  # noqa: E402

out = {}
files = sorted(DATA.glob("*.xlsx"))[:3]
for fp in files:
    p = spectrum_io.parse(fp)
    if p.kind == "|Z|/phase":
        # 与 server._parse_upload 同口径：相位列按度制转弧度
        mag, ph = p.v1, p.v2
        rad = np.deg2rad(ph) if np.nanmax(np.abs(ph)) <= 360 else ph
        z = mag * np.cos(rad) - 1j * mag * np.sin(rad)   # 绘图量 −Z'' 取反
    else:
        z = p.v1 + 1j * p.v2
    r = fit_engine.fit_spectrum(p.f, z.real, z.imag, models=["V"], auto=True)
    dec = r["dec"]
    fits = r["fits"]
    ch = dec.get("chosen")
    row = {
        "kind": p.kind, "n": int(p.f.size),
        "chosen": ch, "winner": dec.get("winner"),
        "reason": dec.get("reason"),
        "rmse": None if not ch else fits[ch]["rmse"],
        "bic": None if not ch or fits[ch].get("bic") is None else fits[ch]["bic"],
        "params": None if not ch else {
            k: (float(v) if isinstance(v, (int, float, np.floating))
                and np.isfinite(v) else None)
            for k, v in fits[ch]["params"].items()
            if isinstance(v, (int, float, np.floating))},
        "ranking": [(x.get("model"), x.get("rmse"))
                    for x in (dec.get("ranking") or [])[:6]],
    }
    out[fp.name] = row
    print(f"{fp.name}: chosen={ch} rmse={row['rmse']}", flush=True)

Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                             encoding="utf-8")
print("saved ->", sys.argv[1])
