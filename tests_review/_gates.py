import sys, base64
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import spectrum_io, server
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
p = spectrum_io.parse(fp)
f, zr, zi = np.asarray(p.f, float), np.asarray(p.v1, float), np.asarray(p.v2, float)
item = {"name": fp.name, "b64": base64.b64encode(fp.read_bytes()).decode(), "zim_sign": "auto"}
server.STATE["spectra"].clear()
# 复制 _parse_upload 逻辑逐门检查
mag, ph = p.v1, p.v2
rejection = {}
rejection["finite_f"] = bool(np.isfinite(f).all())
rejection["n>=4"] = len(f) >= 4
rejection["f>0 all"] = bool(np.all(f > 0))
rejection["n_f<=0"] = int((f <= 0).sum())
rejection["n_f==0"] = int((f == 0).sum())
rejection["f head"] = [float(x) for x in f[:4]]
rejection["f tail"] = [float(x) for x in f[-2:]]
rejection["finite_zr"] = bool(np.isfinite(zr).all())
rejection["finite_zi"] = bool(np.isfinite(zi).all())
Path(ROOT / "tests_review" / "gates.txt").write_text(
    repr(rejection), encoding="utf-8")
print("done")
