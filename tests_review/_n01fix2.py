import base64, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import spectrum_io, server
out = []
fp = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
# 选表：指定不同电流档
for sh in ("50 mA cm-2", "500 mA cm-2", "不存在表"):
    try:
        p = spectrum_io.parse(fp, sheet=sh)
        out.append(f"sheet={sh!r}: kind={p.kind} n={p.f.size} f {p.f.min():.4g}~{p.f.max():.4g}Hz")
    except Exception as e:
        out.append(f"sheet={sh!r}: 拒绝 {type(e).__name__}: {str(e)[:80]}")
# 不指定 = 自动挑（回归：应与之前一致）
p0 = spectrum_io.parse(fp)
out.append(f"auto: n={p0.f.size} notes0={p0.notes[0]}")
# 真实 CSV 回归（合成度制谱）
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2,4,60); Z = zarc(F)
csv = "freq_Hz,Zre,Zim\n" + "\n".join(f"{a:.8g},{b:.8g},{c:.8g}" for a,b,c in zip(F,Z.real,Z.imag))
tc = ROOT/"tests_review"/"n01_regress.csv"
tc.write_text(csv, encoding="utf-8")
p1 = spectrum_io.parse(tc)
out.append(f"普通CSV回归: kind={p1.kind} n={p1.f.size} f偏差={float(np.max(np.abs(p1.f-F))):.2e}")
# 导入接口带 sheet
server.STATE["spectra"].clear()
r = server._parse_upload({"name": fp.name,
    "b64": base64.b64encode(fp.read_bytes()).decode(), "zim_sign": "auto",
    "xlsx_sheet": "500 mA cm-2"})
out.append(f"导入+sheet: ok={r.get('ok')} n={r.get('n')}")
(ROOT / "tests_review" / "n01_fix2.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")
