import sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import fit_engine, export_data
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 60); Z = zarc(F)
out = []
r = fit_engine.fit_spectrum(F, Z.real, Z.imag, models=["T15_bmdrt_adr"],
                            engine="bayes",
                            bayes=dict(n_warmup=40, n_samples=40,
                                       num_chains=1, seed=0))
fits, dec = r["fits"], r["dec"]
m = dec["chosen"]
row = fits[m]
out.append(f"候选键含诊断: rhat_max={row.get('rhat_max')} ess_min={row.get('ess_min')} divergences={row.get('divergences')}")
out.append(f"notes={[x[:40] for x in (row.get('bayes_notes') or [])]}")
rk = (dec.get("ranking") or [{}])[0]
out.append(f"ranking: sample_verdict={rk.get('sample_verdict')!r} rhat_max={rk.get('rhat_max')}")
out.append(f"reason前80={dec['reason'][:80]!r}")
# 导出侧
st = export_data._opt_status(row)
out.append(f"export _opt_status={st}")
# 正常LS候选不误伤
r2 = fit_engine.fit_spectrum(F, Z.real, Z.imag, models=["V-K1-ZARC"], auto=False)
row2 = list(r2["fits"].values())[0]
out.append(f"LS候选: opt={row2['opt']['converged']} _opt_status={export_data._opt_status(row2)}")
Path(ROOT / "tests_review" / "t03_fix.txt").write_text("\n".join(map(str, out)), encoding="utf-8")
print("done")
