import base64, json, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
import numpy as np
COPY = Path(r"D:\bmdrt_fit_test"); PANEL = COPY / "panel"
PORT = 8802; BASE = f"http://127.0.0.1:{PORT}"
PYEXE = r"D:\dmdrt\env\Scripts\python.exe"
def req(path, data=None, timeout=60):
    body = json.dumps(data).encode() if data is not None else None
    r = urllib.request.Request(BASE+path, data=body, method="POST" if body is not None else "GET")
    if body is not None: r.add_header("Content-Type","application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp: return resp.status, resp.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
def rj(p, **kw):
    st, b = req(p, **kw)
    try: return st, json.loads(b.decode("utf-8"))
    except Exception: return st, b[:200]
def zarc(f, Rct=50.0):
    w = 2*np.pi*np.asarray(f,float); zq = 1.0/(1e-4*(1j*w)**0.9)
    return 10.0 + (Rct*zq)/(Rct+zq)
F = np.logspace(-2,4,40); Z = zarc(F)
head = "freq_Hz,Zre,Zim\n" + "\n".join(f"{a:.8g},{b:.8g},{c:.8g}" for a,b,c in zip(F,Z.real,Z.imag))
home = COPY / "tests_review" / "_home4"
for sub in ("","LocalAppData","AppData"): (home/sub if sub else home).mkdir(parents=True, exist_ok=True)
env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
       "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
       "USERPROFILE": str(home), "HOME": str(home),
       "LOCALAPPDATA": str(home/"LocalAppData"), "APPDATA": str(home/"AppData"), "MPLBACKEND":"Agg"}
srv = subprocess.Popen([PYEXE,"-I",str(PANEL/"server.py")], cwd=str(COPY), env=env,
                       stdout=open(COPY/"tests_review"/"server_http4.log","ab"), stderr=subprocess.STDOUT)
out=[]
try:
    t0=time.time()
    while time.time()-t0<120:
        try:
            st,_=req("/api/spectra",timeout=3)
            if st==200: break
        except Exception: pass
        time.sleep(0.5)
    st, o = rj("/api/import", data={"files":[{"name":"e2e_a.csv","b64":base64.b64encode(head.encode()).decode(),"zim_sign":-1}]})
    a = (o.get("items") or [{}])[0].get("id")
    # T09: 损坏快照 replace 应 400 且原状态完整
    bad = {"format":"eis-session","version":1,
           "spectra":{"bad1":{"id":"bad1","f":[1,2,3],"zre":[1,2],"zim":[1,2,3]}},
           "results":{"ghost":{"id":"ghost","chosen":"V-K1-ZARC"}}}
    st, r = rj("/api/session/load", data={"content":bad,"mode":"replace"})
    st2, sp = rj("/api/spectra")
    out.append(f"T09: 拒绝状态={st} error={str(r.get('error'))[:40]!r} details={str(r.get('details'))[:60]!r}")
    out.append(f"     原谱保留={any(s.get('id')==a for s in sp.get('spectra',[]))} bad1入库={any(s.get('id')=='bad1' for s in sp.get('spectra',[]))}")
    # 正常快照 round-trip 不受影响
    st, snap = rj("/api/session/save", data={"name":"e2e"})
    st, r = rj("/api/session/load", data={"name":snap["name"],"mode":"merge"})
    out.append(f"正常快照 merge: {st} ok={r.get('ok')} conflicts={r.get('conflicts')}")
    # T10: 同 ID 篡改内容 merge → 另存，不覆盖
    snap2 = json.loads((PANEL.parent/"results"/snap["name"]).read_text(encoding="utf-8"))
    k = list(snap2["spectra"])[0]
    snap2["spectra"][k]["zre"] = [0.0]*len(snap2["spectra"][k]["zre"])
    snap2["spectra"][k]["data_hash"] = "TAMPERED"
    st, r = rj("/api/session/load", data={"content":snap2,"mode":"merge"})
    st2, sp2 = rj("/api/spectra")
    rows = {s["id"]: s for s in sp2.get("spectra", [])}
    orig_intact = rows.get(k, {}).get("data_hash") != "TAMPERED"
    saved_as = [i for i in rows if i.startswith(k+"_")]
    out.append(f"T10: 响应 ok={r.get('ok')} conflicts={r.get('conflicts')} 新谱={saved_as}")
    out.append(f"     原谱未被覆盖={orig_intact}；篡改版另存={bool(saved_as)}")
finally:
    try: srv.kill()
    except Exception: pass
(COPY/"tests_review"/"t0910_e2e.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")
