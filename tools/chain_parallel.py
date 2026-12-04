"""3 条链现在是串行跑的（numpyro 只看到 1 个 CPU 设备）。本脚本验证两件事：

1. 打开 `xla_force_host_platform_device_count=3` 后，链是否真并行 → 快多少
2. 并行化是否**改动数值** → 逐位比对采样结果

跑法：
    D:/dmdrt/env/Scripts/python.exe tools/chain_parallel.py --out reports/chain_parallel.md
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
CFG = dict(n_warmup=200, n_samples=300, num_chains=3, seed=1)
NDEV = 3


def build():
    sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'panel')]
    import numpy as np
    import parity_check as pc
    rng = np.random.default_rng(20261203)
    case = pc.make_cases(rng)[3]
    m, p, spec = pc.panel_inputs(case)
    f = np.logspace(-2, 5, 32)
    Z = m['z'](2 * np.pi * f, p)
    n = 0.01 * (rng.standard_normal(f.size) + 1j * rng.standard_normal(f.size))
    return f, Z * (1 + n), spec


def run_side(tag, devices, out_path):
    """子进程侧：设环境 → 导入 → 拟合 → 落盘。"""
    if devices:
        os.environ['XLA_FLAGS'] = f'--xla_force_host_platform_device_count={devices}'
    sys.path[:0] = [str(ROOT / 'panel')]

    import numpy as np
    import jax
    dbg = {'xla_flags': os.environ.get('XLA_FLAGS'),
           'dev_at_import': [str(d) for d in jax.devices()]}
    jax.config.update('jax_platform_name', 'cpu')
    import numpyro
    if devices:
        numpyro.set_host_device_count(devices)
    dbg['dev_after_set'] = [str(d) for d in jax.devices()]

    import fit_engine
    f, Z, spec = build()
    t0 = time.time()
    out = fit_engine.fit_spectrum(f, Z.real, Z.imag, models=['V'],
                                  engine='bayes', bayes=CFG)
    sec = time.time() - t0

    # 参数在 out['fits'][chosen]['params']；顶层没有 params
    fits = out.get('fits') or {}
    ent = fits.get(str(out.get('chosen')), {}) if isinstance(fits, dict) else {}
    params = ent.get('params') or {}
    numeric = {k: float(v) for k, v in params.items()
               if isinstance(v, (int, float, np.floating, np.integer))
               and np.isfinite(float(v))}
    payload = {**dbg, 'tag': tag, 'devices': len(jax.devices()), 'sec': sec,
               'chosen': str(out.get('chosen')),
               'rmse': float(ent.get('rmse') or float('nan')),
               'np': numeric}
    Path(out_path).write_text(json.dumps(payload), encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='')
    ap.add_argument('--side', default='')
    ap.add_argument('--devices', type=int, default=0)
    a = ap.parse_args()

    if a.side:
        run_side(a.side, a.devices, a.side + '.json')
        return

    tmp = ROOT / 'reports' / '_chain'
    tmp.mkdir(parents=True, exist_ok=True)
    rows = []
    for tag, dev in (('串行（现状）', 0), ('3 设备并行', NDEV)):
        p = tmp / f'{tag}.json'
        t0 = time.time()
        r = subprocess.run([PY, __file__, '--side', tag, '--devices', str(dev)],
                           cwd=str(tmp), capture_output=True, text=True,
                           env={**os.environ, 'PYTHONPATH': str(ROOT / 'panel')})
        if r.returncode != 0 or not p.exists():
            rows.append({'tag': tag, 'err': (r.stderr or r.stdout)[-400:]})
            continue
        d = json.loads(p.read_text(encoding='utf-8'))
        d['wall'] = time.time() - t0
        rows.append(d)

    lines = ['# 3 链是否真并行 · 实测', '',
             f'- 预算 {CFG}；谱：32 点 1e-2–1e5 Hz，1% 白噪声', '']
    ok = [r for r in rows if 'err' not in r]
    if len(ok) == 2:
        s, pl = ok
        gain = s['sec'] / pl['sec'] if pl['sec'] else float('nan')
        keys = sorted(set(s['np']) & set(pl['np']))
        diff = {k: (s['np'][k], pl['np'][k]) for k in keys if s['np'][k] != pl['np'][k]}
        lines += ['| 设定 | jax 可见设备 | 采样耗时 | chosen | 参数字段数 |',
                  '|---|---|---|---|---|',
                  f"| 串行（现状） | {s['devices']} | **{s['sec']:.1f} s** | `{s['chosen']}` | {len(s['np'])} |",
                  f"| 3 设备并行 | {pl['devices']} | **{pl['sec']:.1f} s** | `{pl['chosen']}` | {len(pl['np'])} |",
                  '', f'- 加速比 **{gain:.2f}×**（墙钟 {s["wall"]:.1f} s → {pl["wall"]:.1f} s，含进程启动）', '']
        if not diff:
            lines += ['- 数值：两边参数均值**逐位相同**（float 相等，无 1e-16 级差异）→ '
                      '并行化只改调度，不改随机流。', '']
        else:
            lines += ['- 数值差异：', '']
            for k, (x, y) in list(diff.items())[:10]:
                lines.append(f'  - `{k}`: {x!r} → {y!r}')
            lines.append('')
    else:
        lines += ['| 设定 | 结果 |', '|---|---|']
        for r in rows:
            lines.append(f"| {r['tag']} | {'**失败**：' + r['err'] if 'err' in r else 'ok'} |")
        lines.append('')

    text = '\n'.join(lines) + '\n'
    sys.stdout.write(text)
    if a.out:
        Path(a.out).write_text(text, encoding='utf-8')


if __name__ == '__main__':
    main()
