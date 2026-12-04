import base64, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import server
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 60)
z = zarc(F)
mag, ph_deg, ph_rad = np.abs(z), np.angle(z, deg=True), np.angle(z)
out = []
def imp(tag, head, cols):
    body = "\n".join(f"{f:.8g},{m:.8g},{p:.8g}" for f,m,p in zip(F,mag,cols))
    b64 = base64.b64encode((head+"\n"+body+"\n").encode()).decode()
    server.STATE["spectra"].clear()
    r = server._parse_upload({"name": tag+".csv", "b64": b64, "zim_sign": -1})
    if r.get("ok"):
        s = server.STATE["spectra"][r["id"]]
        d = float(np.max(np.abs(np.array(s["zre"])-z.real)))
        out.append(f"{tag}: ok=True notes={[x for x in r['notes'] if '相位' in x]} Zre偏差={d:.3e}")
    else:
        out.append(f"{tag}: ok=False error={r.get('error')[:70]}")
imp("deg_marked", "freq_Hz,|Z|_ohm,phase_deg", ph_deg)
imp("rad_marked", "freq_Hz,|Z|_ohm,phase_rad", ph_rad)
imp("bare_phase_small", "freq_Hz,|Z|_ohm,phase", ph_rad)
imp("bare_phase_deg", "freq_Hz,|Z|_ohm,phase", ph_deg)
z_near = zarc(F, 10.0, 1.0, 1e-4, 0.98)  # 近纯阻：deg 数值全 ≤7°（<π），无标记判不出
mag2, ph2d = np.abs(z_near), np.angle(z_near, deg=True)
imp("near_pure_R_unmarked", "freq_Hz,|Z|_ohm,phase", ph2d)
server.STATE["spectra"].clear()
r = server._parse_upload({"name": "forced.csv", "b64": base64.b64encode(
    ("freq_Hz,|Z|,phase\n" + "\n".join(f"{f:.6g},{m:.6g},{p:.6g}" for f,m,p in zip(F,mag,ph_rad))).encode()).decode(),
    "zim_sign": -1, "phase_unit": "rad"})
out.append(f"forced_rad(无标记列名): ok={r.get('ok')} notes={[x for x in (r.get('notes') or []) if '相位' in x]}")
if r.get("ok"):
    s = server.STATE["spectra"][r["id"]]
    out.append(f"  Zre偏差={float(np.max(np.abs(np.array(s['zre'])-z.real))):.3e}")
Path(ROOT / "tests_review" / "t01_fix.txt").write_text("\n".join(out), encoding="utf-8")
print("ok")
