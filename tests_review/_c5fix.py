import base64, json, subprocess, sys, threading, time, urllib.request, urllib.error
from pathlib import Path
import numpy as np
COPY = Path(r"D:\bmdrt_fit_test"); PANEL = COPY / "panel"
PORT = 8801; BASE = f"http://127.0.0.1:{PORT}"
PYEXE = r"D:\dmdrt\env\Scripts\python.exe"
def req(path, data=None, timeout=600):
    body = json.dumps(data).encode() if data is not None else None
    r = urllib.request.Request(BASE+path, data=body, method="POST" if body is not None else "GET")
    if body is not None: r.add_header("Content-Type","application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp: return resp.status, resp.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
def rj(p, **kw):
    st, b = req(p, **kw)
    try: return st, json.loads(b.decode("utf-8"))
    except Exception: return st, b[:300]
def zarc(f):
    w = 2*np.pi*np.asarray(f,float); zq = 1.0/(1e-4*(1j*w)**0.9)
    return 10.0 + (50.0*zq)/(50.0+zq)
def imp(name, f, z):
    head = "freq_Hz,Zre,Zim\n" + "\n".join(f"{a:.8g},{b:.8g},{c:.8g}" for a,b,c in zip(f,z.real,z.imag))
    st, out = rj("/api/import", data={"files":[{"name":name,"b64":base64.b64encode(head.encode()).decode(),"zim_sign":-1}]})
    return (out.get("items") or [{}])[0].get("id")
def wait(job, pred, timeout=420):
    t0=time.time()
    while time.time()-t0<timeout:
        st, o = rj(f"/api/job?id={job}")
        j = o.get("job") if isinstance(o,dict) else None
        if j and pred(j): return j
        time.sleep(0.2)
    raise TimeoutError(job)
home = COPY / "tests_review" / "_home3"
for sub in ("","LocalAppData","AppData"): (home/sub if sub else home).mkdir(parents=True, exist_ok=True)
env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
       "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
       "USERPROFILE": str(home), "HOME": str(home),
       "LOCALAPPDATA": str(home/"LocalAppData"), "APPDATA": str(home/"AppData"), "MPLBACKEND":"Agg"}
srv = subprocess.Popen([PYEXE,"-I",str(PANEL/"server.py")], cwd=str(COPY), env=env,
                       stdout=open(COPY/"tests_review"/"server_http3.log","ab"), stderr=subprocess.STDOUT)
out=[]
try:
    t0=time.time()
    while time.time()-t0<120:
        try:
            st,_ = req("/api/spectra", timeout=3)
            if st==200: break
        except Exception: pass
        time.sleep(0.5)
    F = np.logspace(-2,4,60); Z = zarc(F)
    a = imp("c5_a.csv", F, Z); b = imp("c5_b.csv", F, Z*1.01)
    # T05: 拟合中删除 a
    st, o = rj("/api/fit", data={"ids":[a,b],"models":["V-K1-ZARC","V-K2-ZARC"],"n_starts":80})
    job = o["id"]
    wait(job, lambda j: j.get("state")=="running")
    time.sleep(1.0)
    rj("/api/remove", data={"id": a})
    j = wait(job, lambda j: j.get("state") in ("done","error"))
    st, res = rj("/api/results")
    ids_res = {r.get("id"): r for r in res.get("results", [])}
    out.append(f"T05: 删除的谱 a={a} 在 results 中 = {a in ids_res}")
    out.append(f"     job errors 含丢弃说明 = {[e for e in j.get('errors',[]) if '丢弃' in e]}")
    st, sp = rj("/api/spectra")
    out.append(f"     spectra 含 a = {any(s.get('id')==a for s in sp.get('spectra',[]))}")
    # T07: 拟合 b 运行中改 mask
    st, o = rj("/api/fit", data={"ids":[b],"models":["V-K1-ZARC","V-K2-ZARC","V-K3-ZARC"],"n_starts":80})
    job2 = o["id"]
    wait(job2, lambda j: j.get("state")=="running")
    st, mk = rj("/api/mask", data={"id": b, "mask": [3,4]})
    j2 = wait(job2, lambda j: j.get("state") in ("done","error"))
    st, res = rj("/api/results")
    rowb = {r.get("id"): r for r in res.get("results", [])}.get(b, {})
    out.append(f"T07: b 的结果 stale = {rowb.get('stale')!r}")
    out.append(f"     nmask={rowb.get('nmask')} stale_mask={rowb.get('stale_mask')}")
    # 重启验证持久化（T06）
    srv.kill(); srv.wait()
    srv = subprocess.Popen([PYEXE,"-I",str(PANEL/"server.py")], cwd=str(COPY), env=env,
                           stdout=open(COPY/"tests_review"/"server_http3.log","ab"), stderr=subprocess.STDOUT)
    t0=time.time()
    while time.time()-t0<120:
        try:
            st,_ = req("/api/spectra", timeout=3)
            if st==200: break
        except Exception: pass
        time.sleep(0.5)
    st, res = rj("/api/results")
    ids2 = {r.get("id"): r for r in res.get("results", [])}
    out.append(f"T06/重启: a 仍在 results = {a in ids2}；b 的 stale 保留 = {ids2.get(b,{}).get('stale')!r}")
finally:
    try: srv.kill()
    except Exception: pass
(COPY/"tests_review"/"c5_fix.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")
