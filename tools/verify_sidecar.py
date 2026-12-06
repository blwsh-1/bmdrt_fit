# -*- coding: utf-8 -*-
"""验证 Plan B（sidecar）分发目录：路径隔离 + 起服务 + 导入 + NUTS 端到端。

与 tools/spike_frozen.py 的区别：本脚本**只认 dist/bmdrt_fit_sidecar**，
并且先断言 app/ 里的模块确实从分发目录加载（不偷用仓库源码）。

用法（仓库根）：
    .buildenv\\Scripts\\python.exe tools\\verify_sidecar.py
    .buildenv\\Scripts\\python.exe tools\\verify_sidecar.py --dist dist\\bmdrt_fit_sidecar --port 8799
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def http(base, path, payload=None, timeout=30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path, data=data, method="POST" if data else "GET",
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def make_spectrum():
    """Rs + 2×(R∥C) 并联弧 + 0.4% 噪声，对应 V-K2-ZARC 真值。"""
    import numpy as np
    rng = np.random.default_rng(7)
    f = np.logspace(-1, 4.5, 48)
    w = 2 * np.pi * f
    z = np.full(len(f), 2.0, complex)
    for R, tau in ((30.0, 0.02), (60.0, 0.6)):
        z = z + R / (1 + 1j * w * tau)
    z = z * (1 + rng.normal(0, 0.004, len(f)))
    lines = ["f_Hz,Zre,Zim"]
    for fi, (a, b) in zip(f, zip(z.real, z.imag)):
        lines.append(f"{fi:.8g},{a:.8g},{b:.8g}")
    csv_b64 = base64.b64encode(("\n".join(lines) + "\n").encode("utf-8")).decode()
    return {"files": [{"name": "sidecar_synth.csv", "b64": csv_b64}]}


def check_isolation(dist: Path, cwd: Path) -> None:
    """断言 server/bm_core/fit_engine 都从 dist/app 加载，jax 能导入。"""
    app = dist / "app"
    code = (
        "import sys; sys.path[:0]=[r'%s', r'%s'];\n"
        "import server, bm_core, fit_engine, jax;\n"
        "print(server.__file__); print(bm_core.__file__);\n"
        "print(fit_engine.__file__); print(jax.__version__)\n"
    ) % (app, app / "panel")
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    out = subprocess.run(
        [str(dist / "runtime" / "python.exe"), "-c", code],
        cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        print(out.stdout)
        print(out.stderr)
        raise SystemExit("FAIL: 分发目录内导入失败")
    lines = [x.strip() for x in out.stdout.splitlines() if x.strip()]
    for p in lines[:3]:
        rp = Path(p).resolve()
        if dist.resolve() not in rp.parents:
            raise SystemExit(f"FAIL: 模块不在分发目录内：{rp}")
    print(f"[0] isolation OK  server={Path(lines[0]).name} jax={lines[3]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", default=str(ROOT / "dist" / "bmdrt_fit_sidecar"))
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--model", default="V-K2-ZARC")
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--warmup", type=int, default=500)
    ap.add_argument("--samples", type=int, default=1000)
    ap.add_argument("--chains", type=int, default=2)
    args = ap.parse_args()

    dist = Path(args.dist).resolve()
    runtime = dist / "runtime" / "python.exe"
    launcher = dist / "app" / "launcher.py"
    for p in (runtime, launcher, dist / "app" / "panel" / "server.py"):
        if not p.exists():
            raise SystemExit(f"FAIL: 缺少 {p}")

    home = Path(os.environ.get("TEMP", ".")) / "bmdrt_sidecar_home"
    home.mkdir(parents=True, exist_ok=True)
    cwd = home / "cwd"
    cwd.mkdir(parents=True, exist_ok=True)

    check_isolation(dist, cwd)

    base = f"http://127.0.0.1:{args.port}"
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}
    env.update({"BMDRT_FIT_HOME": str(home), "EIS_PANEL_PORT": str(args.port)})

    t0 = time.time()
    proc = subprocess.Popen(
        [str(runtime), str(launcher), "--no-browser", "--port", str(args.port)],
        cwd=str(cwd), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        health = None
        while time.time() - t0 < 120:
            try:
                health = http(base, "/api/health", timeout=2)
                break
            except Exception:
                if proc.poll() is not None:
                    log = home / "logs" / "panel.log"
                    print(f"FAIL: 进程退出 rc={proc.returncode}")
                    if log.exists():
                        print(log.read_text(encoding="utf-8", errors="replace")[-2000:])
                    return 1
                time.sleep(0.3)
        if health is None:
            print("FAIL: 120 s 内 /api/health 未就绪")
            return 1
        print(f"[1] health OK  cold_start={time.time() - t0:.1f}s  rev={health.get('rev')}")

        imp = http(base, "/api/import", make_spectrum())
        items = imp.get("items") or []
        if not imp.get("ok") or not items or not items[0].get("ok"):
            print(f"FAIL: import -> {imp}")
            return 1
        sid = items[0]["id"]
        print(f"[2] import OK  id={sid}")

        fit = http(base, "/api/fit", {
            "ids": [sid], "engine": "bayes", "models": ["V"],
            "bayes": {"K": args.k, "n_warmup": args.warmup,
                      "n_samples": args.samples, "num_chains": args.chains,
                      "seed": 0, "diffusion": "auto"},
            "auto": True})
        if not fit.get("ok"):
            print(f"FAIL: /api/fit -> {fit}")
            return 1
        job = fit["id"]
        print(f"[3] fit queued  job={job} K={args.k} "
              f"budget={args.warmup}/{args.samples}x{args.chains}")

        t1 = time.time()
        st = None
        while time.time() - t1 < 900:
            st = http(base, f"/api/job?id={job}")
            j = st.get("job") or st
            if j.get("state") == "done":
                if j.get("errors"):
                    print(f"FAIL: 采样报错 -> {j['errors']}")
                    return 1
                break
            time.sleep(2)
        else:
            print(f"FAIL: 15 min 未结束，最后状态 {st}")
            return 1
        print(f"[4] job done  sampling={time.time() - t1:.1f}s")

        res = http(base, "/api/results")
        row = next((r for r in (res.get("results") or []) if r.get("id") == sid), None)
        if not row:
            print("FAIL: 结果列表里没有该谱")
            return 1
        fits = row.get("fits") or []
        diag = next((f for f in fits if f.get("model") == row.get("chosen")),
                    fits[0] if fits else {})
        rhat = diag.get("rhat_max")
        ess = diag.get("ess_min")
        div = diag.get("divergences")
        reason = (row.get("reason") or "").replace("\n", " ")[:160]
        print(f"[5] result  chosen={row.get('chosen')}  fits={len(fits)}  "
              f"R̂={rhat} ESS={ess} div={div}")
        if reason:
            print(f"    reason: {reason}")
        if not fits:
            print("FAIL: 没有候选拟合")
            return 1
        if rhat is None and ess is None:
            print("FAIL: 没有采样诊断")
            return 1

        # /api/results 会剔除曲线数组；用 /api/plot 实际渲染一次，确认能出图
        url = f"{base}/api/plot?kind=fit&ids={sid}&fit=1&data=1"
        with urllib.request.urlopen(url, timeout=180) as r:
            png = r.read()
            ctype = r.headers.get("Content-Type", "")
        if "image" not in ctype or len(png) < 5000:
            print(f"FAIL: 出图异常 ctype={ctype} bytes={len(png)}")
            return 1
        print(f"[6] plot OK  png={len(png) // 1024} KB")
        print("\nPASS: sidecar 分发目录端到端跑通（含 jax/NUTS + 出图）")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
