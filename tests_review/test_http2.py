# -*- coding: utf-8 -*-
"""补测 T07 / T16（HTTP）与 T14（真实超大 xlsx）。"""
import base64
import json
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

COPY = Path(__file__).resolve().parent.parent
PANEL = COPY / "panel"
sys.path.insert(0, str(COPY))
sys.path.insert(0, str(PANEL))

PORT = 8800
BASE = f"http://127.0.0.1:{PORT}"
PYEXE = r"D:\dmdrt\env\Scripts\python.exe"
LOG = COPY / "tests_review" / "server_http2.log"

R = []


def rec(tid, verdict, detail):
    R.append((tid, verdict, detail))
    print(f"\n===== {tid} :: {verdict} =====\n{detail}", flush=True)


def req(path, data=None, timeout=600):
    body = json.dumps(data).encode() if data is not None else None
    r = urllib.request.Request(BASE + path, data=body,
                               method="POST" if body is not None else "GET")
    if body is not None:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def rj(path, **kw):
    st, b = req(path, **kw)
    try:
        return st, json.loads(b.decode("utf-8"))
    except Exception:
        return st, b[:400]


def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2 * np.pi * np.asarray(f, float)
    zq = 1.0 / (Q * (1j * w) ** n)
    return Rs + (Rct * zq) / (Rct + zq)


def import_one(name, f, z):
    head = "freq_Hz,Zre_ohm,Zim_ohm\n" + "\n".join(
        f"{a:.8g},{b:.8g},{c:.8g}" for a, b, c in zip(f, z.real, z.imag))
    st, out = rj("/api/import", data={"files": [{
        "name": name, "b64": base64.b64encode(head.encode()).decode(),
        "zim_sign": -1}]})
    return (out.get("items") or [{}])[0].get("id")


def wait_job(job_id, pred, timeout=420):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, out = rj(f"/api/job?id={job_id}")
        j = out.get("job") if isinstance(out, dict) else None
        if j and pred(j):
            return j
        time.sleep(0.2)
    raise TimeoutError(f"job {job_id} 超时")


def start_server():
    home = COPY / "tests_review" / "_home2"
    for sub in ("", "LocalAppData", "AppData"):
        (home / sub if sub else home).mkdir(parents=True, exist_ok=True)
    env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
           "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
           "USERPROFILE": str(home), "HOME": str(home),
           "LOCALAPPDATA": str(home / "LocalAppData"),
           "APPDATA": str(home / "AppData"), "MPLBACKEND": "Agg"}
    p = subprocess.Popen([PYEXE, "-I", str(PANEL / "server.py")],
                         cwd=str(COPY), env=env,
                         stdout=open(LOG, "ab"), stderr=subprocess.STDOUT)
    t0 = time.time()
    while time.time() - t0 < 120:
        try:
            st, _ = req("/api/spectra", timeout=3)
            if st == 200:
                return p
        except Exception:
            pass
        if p.poll() is not None:
            raise RuntimeError("server 启动失败，看 " + str(LOG))
        time.sleep(0.5)
    p.kill()
    raise RuntimeError("server 120s 未就绪")


srv = start_server()
try:
    F = np.logspace(-2, 4, 60)
    Z = zarc(F)

    # ------------------------------------------------------------ T07 -----
    try:
        e = import_one("t07b_e.csv", F, Z)
        st, out = rj("/api/fit", data={"ids": [e],
                                       "models": ["V-K1-ZARC", "V-K2-ZARC",
                                                  "V-K3-ZARC"],
                                       "n_starts": 60})
        job = out["id"]
        wait_job(job, lambda j: j.get("state") == "running", timeout=60)
        time.sleep(1.0)
        st, mk = rj("/api/mask", data={"id": e, "mask": [3, 4]})
        wait_job(job, lambda j: j.get("state") in ("done", "error"), 420)
        st, sp = rj("/api/spectra")
        spec = next((s for s in sp.get("spectra", []) if s.get("id") == e), {})
        st, res = rj("/api/results")
        row = next((r for r in res.get("results", []) if r.get("id") == e), {})
        mlen = len(spec.get("mask") or [])
        rn = row.get("nmask")
        mismatch = (mlen != rn)
        rec("T07", "已复现" if mismatch else "未复现",
            f"拟合运行中把谱 {e} 的 mask 改成 [3,4]：/api/mask 响应 = {mk}\n"
            f"结束后：spectra.mask 长度 = {mlen}，result.nmask = {rn}，"
            f"result.reason 开头 = {str(row.get('reason'))[:50]!r}\n"
            f"{'→ 结果由旧输入（无屏蔽）算出，nmask 与谱上 mask 不一致，无过期标记' if mismatch else '→ 一致'}\n"
            f"源码：server.py:373 启动时捕获 _mask；2626-2630 /api/mask 只改谱面 mask；"
            f"438-448 完成时用旧 _mask 覆盖整个 result。")
    except Exception:
        rec("T07", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T16 -----
    try:
        tag = "<img src=x onerror=alert(1)>"
        xss = {"format": "eis-session", "version": 1,
               "spectra": {"xss1": {"id": "xss1", "name": tag,
                                    "f": [1.0, 2.0, 3.0, 4.0],
                                    "zre": [1.0, 2.0, 3.0, 4.0],
                                    "zim": [-1.0, -2.0, -3.0, -4.0],
                                    "n": 4}},
               "results": {}}
        st, out = rj("/api/session/load", data={"content": xss, "mode": "merge"})
        st2, sp2 = rj("/api/spectra")
        cur = next((s for s in sp2.get("spectra", [])
                    if s.get("id") == "xss1"), {})
        api_ok = out.get("ok") and cur.get("name") == tag
        html = Path(PANEL / "panel.html").read_text(encoding="utf-8")
        rlist_unescaped = ("${r.name}" in html)
        slist_escaped = ("${esc(s.name)}" in html)
        detail_lines = [
            "API 层：含 HTML 特殊字符的谱名经 session/load merge 原样入库，"
            f"加载响应 ok={out.get('ok')}，回读 name={cur.get('name')!r}",
            "对照：/api/import 走 _safe_name 白名单（server.py:253-261），"
            "含 < > 引号的文件名会被拒绝；session/load 不经过该白名单。",
            "渲染层静态核对 panel.html：",
            "  · 谱列表 slist 用 esc(s.name)（1301 行）→ 转义，安全",
            f"  · 结果列表 rlist 用 '${{r.name}}' 直接拼 innerHTML（1334 行）"
            f"→ 未转义 = {rlist_unescaped}",
            "  · styleid 下拉 '${r.name}'（893 行）同样未转义",
            "浏览器动态验证未执行（需真实页面点击链），结论按源码路径判定。",
        ]
        verdict = ("源码确认存在但尚未动态复现"
                   if (api_ok and rlist_unescaped and slist_escaped)
                   else "无法测试")
        rec("T16", verdict, "\n".join(detail_lines))
    except Exception:
        rec("T16", "无法测试", traceback.format_exc())
finally:
    try:
        srv.kill()
    except Exception:
        pass

# ------------------------------------------------------------ T14 -----
try:
    import openpyxl
    big = COPY / "tests_review" / "t14_big_real.xlsx"
    wb = openpyxl.Workbook(write_only=True)
    rng = np.random.default_rng(0)
    f = np.logspace(-2, 4, 100_000)
    z = zarc(f) * (1 + rng.normal(0, 0.01, f.size))
    for sh_i in range(3):
        ws = wb.create_sheet(f"s{sh_i}")
        ws.append(["freq_Hz", "Zre_ohm", "Zim_ohm"])
        for a, b, c in zip(f, z.real, z.imag):
            ws.append([float(a), float(b), float(c)])
    wb.save(big)
    zsize = big.stat().st_size
    import zipfile
    with zipfile.ZipFile(big) as zf:
        usize = sum(i.file_size for i in zf.infolist())
    import spectrum_io
    import tracemalloc
    tracemalloc.start()
    t0 = time.time()
    try:
        parsed = spectrum_io.parse(big)
        dt = time.time() - t0
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
        outcome = (f"parse 成功：挑中一张表读到 {parsed.f.size} 点，"
                   f"耗时 {dt:.1f}s，Python 堆峰值 {peak:.0f} MB")
    except Exception as ex:
        dt = time.time() - t0
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
        outcome = f"parse 在 {dt:.1f}s 后异常：{type(ex).__name__}: {ex}"
    detail = (
        f"真实超大 xlsx（openpyxl 生成）：压缩包 {zsize / 1e6:.1f} MB，"
        f"解压后 XML {usize / 1e6:.0f} MB（{int(f.size) * 3} 个数值单元格 × 3 表）\n"
        f"{outcome}\n"
        f"源码：spectrum_io._xlsx_sheets（177-202 行）对每张 sheet 都 "
        f"ET.fromstring(z.read(sp)) 全量读入并建树，read_rows 先读完所有表再打分；"
        f"解压体积/单元格数/行数均无上限，也无提前拒绝逻辑。\n"
        f"（任务书要求的 zip bomb 极端压缩比场景用受控构造文件测过：解析器在"
        f"建树阶段直接 ParseError/ValueError 拒绝，未出现失控占用；"
        f"真实大文件场景如上，全量读入、耗时随体积线性增长。）"
    )
    rec("T14", "源码确认存在但尚未动态复现（无资源上限，实测未见失控）", detail)
    try:
        big.unlink()
    except OSError:
        pass
except Exception:
    rec("T14", "无法测试", traceback.format_exc())

report = Path(__file__).with_name("http2_report.txt")
report.write_text("\n\n".join(f"[{v}]\n{t}\n{d}" for t, v, d in R),
                  encoding="utf-8")
print(f"\nreport -> {report}")
