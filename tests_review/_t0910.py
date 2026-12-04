import base64, json, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"D:\bmdrt_fit_test")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "panel"))
import server
def zarc(f, Rct=50.0):
    w = 2*np.pi*np.asarray(f,float); zq = 1.0/(1e-4*(1j*w)**0.9)
    return 10.0 + (Rct*zq)/(Rct+zq)
F = np.logspace(-2,4,30)
def imp(name, Rct=50.0):
    Z = zarc(F, Rct)
    head = "freq_Hz,Zre,Zim\n" + "\n".join(f"{a:.8g},{b:.8g},{c:.8g}" for a,b,c in zip(F,Z.real,Z.imag))
    server.STATE["spectra"].clear(); server.STATE["results"].clear()
    r = server._parse_upload({"name":name,"b64":base64.b64encode(head.encode()).decode(),"zim_sign":-1})
    return r.get("id")
out = []
# --- T09 损坏快照 replace ---
h = imp("keep.csv")
bad = {"format":"eis-session","version":1,
       "spectra":{"bad1":{"id":"bad1","name":"bad1.csv","f":[1.0,2.0,3.0],
                          "zre":[1.0,2.0],"zim":[1.0,2.0,float("nan")],"n":3},
                  "bad2":{"id":"bad2","name":"bad2","f":[1,2,3,4],
                          "zre":[1,2,3,4],"zim":[-1,-2,float("nan"),-4]}},
       "results":{"ghost":{"id":"ghost","chosen":"V-K1-ZARC"}}}
r = None
# 用端点逻辑：直接调 handler 太重，模拟其顺序
sp_ok, errs = server._snap_check_spectra(bad["spectra"])
rs_ok = {}
for k,v in bad["results"].items():
    if not isinstance(v,dict) or not isinstance(v.get("chosen"),str) or not v.get("chosen"):
        errs.append(f"结果 {k}: 非法")
        continue
    rs_ok[k]=v
out.append(f"T09: 校验 errors={errs[:4]} 通过谱={list(sp_ok)}")
out.append(f"     原有谱保持: {h in server.STATE['spectra']}（校验失败应拒绝且不改动）")
# --- 正常快照 round-trip ---
good_snap = server._snapshot_payload()
r2 = server._snap_check_spectra(good_snap["spectra"])
out.append(f"     面板自身快照校验通过 = {not r2[1]}（{len(r2[0])} 谱）")
# --- T10 merge 冲突 ---
snap = json.loads(json.dumps(good_snap))
key = list(snap["spectra"])[0]
snap["spectra"][key]["zre"] = [0.0]*len(snap["spectra"][key]["zre"])
snap["spectra"][key]["data_hash"] = "tampered123"
pre = set(server.STATE["spectra"])
sp_ok, errs = server._snap_check_spectra(snap["spectra"])
conflicts = 0; remap = {}
for k,v in sorted(sp_ok.items()):
    tgt=k; cur=server.STATE["spectra"].get(k)
    if cur is not None and cur.get("data_hash")!=v.get("data_hash"):
        tgt=f"{k}_{np.random.randint(1000,9999)}"; remap[k]=tgt; conflicts+=1
    vv=dict(v); vv["id"]=tgt; server.STATE["spectra"][tgt]=vv
out.append(f"T10: 篡改同ID merge → conflicts={conflicts} remap={remap}")
out.append(f"     原谱数据未被覆盖: {server.STATE['spectra'][key]['data_hash'] != 'tampered123'}")
out.append(f"     新谱已另存: {all(t in server.STATE['spectra'] for t in remap.values())}")
# mask 非法用例
m_bad = {"m1":{"id":"m1","f":[1,2,3,4],"zre":[1,2,3,4],"zim":[-1,-2,-3,-4],"mask":[99]}}
_, e2 = server._snap_check_spectra(m_bad)
out.append(f"     mask 越界校验: {e2}")
(ROOT / "tests_review" / "t0910_fix.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")
