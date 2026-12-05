# -*- coding: utf-8 -*-
"""冻结/打包端到端验证：起面板服务 → 灌合成谱 → 贝叶斯 NUTS → 取结果。

支持两种运行形态（都走 HTTP，等同用户在浏览器里做的事）：
  sidecar（Plan B，默认）：用 packaging\\runtime\\python.exe 跑 packaging\\launcher.py
  onedir （Plan A）：直接跑 dist\\bmdrt_fit\\bmdrt_fit.exe

流程：
  1. 起进程（BMDRT_FIT_HOME 指到临时目录，端口 PORT）
  2. 等 /api/health 200（冷启动计时）
  3. /api/import 灌一条合成 ZARC 谱（三列 CSV: f_Hz,Zre,Zim，容性为负）
  4. /api/fit engine=bayes models=[T16_bmdrt_nested2] bayes={小预算}
  5. 轮询 /api/job 直到 done，再 /api/results 确认拟合曲线/参数存在
  6. 杀进程，报 PASS/FAIL

用法：
    .buildenv\\Scripts\\python.exe tools\\spike_frozen.py            # sidecar
    .buildenv\\Scripts\\python.exe tools\\spike_frozen.py --onedir   # PyInstaller 产物
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_PY = ROOT / 'packaging' / 'runtime' / 'python.exe'
LAUNCHER = ROOT / 'packaging' / 'launcher.py'
EXE = ROOT / 'dist' / 'bmdrt_fit' / 'bmdrt_fit.exe'
PORT = 8799
BASE = f'http://127.0.0.1:{PORT}'
HOME = Path(os.environ.get('TEMP', '.')) / 'bmdrt_spike_home'
MODE = 'onedir' if '--onedir' in sys.argv else 'sidecar'


def http(path, payload=None, timeout=30):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method='POST' if data else 'GET',
        headers={'Content-Type': 'application/json'} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def make_spectrum():
    """合成 Rs + 2×(R∥C) 并联弧 + 0.4% 噪声（固定种子，可复现）。

    并联弧 Z = R/(1+jωτ)，容性 → Im Z < 0，写进 CSV 即真 Im Z 约定。
    列头沿用仓库 convert_2e 产物口径：f_Hz,Zre,Zim。
    """
    import numpy as np
    rng = np.random.default_rng(7)
    f = np.logspace(-1, 4.5, 48)
    w = 2 * np.pi * f
    z = np.full(len(f), 2.0, complex)
    for R, tau in ((30.0, 0.02), (60.0, 0.6)):
        z = z + R / (1 + 1j * w * tau)
    z = z * (1 + rng.normal(0, 0.004, len(f)))
    lines = ['f_Hz,Zre,Zim']
    for fi, (a, b) in zip(f, zip(z.real, z.imag)):
        lines.append(f'{fi:.8g},{a:.8g},{b:.8g}')
    csv_b64 = base64.b64encode(('\n'.join(lines) + '\n').encode('utf-8')).decode()
    return {'files': [{'name': 'spike_synth.csv', 'b64': csv_b64}]}


def launch():
    """按 MODE 起进程，返回 Popen。"""
    env = dict(os.environ, BMDRT_FIT_HOME=str(HOME), EIS_PANEL_PORT=str(PORT))
    if MODE == 'onedir':
        if not EXE.exists():
            raise SystemExit(f'产物不存在：{EXE}')
        return subprocess.Popen(
            [str(EXE), '--no-browser', '--port', str(PORT)],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # sidecar：嵌入式 python 跑 launcher（原生解释器加载 jaxlib，绕开 PyInstaller）
    if not RUNTIME_PY.exists():
        raise SystemExit(f'嵌入式解释器不存在：{RUNTIME_PY}')
    return subprocess.Popen(
        [str(RUNTIME_PY), str(LAUNCHER), '--no-browser', '--port', str(PORT)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    print(f'[mode] {MODE}')
    HOME.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    proc = launch()
    try:
        # 1) 等健康
        health = None
        while time.time() - t0 < 120:
            try:
                health = http('/api/health', timeout=2)
                break
            except Exception:
                if proc.poll() is not None:
                    log = HOME / 'logs' / 'panel.log'
                    print(f'FAIL: 进程即退出 rc={proc.returncode}，日志：')
                    if log.exists():
                        print(log.read_text(encoding='utf-8', errors='replace')[-1500:])
                    return 1
                time.sleep(0.3)
        if health is None:
            print('FAIL: 120 s 内 /api/health 未就绪')
            return 1
        print(f'[1] health OK，冷启动 {time.time() - t0:.1f} s -> {health.get("service")}')

        # 2) 灌合成谱
        imp = http('/api/import', make_spectrum())
        items = imp.get('items') or []
        if not imp.get('ok') or not items or not items[0].get('ok'):
            print(f'FAIL: import -> {imp}')
            return 1
        sid = items[0].get('id')
        print(f'[2] import OK id={sid} n={items[0].get("n")} 点')

        # 3) NUTS 小预算（jax 在实际打包环境里的生死线）
        fit = http('/api/fit', {
            'ids': [sid], 'engine': 'bayes',
            'models': ['T16_bmdrt_nested2'],
            'bayes': {'n_warmup': 200, 'n_samples': 200, 'num_chains': 2,
                      'seed': 0, 'diffusion': 'auto'},
            'auto': True})
        if not fit.get('ok'):
            print(f'FAIL: /api/fit -> {fit}')
            return 1
        job = fit['id']
        print(f'[3] fit queued job={job}')

        # 4) 轮询
        t1 = time.time()
        st = None
        while time.time() - t1 < 900:
            st = http(f'/api/job?id={job}')
            j = st.get('job') or st
            if j.get('state') == 'done':
                if j.get('errors'):
                    print(f'FAIL: 采样报错 -> {j["errors"]}')
                    dump = HOME / 'logs' / 'panel.log'
                    if dump.exists():
                        print('\n'.join(dump.read_text(
                            encoding='utf-8', errors='replace').splitlines()[-40:]))
                    return 1
                break
            time.sleep(2)
        else:
            print(f'FAIL: 15 min 未结束，最后状态 {st}')
            return 1
        print(f'[4] job done，采样用时 {time.time() - t1:.1f} s')

        # 5) 结果核验
        res = http('/api/results')
        blob = json.dumps(res, default=str)
        ok_curve = ('zmodel' in blob) or ('median' in blob)
        ok_diag = ('rhat' in blob) or ('r_hat' in blob) or ('ess' in blob)
        print(f'[5] results: 拟合曲线={"有" if ok_curve else "无"} '
              f'采样诊断={"有" if ok_diag else "无"}')
        if not ok_curve:
            print(f'FAIL: 结果里没有拟合曲线，预览：{blob[:600]}')
            return 1
        print(f'\nPASS: [{MODE}] jax/NUTS 端到端跑通')
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == '__main__':
    sys.exit(main())
