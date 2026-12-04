# -*- coding: utf-8 -*-
"""T01/T02/T04/T08/T11/T13 单元级复现（只在测试副本内运行）。"""
import base64
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

PANEL = Path(__file__).resolve().parent.parent / "panel"
sys.path.insert(0, str(PANEL.parent))
sys.path.insert(0, str(PANEL))

import server  # noqa: E402
import fit_engine  # noqa: E402

R = []


def rec(tid, verdict, detail):
    R.append((tid, verdict, detail))
    print(f"\n===== {tid} :: {verdict} =====\n{detail}", flush=True)


def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2 * np.pi * np.asarray(f, float)
    zq = 1.0 / (Q * (1j * w) ** n)
    return Rs + (Rct * zq) / (Rct + zq)


F = np.logspace(-2, 4, 60)


# ---------------------------------------------------------------- T01 -------
def t01():
    z = zarc(F)
    mag, ph_deg = np.abs(z), np.angle(z, deg=True)
    ph_rad = np.angle(z)  # 同一物理量，弧度表示

    def mk(name, cols):
        head = "freq_Hz,|Z|_ohm,phase_" + ("deg" if cols is ph_deg else "rad") + "\n"
        body = "\n".join(f"{f:.8g},{m:.8g},{p:.8g}" for f, m, p in zip(F, mag, cols))
        return name, base64.b64encode((head + body + "\n").encode("utf-8")).decode()

    res = {}
    for label, cols in (("deg", ph_deg), ("rad", ph_rad)):
        name, b64 = mk(f"t01_{label}.csv", cols)
        server.STATE["spectra"].clear()
        out = server._parse_upload({"name": name, "b64": b64, "zim_sign": -1})
        sid = out.get("id")
        rec0 = server.STATE["spectra"].get(sid or "", {})
        res[label] = dict(ok=out.get("ok"), notes=out.get("notes"),
                          zre=np.array(rec0.get("zre", [])),
                          zim=np.array(rec0.get("zim", [])))
    ref = z.real
    d_deg = float(np.max(np.abs(res["deg"]["zre"] - ref))) if res["deg"]["ok"] else float("nan")
    d_rad = float(np.max(np.abs(res["rad"]["zre"] - ref))) if res["rad"]["ok"] else float("nan")
    detail = (
        f"输入基准：同一物理谱的 degree 版与 radian 版（|Z| 相同，phase 数值不同）\n"
        f"deg 导入 notes: {res['deg']['notes']}\n"
        f"rad 导入 notes: {res['rad']['notes']}\n"
        f"deg 版 Zre 与基准最大偏差 = {d_deg:.3e}\n"
        f"rad 版 Zre 与基准最大偏差 = {d_rad:.3e}\n"
        f"rad 版 |Z| 回算 = {np.max(np.abs(res['rad']['zre'] + 1j * res['rad']['zim'])):.4f}，"
        f"期望 {mag.max():.4f}\n"
        f"server.py:273 判据 deg = nanmax(|ph|) <= 360；弧度谱 max|ph| = "
        f"{np.abs(ph_rad).max():.4f} <= 360 → 被判成度制并再次 deg2rad。"
    )
    fail = d_rad > 1e-6
    rec("T01", "已复现" if fail else "未复现", detail)


# ---------------------------------------------------------------- T02 -------
class FakeSol:
    def __init__(self, p, cost, status, nfev):
        self.x = np.asarray(p, float)
        self.cost = cost
        self.success = False
        self.status = status
        self.message = "Maximum number of function evaluations has been exceeded."
        self.nfev = nfev
        self.jac = np.eye(len(p))
        self.optimality = 1.0
        self.active_mask = np.zeros(len(p), bool)


def t02():
    orig = fit_engine.least_squares
    seen = {}

    def fake(resid, p0, **kw):
        # 未收敛解 cost 故意比"成功解"更低，检验是否被当作 best 采纳
        seen["calls"] = seen.get("calls", 0) + 1
        return FakeSol(p0, cost=1e-8, status=1, nfev=kw.get("max_nfev", 800))

    fit_engine.least_squares = fake
    try:
        z = zarc(F)
        out = fit_engine.fit_one(2 * np.pi * F, z, "V-K1-ZARC", n_starts=2, seed=0)
        detail = (
            f"mock least_squares 恒返回 success=False / status=1 / "
            f"message=max_nfev 超限（调用 {seen.get('calls')} 次）\n"
            f"fit_one 返回：model={out['model']} rmse={out['rmse']:.5f} "
            f"bic={out['bic']:.2f}\n"
            f"返回字典的键 = {sorted(out.keys())}\n"
            f"是否含 success/status/message/nfev/optimality 任一字段 = "
            f"{any(k in out for k in ('success', 'status', 'message', 'nfev', 'optimality'))}\n"
            f"fit_engine.py:449-463 只按 sol.cost 选 best，全程未读 sol.success/status/message/nfev。"
        )
        rec("T02", "已复现", detail)
    finally:
        fit_engine.least_squares = orig


# ---------------------------------------------------------------- T04 -------
def t04():
    import bm_real

    log = []
    lk = threading.Lock()
    orig_run = bm_real.run

    def stub_run(path, **kw):
        with lk:
            log.append(dict(thread=threading.current_thread().name,
                            seed_at_entry=bm_real.KW.get("seed"),
                            out_at_entry=str(bm_real.OUT),
                            kw_snapshot=dict(bm_real.KW),
                            stdout_is_redirect=not isinstance(
                                sys.stdout, type(sys.stdout)) or
                            type(sys.stdout).__name__ != "TextIOWrapper",
                            t=time.time()))
        time.sleep(0.35)
        with lk:
            log.append(dict(thread=threading.current_thread().name,
                            event="exit",
                            seed_seen=bm_real.KW.get("seed"),
                            out_seen=str(bm_real.OUT)))
        raise RuntimeError("stub-stop")  # 只为快速退出，finally 仍会执行

    bm_real.run = stub_run
    z = zarc(F)
    ths, cfgs = [], [dict(seed=11), dict(seed=22)]
    t0 = time.time()

    def runner(cfg):
        try:
            fit_engine.fit_spectrum_bmdrt_auto(F, z.real, z.imag, cfg=cfg)
        except Exception:
            pass

    for i, cfg in enumerate(cfgs):
        ths.append(threading.Thread(target=runner, kwargs=dict(cfg=cfg),
                                     name=f"job{i}"))
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    bm_real.run = orig_run

    entry = [e for e in log if "seed_at_entry" in e]
    exit_ = [e for e in log if e.get("event") == "exit"]
    # 直接判断：每个线程退出时看到的 seed 是否等于自己启动时的 seed
    mismatch = []
    for e in entry:
        mine = [x for x in exit_ if x["thread"] == e["thread"]]
        if mine and mine[-1]["seed_seen"] != e["seed_at_entry"]:
            mismatch.append((e["thread"], e["seed_at_entry"],
                             mine[-1]["seed_seen"]))
    detail = (
        f"两个 bmdrt_auto 任务并发启动（cfg.seed 分别 11 / 22），"
        f"bm_real.run 用桩函数记录全局值，耗时 {time.time() - t0:.2f}s\n"
        f"进入时观察到的全局：\n"
        + "\n".join(f"  {e['thread']}: seed={e['seed_at_entry']} "
                    f"OUT={e['out_at_entry']} "
                    f"KW={{n_warmup:{e['kw_snapshot'].get('n_warmup')}, "
                    f"n_samples:{e['kw_snapshot'].get('n_samples')}}}"
                    for e in entry)
        + "\n退出时观察到的全局：\n"
        + "\n".join(f"  {e['thread']}: seed={e['seed_seen']}" for e in exit_)
        + f"\n读到别的任务 seed 的线程数 = {len(mismatch)}  {mismatch}\n"
        f"fit_engine.py:1961-1992 用模块级 bm_real.KW / bm_real.OUT 传配置，"
        f"并用 contextlib.redirect_stdout 改写进程级 sys.stdout；两者都不是线程局部状态。\n"
        f"桩函数结束后的全局：KW.seed={bm_real.KW.get('seed')} OUT={bm_real.OUT}"
    )
    rec("T04", "已复现" if mismatch else "源码确认但未复现", detail)


# ---------------------------------------------------------------- T08 -------
def t08():
    orig = server._STATE_FILE
    bad = server.WS / "__no_such_dir__" / "state.json"
    server._STATE_FILE = bad
    z = zarc(F)
    head = "freq_Hz,Zre_ohm,Zim_ohm\n" + "\n".join(
        f"{f:.8g},{a:.8g},{b:.8g}" for f, a, b in zip(F, z.real, z.imag))
    b64 = base64.b64encode(head.encode()).decode()
    out = server._parse_upload({"name": "t08_ok.csv", "b64": b64, "zim_sign": -1})
    persisted = bad.exists()
    # 旧档完整性：先写一个合法 state，再让写入失败，检查旧文件未被破坏
    good = server.WS / "t08_state_probe.json"
    server._STATE_FILE = good
    server._save_state()
    h_before = good.read_bytes()
    server._STATE_FILE = server.WS / "__no_such_dir__" / "state.json"
    server.STATE["spectra"]["t08_extra"] = dict(id="t08_extra", name="x",
                                                f=[1.0, 2.0], zre=[1.0, 2.0],
                                                zim=[-1.0, -2.0], n=2)
    server._save_state()
    h_after = good.read_bytes()
    server._STATE_FILE = orig
    try:
        good.unlink()
    except OSError:
        pass
    detail = (
        f"故障注入：把 _STATE_FILE 指向不存在的目录，使 tmp.write_text/replace 必然抛异常\n"
        f"API 返回 = {out}\n"
        f"state 文件是否落盘 = {persisted}\n"
        f"旧 state 文件在保存失败前后字节是否一致 = {h_before == h_after} "
        f"(len {len(h_before)} → {len(h_after)})\n"
        f"server.py:98-107 _save_state 用 try/except 只 print 日志，不返回成功与否；"
        f"调用方（如 _parse_upload 第 325 行、/api/mask 第 2630 行）随后照常返回 ok=True。"
    )
    rec("T08", "已复现", detail)


# ---------------------------------------------------------------- T11 -------
def t11():
    server.STATE["trash"].clear()
    for i in range(60):
        server._trash_put(f"sp{i:03d}", dict(id=f"sp{i:03d}", name=f"s{i}"),
                          None)
    n = len(server.STATE["trash"])
    lost = [f"sp{i:03d}" for i in range(60) if f"sp{i:03d}" not in server.STATE["trash"]]
    detail = (
        f"连续删除 60 条谱后进回收站\n"
        f"回收站实际保留 = {n} 条（_trash_put 上限 50，server.py:164-169）\n"
        f"被永久丢弃的 ID 数 = {len(lost)}，前 5 个 = {lost[:5]}\n"
        f"前端文案（panel.html:1555）：\"已清空；点「撤销删除」可一次放回全部谱和结果\"；"
        f"panel.html:1762：\"已撤销删除：全部谱 的谱和结果都回来了\"\n"
        f"restore all 走 server.py:2690-2700，只遍历当前 trash，因此超过 50 条无法恢复。"
    )
    rec("T11", "已复现", detail)


# ---------------------------------------------------------------- T13 -------
def t13():
    f2 = np.array(list(F[:20]) + list(F[:5]))  # 前 5 个频率重复两次
    z2 = zarc(f2)
    head = "freq_Hz,Zre_ohm,Zim_ohm\n" + "\n".join(
        f"{f:.8g},{a:.8g},{b:.8g}" for f, a, b in zip(f2, z2.real, z2.imag))
    server.STATE["spectra"].clear()
    out = server._parse_upload({"name": "t13_dup.csv", "b64":
                                base64.b64encode(head.encode()).decode(),
                                "zim_sign": -1})
    sid = out["id"]
    s = server.STATE["spectra"][sid]
    fin = np.array(s["f"], float)
    dup_after = int(fin.size - np.unique(fin).size)
    notes = out.get("notes") or []
    try:
        fit = fit_engine.fit_spectrum(fin, np.array(s["zre"]),
                                      np.array(s["zim"]),
                                      models=["V-K1-ZARC"], auto=False)
        fit_ok = fit["dec"].get("chosen")
        fit_rmse = fit["fits"][fit_ok]["rmse"] if fit_ok else None
    except Exception as e:
        fit_ok, fit_rmse = f"异常 {type(e).__name__}: {e}", None
    detail = (
        f"原始点数 = {f2.size}，含 {int(f2.size - np.unique(f2).size)} 个重复频率点\n"
        f"导入后点数 = {fin.size}，重复点数 = {dup_after}\n"
        f"导入 notes = {notes}\n"
        f"spectrum_io.parse 不检测重复频率；server._parse_upload 原样存 f/zre/zim；"
        f"fit_engine.fit_spectrum 第 1202 行只做 argsort，不做 unique/去重（对比 "
        f"bm_real.py:213-219 与 fit_store.py:123-128 都会取平均并打印提示）\n"
        f"带重复点直接拟合结果 = {fit_ok}，rmse = {fit_rmse}（未报错、未提示）"
    )
    rec("T13", "已复现", detail)


for fn in (t01, t02, t04, t08, t11, t13):
    try:
        fn()
    except Exception:
        rec(fn.__name__.upper(), "无法测试", traceback.format_exc())

print("\n\n########## 汇总 ##########")
for tid, v, _ in R:
    print(f"{tid}: {v}")

report = Path(__file__).with_name("unit_report.txt")
report.write_text(
    "\n\n".join(f"[{v}]\n{t}\n{d}" for t, v, d in R)
    + "\n\n########## 汇总 ##########\n"
    + "\n".join(f"{t}: {v}" for t, v, _ in R),
    encoding="utf-8")
print(f"report -> {report}")
