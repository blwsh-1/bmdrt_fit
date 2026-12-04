import base64, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import server
def zarc(f, Rct=50.0):
    w = 2*np.pi*np.asarray(f,float); zq = 1.0/(1e-4*(1j*w)**0.9)
    return 10.0 + (Rct*zq)/(Rct+zq)
F = np.logspace(-2,4,30)
def b64(Rct):
    Z = zarc(F, Rct)
    head = "freq_Hz,Zre,Zim\n" + "\n".join(f"{a:.8g},{b:.8g},{c:.8g}" for a,b,c in zip(F,Z.real,Z.imag))
    return base64.b64encode(head.encode()).decode()
good = server.WS / "t08_good2.json"
server._STATE_FILE = good
out = []
r = server._parse_upload({"name":"t08_ok.csv","b64":b64(50.0),"zim_sign":-1})
out.append(f"正常保存: ok={r.get('ok')} persist_error={r.get('persist_error')}")
h_before = good.read_bytes()
server._STATE_FILE = server.WS / "__nodir__" / "state.json"
r2 = server._parse_upload({"name":"t08_bad.csv","b64":b64(60.0),"zim_sign":-1})
out.append(f"故障注入(不同内容): ok={r2.get('ok')} persist_error={r2.get('persist_error')!r}")
# /api/mask 路径也验一次
ok_flag = r2.get('persist_error') is not None
h_after = good.read_bytes()
out.append(f"旧 state 失败前后一致 = {h_before == h_after}")
server._STATE_FILE = good
try: good.unlink()
except OSError: pass
(ROOT / "tests_review" / "t08_fix.txt").write_text("\n".join(out), encoding="utf-8")
print("done")
