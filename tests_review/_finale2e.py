import base64, json, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path
COPY = Path(r"D:\bmdrt_fit_test"); PANEL = COPY / "panel"
PORT = 8803; BASE = f"http://127.0.0.1:{PORT}"
PYEXE = r"D:\dmdrt\env\Scripts\python.exe"
def req(path, data=None, raw=None, timeout=600):
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    r = urllib.request.Request(BASE+path, data=body, method="POST" if body is not None else "GET")
    if body is not None: r.add_header("Content-Type","application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp: return resp.status, resp.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
def rj(p, **kw):
    st, b = req(p, **kw)
    try: return st, json.loads(b.decode("utf-8"))
    except Exception: return st, b[:200]
home = COPY / "tests_review" / "_home5"
for sub in ("","LocalAppData","AppData"): (home/sub if sub else home).mkdir(parents=True, exist_ok=True)
env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
       "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
       "USERPROFILE": str(home), "HOME": str(home),
       "LOCALAPPDATA": str(home/"LocalAppData"), "APPDATA": str(home/"AppData"), "MPLBACKEND":"Agg"}
srv = subprocess.Popen([PYEXE,"-I",str(PANEL/"server.py")], cwd=str(COPY), env=env,
                       stdout=open(COPY/"tests_review"/"server_http5.log","ab"), stderr=subprocess.STDOUT)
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
    out.append(f"导入: ok={o.get('ok')} id={sid} n={(o.get('items') or [{}])[0].get('n')}")
    # LS 拟合（真实数据）
    st, o = rj("/api/fit", data={"ids":[sid],"models":["V-K1-ZARC","V-K2-ZARC"],"n_starts":24})
    job = o["id"]
    t0=time.time()
    while time.time()-t0<600:
        st, jj = rj(f"/api/job?id={job}")
        if jj.get("job",{}).get("state") in ("done","error"): break
        time.sleep(0.4)
    out.append(f"拟合 job: {jj.get('job',{}).get('state')} errors={jj.get('job',{}).get('errors')}")
    st, res = rj("/api/results")
    row = {r["id"]: r for r in res.get("results", [])}[sid]
    ch = row["chosen"]; frow = next(f for f in row["fits"] if f["model"]==ch)
    out.append(f"chosen={ch} rmse={frow['rmse']} rwp={frow['rwp']} opt={frow.get('opt',{}).get('converged')} stale={row.get('stale')}")
    out.append(f"params={ {k:v for k,v in frow['params'].items() if isinstance(v,(int,float))} }")
    out.append(f"reason={row['reason'][:110]!r}")
    # 候选接口
    import urllib.parse as up
    st, cd = rj(f"/api/candidates?id={up.quote(sid)}")
    out.append(f"候选: {st} rows={len(cd.get('rows', []))} 首行 verdict={cd.get('rows',[{}])[0].get('verdict')!r}")
    # 导出
    st, exp = req(f"/api/export?ids={up.quote(sid)}&what=summary,params&fmt=csv")
    txt = exp.decode("utf-8", "replace")
    out.append(f"导出 CSV: {st} 含chosen={ch in txt} 含opt列={'opt_status' in txt} 含stale列={'stale' in txt}")
    # 快照 round-trip
    st, snap = rj("/api/session/save", data={"name":"e2e_final"})
    st2, ld = rj("/api/session/load", data={"name":snap["name"],"mode":"replace"})
    st3, sp3 = rj("/api/spectra")
    st4, res4 = rj("/api/results")
    out.append(f"快照: save={snap.get('name')} load={ld.get('ok')} conflicts={ld.get('conflicts')} 回读谱={len(sp3.get('spectra',[]))} 回读结果={len(res4.get('results',[]))}")
    # 出图可用性
    st5, _ = req(f"/api/plot?kind=nyquist&ids={up.quote(sid)}")
    out.append(f"出图 nyquist: {st5}")
finally:
    try: srv.kill()
    except Exception: pass
(COPY/"tests_review"/"final_e2e.txt").write_text("\n".join(map(str,out)), encoding="utf-8")
print("done")

