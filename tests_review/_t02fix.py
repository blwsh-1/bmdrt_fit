import sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import fit_engine
out = []
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 60)
Z = zarc(F)

class FakeSol:
    def __init__(self, p, cost, status, nfev):
        self.x = np.asarray(p, float); self.cost = cost
        self.success = status > 0; self.status = status
        self.message = "Maximum number of function evaluations has been exceeded."
        self.nfev = nfev; self.jac = np.eye(len(p)); self.optimality = 1.0
orig = fit_engine.least_squares

# ---- 场景1：全部起点未收敛 ----
fit_engine.least_squares = lambda resid, p0, **kw: FakeSol(p0, 1e-8, 0, kw.get("max_nfev", 800))
try:
    r = fit_engine.fit_spectrum(F, Z.real, Z.imag, models=["V-K1-ZARC"], auto=False)
    ch = r["dec"].get("chosen")
    out.append(f"[全未收敛] chosen={ch!r} reason={str(r['dec'].get('reason'))[:100]!r}")
    row = r["fits"].get(ch) if ch else None
    f0 = list(r["fits"].values())[0]
    out.append(f"  候选 opt.converged={f0['opt']['converged']} n_unconv={f0['opt']['n_unconv']}/{f0['opt']['n_starts']}")
    out.append(f"  候选 params.unconverged={f0['params'].get('unconverged')}")
    out.append(f"  verdict={[x.get('verdict','')[:60] for x in r['dec']['ranking']]}")
finally:
    fit_engine.least_squares = orig

# ---- 场景2：真实优化器正常谱（回归：修复前后结果一致）----
r2 = fit_engine.fit_spectrum(F, Z.real, Z.imag, models=["V-K1-ZARC","V-K2-ZARC"], auto=False)
ch2 = r2["dec"]["chosen"]; f2 = r2["fits"][ch2]
out.append(f"[正常] chosen={ch2} rmse={f2['rmse']:.5f} bic={f2['bic']:.2f} "
           f"opt.converged={f2['opt']['converged']} status={f2['opt']['status']} "
           f"nfev={f2['opt']['nfev']} unconverged标记={f2['params'].get('unconverged', False)}")
out.append("  params=" + repr({k: v for k, v in f2['params'].items() if isinstance(v, float)})[:200])
Path(ROOT / "tests_review" / "t02_fix.txt").write_text("\n".join(map(str, out)), encoding="utf-8")
print("done")
