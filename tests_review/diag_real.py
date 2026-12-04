# -*- coding: utf-8 -*-
"""诊断：真实 xlsx 走面板导入链路后 LS 拟合崩溃点定位。"""
import base64
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent   # 测试副本代码
DATA = Path(r"D:\bmdrt_fit\EISmeasurements")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "panel"))

import server  # noqa: E402  （测试副本的 server，workspace 为空）
import fit_engine  # noqa: E402

for fp in sorted(DATA.glob("*.xlsx"))[:3]:
    item = {"name": fp.name,
            "b64": base64.b64encode(fp.read_bytes()).decode(),
            "zim_sign": "auto"}
    out = server._parse_upload(item)
    sid = out.get("id")
    rec = server.STATE["spectra"].get(sid or "", {})
    f = np.array(rec.get("f", []), float)
    zr = np.array(rec.get("zre", []), float)
    zi = np.array(rec.get("zim", []), float)
    dup = int(f.size - np.unique(f).size)
    print(f"\n== {fp.name}: ok={out.get('ok')} n={f.size} 重复频率={dup} "
          f"kind={rec.get('kind')} notes={out.get('notes')}")
    if dup:
        u, c = np.unique(f, return_counts=True)
        print("   重复频率示例:", [(float(x), int(k)) for x, k in
                                  zip(u[c > 1][:3], c[c > 1][:3])])
    try:
        r = fit_engine.fit_spectrum(f, zr, zi, models=["V"], auto=True)
        print(f"   fit OK chosen={r['dec'].get('chosen')}")
    except Exception as e:
        print(f"   fit 崩溃: {type(e).__name__}: {e}")
        # 复算候选池，看 BIC 分布
        z = zr + 1j * zi
        o = np.argsort(f)
        ff, zz = f[o], z[o]
        w = 2 * np.pi * ff
        for m in ["V-K1-ZARC", "V-K2-ZARC", "V-K3-ZARC", "V-K4-ZARC"]:
            try:
                fit = fit_engine.fit_one(w, zz, m)
                print(f"   {m}: rmse={fit['rmse']} bic={fit['bic']} "
                      f"frac_best={fit.get('frac_best')} max_corr={fit.get('max_corr')}")
            except Exception as e2:
                print(f"   {m}: fit_one 异常 {type(e2).__name__}: {e2}")
