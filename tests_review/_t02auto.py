import sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import fit_engine
class FakeSol:
    def __init__(self, p, cost, status, nfev):
        self.x = np.asarray(p, float); self.cost = cost
        self.success = status > 0; self.status = status
        self.message = "Maximum number of function evaluations has been exceeded."
        self.nfev = nfev; self.jac = np.eye(len(p)); self.optimality = 1.0
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 60); Z = zarc(F)
orig = fit_engine.least_squares
fit_engine.least_squares = lambda resid, p0, **kw: FakeSol(p0, 1e-8, 0, 800)
try:
    r = fit_engine.fit_spectrum(F, Z.real, Z.imag, models=["V"], auto=True)
    out = [f"[auto全未收敛] chosen={r['dec'].get('chosen')!r} "
           f"winner={r['dec'].get('winner')!r}",
           f"reason={str(r['dec'].get('reason'))[:160]!r}",
           f"ranking verdicts={[x.get('verdict','')[:70] for x in (r['dec'].get('ranking') or [])[:3]]}"]
finally:
    fit_engine.least_squares = orig
Path(ROOT / "tests_review" / "t02_auto.txt").write_text("\n".join(out), encoding="utf-8")
print("done")
