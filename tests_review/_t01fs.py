import sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT))
from fit_store import load_spectrum_csv
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 40)
z = zarc(F)
mag, pd, pr = np.abs(z), np.angle(z, deg=True), np.angle(z)
tmp = ROOT / "tests_review"
out = []
def mk(name, head, cols):
    lines = [head] + [f"{f:.8g},{m:.8g},{p:.8g}" for f,m,p in zip(F,mag,cols)]
    fp = tmp / name
    fp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return fp
for tag, head, cols in [("fs_deg.csv", "freq_Hz,|Z|,phase_deg", pd),
                        ("fs_rad.csv", "freq_Hz,|Z|,phase_rad", pr),
                        ("fs_bare_rad.csv", "freq_Hz,|Z|,phase", pr)]:
    fp = mk(tag, head, cols)
    try:
        f, Z = load_spectrum_csv(fp)
        out.append(f"{tag}: Zre偏差={float(np.max(np.abs(Z.real-z.real))):.3e} Zim偏差={float(np.max(np.abs(Z.imag-z.imag))):.3e}")
    except SystemExit as e:
        out.append(f"{tag}: 拒绝 -> {str(e)[:60]}")
Path(tmp / "t01_fs.txt").write_text("\n".join(out), encoding="utf-8")
print("\n".join(out))
