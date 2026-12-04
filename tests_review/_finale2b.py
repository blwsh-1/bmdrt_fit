import base64, json, subprocess, sys, time, urllib.request, urllib.error, urllib.parse as up
from pathlib import Path
COPY = Path(r"D:\bmdrt_fit_test"); PANEL = COPY / "panel"
PORT = 8804; BASE = f"http://127.0.0.1:{PORT}"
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
home = COPY / "tests_review" / "_home6"
for sub in ("","LocalAppData","AppData"): (home/sub if sub else home).mkdir(parents=True, exist_ok=True)
env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
       "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
       "USERPROFILE": str(home), "HOME": str(home),
       "LOCALAPPDATA": str(home/"LocalAppData"), "APPDATA": str(home/"AppData"), "MPLBACKEND":"Agg"}
srv = subprocess.Popen([PYEXE,"-I",str(PANEL/"server.py")], cwd=str(COPY), env=env,
                       stdout=open(COPY/"tests_review"/"server_http6.log","ab"), stderr=subprocess.STDOUT)
out=[]
try:
    t0=time.time()
    while time.time()-t0<120:
        try:
            st,_=req("/api/spectra",timeout=3)
            if st==200: break
        except Exception: pass
        time.sleep(0.5)
    fpx = sorted(Path(r"D:\bmdrt_fit\EISmeasurements").glob("*.xlsx"))[0]
    st, o = rj("/api/import", data={"files":[{"name":fpx.name,
        "b64":base64.b64encode(fpx.read_bytes()).decode(),"zim_sign":"auto"}]})
    sid = (o.get("items") or [{}])[0].get("id")
    st, o = rj("/api/fit", data={"ids":[sid],"models":["V-K1-ZARC","V-K2-ZARC"],"n_starts":24})
    job = o["id"]
    t0=time.time()
    while time.time()-t0<600:
        st, jj = rj(f"/api/job?id={job}")
        if jj.get("job",{}).get("state") in ("done","error"): break
        time.sleep(0.4)
    # 导出：看响应头与内容
    st, exp = req(f"/api/export?ids={up.quote(sid)}&what=summary,params&fmt=csv")
    txt = exp.decode("utf-8","replace")
    out.append(f"导出 {st} 前600字:\n{txt[:600]}")
    # 出图：看404响应体
    st2, pb = req(f"/api/plot?kind=nyquist&ids={up.quote(sid)}")
    out.append(f"出图 {st2} 响应前200: {pb[:200]!r}")
finally:
    try: srv.kill()
    except Exception: pass
(COPY/"tests_review"/"final_e2e2.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")
