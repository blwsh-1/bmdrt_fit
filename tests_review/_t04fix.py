import sys, threading, time
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import fit_engine, bm_real
out = []
def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2*np.pi*np.asarray(f, float)
    zq = 1.0/(Q*(1j*w)**n)
    return Rs + (Rct*zq)/(Rct+zq)
F = np.logspace(-2, 4, 40); Z = zarc(F)
log = []
lk = threading.Lock()
def stub_run(path, **kw):
    with lk:
        log.append(dict(thread=threading.current_thread().name,
                        seed_in=bm_real.KW.get("seed"),
                        out_in=str(bm_real.OUT)))
    time.sleep(0.5)
    with lk:
        log.append(dict(thread=threading.current_thread().name,
                        seed_at_exit=bm_real.KW.get("seed")))
    raise RuntimeError("stub-stop")
orig = bm_real.run
bm_real.run = stub_run
def runner(i, cfg):
    try:
        fit_engine.fit_spectrum_bmdrt_auto(F, Z.real, Z.imag, cfg=cfg)
    except Exception:
        pass
ths = [threading.Thread(target=runner, args=(i, dict(seed=11 if i == 0 else 22)),
                        name=f"job{i}") for i in range(2)]
t0 = time.time()
for th in ths: th.start()
for th in ths: th.join()
bm_real.run = orig
entry = [e for e in log if "seed_in" in e]
mismatch = []
for e in entry:
    want = 11 if e["thread"] == "job0" else 22
    if e["seed_in"] != want:
        mismatch.append((e["thread"], e["seed_in"], want))
exit_ok = []
for e in log:
    if "seed_at_exit" in e:
        want = 11 if e["thread"] == "job0" else 22
        exit_ok.append((e["thread"], e["seed_at_exit"], want))
out.append(f"时间线（{time.time()-t0:.2f}s，串行应>1.0s）:")
for e in log: out.append("  " + repr(e))
out.append(f"进入时读到别的任务 seed 的次数 = {len(mismatch)} {mismatch}")
out.append(f"退出时全局状态 = {exit_ok}")
out.append(f"桩结束后最终全局: KW.seed={bm_real.KW.get('seed')} OUT={bm_real.OUT}")
Path(ROOT / "tests_review" / "t04_fix.txt").write_text("\n".join(map(str, out)), encoding="utf-8")
print("done")
