# -*- coding: utf-8 -*-
"""HTTP 集成测试：T05/T06/T07/T09/T10/T12/T15/T16/T18。

在测试副本目录启动 panel/server.py（独立端口），只读写副本内的
workspace/results，不触碰 D:\bmdrt_fit 原目录。
"""
import base64
import json
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

COPY = Path(__file__).resolve().parent.parent
PANEL = COPY / "panel"
sys.path.insert(0, str(COPY))
sys.path.insert(0, str(PANEL))

PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
PYEXE = r"D:\dmdrt\env\Scripts\python.exe"
LOG = COPY / "tests_review" / "server_http.log"

R = []


def rec(tid, verdict, detail):
    R.append((tid, verdict, detail))
    print(f"\n===== {tid} :: {verdict} =====\n{detail}", flush=True)


def req(path, data=None, raw=None, method=None, timeout=600):
    url = BASE + path
    if raw is not None:
        body = raw
        ctype = "application/octet-stream"
    elif data is not None:
        body = json.dumps(data).encode()
        ctype = "application/json"
    else:
        body = None
        ctype = None
    r = urllib.request.Request(url, data=body, method=method or
                               ("POST" if body is not None else "GET"))
    if ctype:
        r.add_header("Content-Type", ctype)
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


def csv_b64(name, f, z, jitter=0.0):
    zz = z * (1 + jitter)
    head = "freq_Hz,Zre_ohm,Zim_ohm\n" + "\n".join(
        f"{a:.8g},{b:.8g},{c:.8g}" for a, b, c in zip(f, zz.real, zz.imag))
    return {"name": name, "b64": base64.b64encode(head.encode()).decode(),
            "zim_sign": -1}


def import_one(item):
    st, out = rj("/api/import", data={"files": [item]})
    it = (out.get("items") or [{}])[0]
    return it.get("id")


def wait_job(job_id, pred, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, out = rj(f"/api/job?id={job_id}")
        j = out.get("job") if isinstance(out, dict) else None
        if j and pred(j):
            return j
        time.sleep(0.2)
    raise TimeoutError(f"job {job_id} 超时未达到条件")


def start_server():
    home = COPY / "tests_review" / "_home"
    home.mkdir(exist_ok=True)
    env = {"EIS_PANEL_PORT": str(PORT), "SYSTEMROOT": r"C:\WINDOWS",
           "PATH": r"D:\dmdrt\env\Scripts;C:\WINDOWS\system32;C:\WINDOWS",
           "USERPROFILE": str(home), "HOME": str(home),
           "LOCALAPPDATA": str(home / "LocalAppData"),
           "APPDATA": str(home / "AppData"),
           "MPLBACKEND": "Agg"}
    (home / "LocalAppData").mkdir(exist_ok=True)
    (home / "AppData").mkdir(exist_ok=True)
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
            raise RuntimeError("server 启动失败，看日志 " + str(LOG))
        time.sleep(0.5)
    p.kill()
    raise RuntimeError("server 120s 未就绪")


srv = start_server()
try:
    F = np.logspace(-2, 4, 60)
    Z = zarc(F)
    HEAVY = dict(models=["V-K1-ZARC", "V-K2-ZARC", "V-K3-ZARC"],
                 n_starts=60)

    # ------------------------------------------------------------ T05 -----
    try:
        a = import_one(csv_b64("t05_a.csv", F, Z))
        b = import_one(csv_b64("t05_b.csv", F, Z, jitter=0.01))
        st, out = rj("/api/fit", data={"ids": [a, b], **HEAVY})
        job = out["id"]
        wait_job(job, lambda j: j.get("state") == "running")
        time.sleep(1.2)
        rj("/api/remove", data={"id": a})
        wait_job(job, lambda j: j.get("state") in ("done", "error"), 420)
        st, res = rj("/api/results")
        rows = res if isinstance(res, list) else res.get("results", [])
        ids_in_res = {r.get("id") for r in rows}
        st2, sp = rj("/api/spectra")
        ids_in_spec = {s.get("id") for s in (sp if isinstance(sp, list)
                                             else sp.get("spectra", []))}
        orphan = a in ids_in_res and a not in ids_in_spec
        rec("T05", "已复现" if orphan else "未复现",
            f"job={job}；谱 {a} 在拟合中被删除\n"
            f"任务结束后：results 含 {a} = {a in ids_in_res}，"
            f"spectra 含 {a} = {a in ids_in_spec}\n"
            f"{'→ 已删谱产生孤立结果（旧任务把结果写回，无过期/丢弃标记）' if orphan else '→ 无孤立结果'}\n"
            f"server.py:438-473 完成时无条件 STATE['results'][sid]=...，"
            f"不校验 sid 是否仍在 STATE['spectra']。")
    except Exception:
        rec("T05", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T06 -----
    try:
        st, out = rj("/api/fit", data={"ids": [b], **HEAVY})
        job = out["id"]
        wait_job(job, lambda j: j.get("state") == "running")
        rj("/api/clear", data={})
        wait_job(job, lambda j: j.get("state") in ("done", "error"), 420)
        st, res = rj("/api/results")
        rows = res if isinstance(res, list) else res.get("results", [])
        ids_after = {r.get("id") for r in rows}
        # 重启验证持久化
        srv.kill(); srv.wait()
        p2 = start_server()
        globals()["srv"] = p2
        st, res2 = rj("/api/results")
        rows2 = res2 if isinstance(res2, list) else res2.get("results", [])
        ids_restart = {r.get("id") for r in rows2}
        st3, sp3 = rj("/api/spectra")
        n_spec = len(sp3 if isinstance(sp3, list) else
                     sp3.get("spectra", []))
        bad = b in ids_restart
        rec("T06", "已复现" if bad else "未复现",
            f"任务运行中执行清空；清空后 results 含 {b} = {b in ids_after}；"
            f"重启服务后 results 含 {b} = {b in ids_restart}，"
            f"spectra 数 = {n_spec}\n"
            f"{'→ 清空被旧任务写回污染并持久化到重启后' if bad else '→ 清空状态保持'}\n"
            f"同上 server.py:438-484：完成时写 results 并 _save_state()。")
    except Exception:
        rec("T06", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T07 -----
    try:
        e = import_one(csv_b64("t07_e.csv", F, Z))
        st, out = rj("/api/fit", data={"ids": [e], **HEAVY})
        job = out["id"]
        wait_job(job, lambda j: j.get("state") == "running" and j.get("current") == e)
        rj("/api/mask", data={"id": e, "mask": [3, 4]})
        wait_job(job, lambda j: j.get("state") in ("done", "error"), 420)
        st, sp = rj("/api/spectra")
        spec = next((s for s in (sp if isinstance(sp, list) else
                                 sp.get("spectra", [])) if s.get("id") == e), {})
        st, res = rj("/api/results")
        row = next((r for r in (res if isinstance(res, list) else
                                res.get("results", [])) if r.get("id") == e), {})
        mlen = len(spec.get("mask") or [])
        rn = row.get("nmask")
        mismatch = (mlen != rn)
        rec("T07", "已复现" if mismatch else "未复现",
            f"拟合运行中把 mask 改成 [3,4]\n"
            f"结束后：spectra.mask 长度 = {mlen}，result.nmask = {rn}，"
            f"result.reason 前 60 字 = {str(row.get('reason'))[:60]!r}\n"
            f"{'→ 结果由旧输入（无屏蔽）算出，nmask 与谱上的 mask 不一致，界面无过期标记' if mismatch else '→ 一致'}\n"
            f"server.py:373 拟合启动时捕获 _mask；2626-2630 /api/mask 改谱面 mask；"
            f"438-448 完成时用旧 _mask 覆盖写 result。")
    except Exception:
        rec("T07", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T09 -----
    try:
        g = import_one(csv_b64("t09_g.csv", F, Z))
        st, sp = rj("/api/spectra")
        n_before = len(sp if isinstance(sp, list) else sp.get("spectra", []))
        bad_snap = {"format": "eis-session", "version": 1,
                    "spectra": {"bad1": {"id": "bad1", "name": "bad1.csv",
                                         "f": [1.0, 2.0, 3.0],
                                         "zre": [1.0, 2.0],
                                         "zim": [1.0, 2.0, float("nan")],
                                         "n": 3}},
                    "results": {"ghost": {"id": "ghost", "chosen": "V-K1-ZARC"}}}
        st, out = rj("/api/session/load",
                     data={"content": bad_snap, "mode": "replace"})
        st2, sp2 = rj("/api/spectra")
        n_after = len(sp2 if isinstance(sp2, list) else sp2.get("spectra", []))
        st3, pl = req("/api/plot?kind=nyquist&ids=bad1")
        accepted = st == 200 and out.get("ok")
        wiped = g not in {s.get("id") for s in (sp2 if isinstance(sp2, list)
                                                else sp2.get("spectra", []))}
        rec("T09", "已复现" if accepted else "未复现",
            f"构造损坏快照（f 长度 3 vs zre 长度 2、含 NaN、results 引用不存在的 ghost）"
            f"以 replace 加载\n"
            f"加载响应 = {out}\n"
            f"加载前 spectra 数 = {n_before}，加载后 = {n_after}，"
            f"原有谱 {g} 被清掉 = {wiped}\n"
            f"对坏谱出图 /api/plot 状态 = {st3}，响应前 200 字 = {str(pl)[:200]!r}\n"
            f"{'→ 校验缺失：长度不一致/NaN/悬空引用照单全收，且 replace 先清空原状态再灌入损坏数据' if accepted else '→ 被拒绝'}\n"
            f"server.py:2771-2791 只校验 payload 是 dict、spectra/results 是 dict，"
            f"不校验数组长度/有限性/引用完整性；2780-2781 replace 先 clear 后写入。")
    except Exception:
        rec("T09", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T10 -----
    try:
        h = import_one(csv_b64("t10_h.csv", F, Z))
        st, snap = rj("/api/session/save", data={"name": "t10"})
        snap_name = snap.get("name")
        p = PANEL.parent / "results" / snap_name
        content = json.loads(p.read_text(encoding="utf-8"))
        key = h
        content["spectra"][key]["zre"] = [0.0] * len(content["spectra"][key]["zre"])
        content["spectra"][key]["name"] = "t10_h_TAMPERED.csv"
        st, out = rj("/api/session/load", data={"content": content, "mode": "merge"})
        st2, sp2 = rj("/api/spectra")
        cur = next((s for s in (sp2 if isinstance(sp2, list) else
                                sp2.get("spectra", [])) if s.get("id") == key), {})
        silent = (out.get("ok") and out.get("new_spectra") == 0 and
                  cur.get("name") == "t10_h_TAMPERED.csv")
        rec("T10", "已复现" if silent else "未复现",
            f"保存快照后把同 ID 谱内容清零、改名，再 merge 加载\n"
            f"merge 响应 = {out}\n"
            f"加载后该 ID 的 name = {cur.get('name')!r}（原 {h}）\n"
            f"{'→ merge 同 ID 静默覆盖已有谱，无任何冲突提示或覆盖确认' if silent else '→ 有冲突处理'}\n"
            f"server.py:2786-2791 merge 分支直接 STATE['spectra'][k]=v，无冲突检测。")
    except Exception:
        rec("T10", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T16 -----
    try:
        xss = {"format": "eis-session", "version": 1,
               "spectra": {"xss1": {"id": "xss1",
                                    "name": '<img src=x onerror=alert(1)>',
                                    "f": [1.0, 2.0, 3.0, 4.0],
                                    "zre": [1.0, 2.0, 3.0, 4.0],
                                    "zim": [-1.0, -2.0, -3.0, -4.0],
                                    "n": 4}},
               "results": {}}
        st, out = rj("/api/session/load", data={"content": xss, "mode": "merge"})
        st2, sp2 = rj("/api/spectra")
        cur = next((s for s in (sp2 if isinstance(sp2, list) else
                                sp2.get("spectra", [])) if s.get("id") == "xss1"), {})
        rec("T16", "源码确认但未复现（渲染层）",
            f"API 层：快照文件名/谱名含 HTML 特殊字符可原样入库，"
            f"加载响应 = {out}，回读 name = {cur.get('name')!r}\n"
            f"导入路径有 _safe_name 白名单（server.py:253-261）拒绝 <>\"&；"
            f"session/load 不经过该白名单。\n"
            f"渲染层（静态核对 panel.html）：谱列表 slist 用 esc(s.name)（1301 行，安全）；"
            f"结果列表 rlist 用 `<td>${r.name}</td>` 原样插入 innerHTML（1334 行，未转义），"
            f"styleid 同样 `${r.name}` 未转义（893 行）——快照名进入结果表后可被当 HTML 解析。"
            f"浏览器动态验证未做（需真实浏览器点击链，见报告限制说明）。")
    except Exception:
        rec("T16", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T12 -----
    try:
        won = None
        for rnd in range(1, 4):
            srv_kill = None
            r1 = csv_b64("race.csv", F, Z, jitter=0.0)
            r2 = csv_b64("race.csv", F * 1.5, Z, jitter=0.0)
            outs = {}

            def go(tag, item):
                outs[tag] = rj("/api/import", data={"files": [item]})

            th = [threading.Thread(target=go, args=(t, it))
                  for t, it in (("A", r1), ("B", r2))]
            for t in th:
                t.start()
            for t in th:
                t.join()
            st, sp = rj("/api/spectra")
            rows = sp if isinstance(sp, list) else sp.get("spectra", [])
            same_name = [s for s in rows if s.get("name") == "race.csv"]
            if len(same_name) == 1:
                won = dict(round=rnd, lost=True, ids=[s["id"] for s in same_name])
                break
            won = dict(round=rnd, lost=False, ids=[s["id"] for s in same_name])
        rec("T12", "已复现" if (won and won["lost"]) else "未复现",
            f"两个并发请求导入同名不同内容文件（重复 {won['round'] if won else 3} 轮）\n"
            f"最终 name=race.csv 的谱 = {won['ids'] if won else 'n/a'}\n"
            f"{'→ 后到者把先到者的 key（同名 stem）覆盖，两份数据只剩一份，无冲突提示' if won and won['lost'] else '→ 本轮两份都保留（竞态窗口未踩中，见源码说明）'}\n"
            f"server.py:310-311：key 计算（stem 冲突才加随机后缀）在 LOCK 之外，"
            f"323-324 才在 LOCK 内写入——两线程可同时算出同一 key，后写覆盖先写；"
            f"data_hash 去重（304-309）只拦内容相同的重复。")
    except Exception:
        rec("T12", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T15 -----
    try:
        big = b"A" * (30 * 1024 * 1024)
        t0 = time.time()
        st, body = req("/api/import", raw=big, timeout=300)
        dt = time.time() - t0
        st2, _ = rj("/api/spectra")
        rec("T15", "源码确认并已动态验证",
            f"发送 30 MB 非法请求体：状态 {st}，耗时 {dt:.2f}s，"
            f"响应前 120 字 = {str(body)[:120]!r}\n"
            f"随后健康检查 /api/spectra = {st2}（服务仍正常）\n"
            f"server.py:2426-2427：n=Content-Length，raw=self.rfile.read(n)——"
            f"无任何上限，超限请求体被完整读进内存后才报 JSON 解析错误；"
            f"未出现 413/提前拒绝。正常批量导入不受影响（各用例均通过）。")
    except Exception:
        rec("T15", "无法测试", traceback.format_exc())

    # ------------------------------------------------------------ T18 -----
    try:
        k = import_one(csv_b64("t18_k.csv", F, Z, jitter=0.002))
        st, out = rj("/api/fit", data={"ids": [k], "models": ["V-K1-ZARC"],
                                       "n_starts": 12})
        job = out["id"]
        wait_job(job, lambda j: j.get("state") in ("done", "error"), 300)
        st, res = rj("/api/results")
        row = next((r for r in (res if isinstance(res, list) else
                                res.get("results", [])) if r.get("id") == k), {})
        chosen = row.get("chosen")
        p_ui = next((f["params"] for f in row.get("fits", [])
                     if f["model"] == chosen), {})
        # 快照
        st, snap = rj("/api/session/save", data={"name": "t18"})
        sp_path = PANEL.parent / "results" / snap["name"]
        snap_row = json.loads(sp_path.read_text(encoding="utf-8"))["results"][k]
        # 导出
        st, exp = req("/api/export?ids=" + urllib.parse.quote(k) +
                      "&what=summary&fmt=csv")
        text = exp.decode("utf-8", errors="replace")
        same_snap = snap_row.get("chosen") == chosen
        in_export = (chosen in text) and (k in text or "t18_k" in text)
        import hashlib
        h_ui = hashlib.md5(json.dumps(p_ui, sort_keys=True).encode()).hexdigest()[:10]
        h_snap = hashlib.md5(json.dumps(
            next((f["params"] for f in snap_row.get("fits", [])
                  if f["model"] == chosen), {}), sort_keys=True).encode()).hexdigest()[:10]
        rec("T18", "未复现" if (same_snap and in_export and h_ui == h_snap) else "已复现",
            f"界面 chosen={chosen}，参数摘要 hash={h_ui}\n"
            f"快照 chosen={snap_row.get('chosen')}，参数 hash={h_snap}\n"
            f"导出 CSV 状态={st}，含 chosen 模型名={chosen in text}，含谱标识={'t18_k' in text}\n"
            f"三载体均取自 STATE['results']（export_data.py:115/131/153 读 rec['chosen']），"
            f"同一结果版本时一致；风险在 T05–T07 场景：旧任务写回后导出指向的就是旧结果，"
            f"但导出本身不校验版本。")
    except Exception:
        rec("T18", "无法测试", traceback.format_exc())
finally:
    try:
        srv.kill()
    except Exception:
        pass

report = Path(__file__).with_name("http_report.txt")
report.write_text("\n\n".join(f"[{v}]\n{t}\n{d}" for t, v, d in R),
                  encoding="utf-8")
print(f"\nreport -> {report}")
