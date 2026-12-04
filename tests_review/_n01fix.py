import base64, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import spectrum_io, server
out = []
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
p = spectrum_io.parse(fp)
out.append(f"parse: kind={p.kind} n={p.f.size}")
out.append(f"  notes={p.notes}")
f = np.asarray(p.f, float)
out.append(f"  f范围 {f.min():.4g}~{f.max():.4g} Hz（应为1~1e5量级、无0）")
out.append(f"  首3点 f={f[:3].tolist()}")
ok = np.all(f > 0) and f.min() >= 0.5
out.append(f"  f>0 通过 = {ok}")
# 面板导入链路
server.STATE["spectra"].clear()
r = server._parse_upload({"name": fp.name,
    "b64": base64.b64encode(fp.read_bytes()).decode(), "zim_sign": "auto"})
out.append(f"导入: ok={r.get('ok')} id={r.get('id')} n={r.get('n')} err={r.get('error')}")
if r.get("ok"):
    rec = server.STATE["spectra"][r["id"]]
    out.append(f"  fmin={rec['fmin']:.4g} fmax={rec['fmax']:.4g} zmin={rec['zmin']:.3g} zmax={rec['zmax']:.3g}")
    out.append(f"  notes={[x for x in rec['notes'] if '表头' in x or 'sheet' in x or '判号' in x]}")
# 全部13个文件
n_ok = 0
for fp2 in sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx")):
    server.STATE["spectra"].clear()
    r2 = server._parse_upload({"name": fp2.name,
        "b64": base64.b64encode(fp2.read_bytes()).decode(), "zim_sign": "auto"})
    if r2.get("ok"): n_ok += 1
out.append(f"13 个真实文件导入成功数 = {n_ok}")
(ROOT / "tests_review" / "n01_fix.txt").write_text("\n".join(map(str, out)), encoding="utf-8")
print("done")
