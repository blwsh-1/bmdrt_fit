"""F-05 端到端验证：两个真实 `bmdrt_auto` job 并发。

与 race_check.py 的分工：
  · race_check.py  —— 假 run，精确控制交错时点，证明**机制**（秒级、可重复）
  · 本脚本        —— 真 run + 真 NUTS + 真 matplotlib，证明**用户可见症状**
                     （图落到哪、stdout 是否变哑、进程状态是否残留）

预算下调到 250/250/1 链，只为把实验从「3000×1000×3 约十分钟」压到「约两分钟」。
封装层对全局量的操作与采样预算无关，所以不影响结论。
"""
import sys
import io
import time
import threading
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                     # noqa: E402
import pandas as pd                    # noqa: E402
import parity_check as pc              # noqa: E402
import fit_engine                      # noqa: E402
import bm_real                         # noqa: E402

REAL_STDOUT = sys.stdout
FIG_DIR = ROOT / 'figures'
PANEL_DIR = ROOT / 'panel' / 'workspace' / 'results' / 'bmdrt_auto'


def make_spectrum():
    rng = np.random.default_rng(7)
    case = pc.make_cases(rng)[1]                     # K2 ZARC
    m, p, spec = pc.panel_inputs(case)
    f = np.logspace(-2, 5, 40)
    Z = m['z'](2 * np.pi * f, p)
    n = 0.01 * (rng.standard_normal(f.size) + 1j * rng.standard_normal(f.size))
    return f, Z * (1 + n), spec


def dir_snapshot(d):
    return set(x.name for x in d.glob('real_auto*')) if d.is_dir() else set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--warmup', type=int, default=250)
    ap.add_argument('--samples', type=int, default=250)
    ap.add_argument('--chains', type=int, default=1)
    ap.add_argument('--single', action='store_true', help='只跑一个 job，用于估时')
    a = ap.parse_args()

    f, Z, spec = make_spectrum()
    cfg0 = dict(n_warmup=a.warmup, n_samples=a.samples, num_chains=a.chains)

    before = {'OUT': str(bm_real.OUT), 'stdout': sys.stdout is REAL_STDOUT,
              'figs': dir_snapshot(FIG_DIR), 'panel': dir_snapshot(PANEL_DIR)}

    res = {}

    def job(tag, seed):
        t0 = time.time()
        try:
            out = fit_engine.fit_spectrum_bmdrt_auto(
                f, Z.real, Z.imag, models=['V'], cfg={**cfg0, 'seed': seed})
            res[tag] = dict(ok=True, K=out.get('chosen'), sec=time.time() - t0)
        except Exception as e:                       # noqa: BLE001
            res[tag] = dict(ok=False, err=f'{type(e).__name__}: {e}',
                            sec=time.time() - t0)

    tags = [('A', 1)] if a.single else [('A', 1), ('B', 2)]
    ts = [threading.Thread(target=job, args=t, name=t[0], daemon=True) for t in tags]
    t_all = time.time()
    for t in ts:
        t.start()
    for t in ts:
        t.join(1200)
    elapsed = time.time() - t_all

    after = {'OUT': str(bm_real.OUT), 'stdout': sys.stdout is REAL_STDOUT,
             'stdout_type': type(sys.stdout).__name__,
             'figs': dir_snapshot(FIG_DIR), 'panel': dir_snapshot(PANEL_DIR),
             'KW_seed': bm_real.KW.get('seed'),
             'KW_warmup': bm_real.KW.get('n_warmup')}

    sys.stdout = REAL_STDOUT
    print(f'\n谱: {spec}  {f.size} 点  {f[0]:.3g}–{f[-1]:.3g} Hz')
    print(f'预算: {a.warmup}/{a.samples}/{a.chains} 链  job 数 {len(tags)}  '
          f'总耗时 {elapsed:.1f}s')
    for t, r in res.items():
        print(f'  {t}: {r}')
    print('\n进程状态')
    print(f"  OUT    : {before['OUT']}  →  {after['OUT']}")
    print(f"  stdout : {'真' if before['stdout'] else 'StringIO'}  →  "
          f"{'真' if after['stdout'] else after['stdout_type']}")
    print(f"  KW.seed: {after['KW_seed']}   KW.n_warmup: {after['KW_warmup']}")
    print('\n文件落点')
    print(f"  figures/                新增: {sorted(after['figs'] - before['figs']) or '无'}")
    print(f"  panel/.../bmdrt_auto/   新增: {sorted(after['panel'] - before['panel']) or '无'}")

    bad = []
    if after['OUT'] != before['OUT']:
        bad.append('OUT 残留')
    if not after['stdout']:
        bad.append('stdout 被换成 StringIO')
    if after['figs'] - before['figs']:
        bad.append('图落到项目根 figures/')
    print('\n判定: ' + ('**F-05 端到端复现**：' + '；'.join(bad) if bad else '未观察到污染'))
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
