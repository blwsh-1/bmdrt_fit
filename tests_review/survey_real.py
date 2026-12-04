# -*- coding: utf-8 -*-
"""全部真实 xlsx：解析质量普查（非有限值位置、能否导入、能否拟合）。"""
import base64
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "panel"))

import spectrum_io  # noqa: E402
import server  # noqa: E402
import fit_engine  # noqa: E402

lines = []
for fp in sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx")):
    p = spectrum_io.parse(fp)
    f, zr, zi = np.asarray(p.f, float), np.asarray(p.v1, float), np.asarray(p.v2, float)
    badf = int((~np.isfinite(f)).sum())
    badz = int((~np.isfinite(zr)).sum() + (~np.isfinite(zi)).sum())
    item = {"name": fp.name,
            "b64": base64.b64encode(fp.read_bytes()).decode(),
            "zim_sign": "auto"}
    server.STATE["spectra"].clear()
    out = server._parse_upload(item)
    sid = out.get("id")
    fit_note = "-"
    if sid:
        rec = server.STATE["spectra"][sid]
        try:
            r = fit_engine.fit_spectrum(np.array(rec["f"], float),
                                        np.array(rec["zre"], float),
                                        np.array(rec["zim"], float),
                                        models=["V"], auto=True)
            fit_note = (f"chosen={r['dec'].get('chosen')} "
                        f"rmse={r['fits'].get(r['dec'].get('chosen'), {}).get('rmse')}")
        except Exception as e:
            fit_note = f"fit崩溃 {type(e).__name__}: {e}"
    lines.append(f"{fp.name}: kind={p.kind} n={f.size} 非有限 f={badf} z={badz} "
                 f"| 导入={out.get('ok') or out.get('error')} | {fit_note}")

Path(ROOT / "tests_review" / "survey.txt").write_text(
    "\n".join(lines), encoding="utf-8")
print("\n".join(lines))
