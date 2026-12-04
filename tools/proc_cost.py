"""测三件事：import 成本、spawn 往返、首次编译。

这三个数字决定「每 job 起一个进程、杀掉前一个」到底划不划算——
如果重启要 40 秒，那对 100 秒的 bayes 就是亏的，对 600 秒的 bmdrt_auto 才是赚的。
"""
import sys
import time
import multiprocessing as mp
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'panel')]


def child_probe(q, do_import, do_fit, seed):
    """子进程：可选 import jax 栈、可选跑一次 fit。"""
    t0 = time.time()
    marks = {}
    if do_import:
        import jax                      # noqa: F401
        import numpyro                  # noqa: F401
        marks['import'] = time.time() - t0
    if do_fit:
        t1 = time.time()
        import numpy as np
        import bm_core
        # 极小预算：只测编译与调用开销，不测采样质量
        f = np.logspace(-2, 5, 24)
        Z = 50 + 1j * np.linspace(-20, 0, 24)
        bm_core.fit(f, Z, K=1, alpha=0.5, sigma=None, include_L=False,
                    zeta_fixed=1.0, n_warmup=20, n_samples=20,
                    num_chains=2, seed=seed, progress=False)
        marks['fit1'] = time.time() - t1
        t2 = time.time()
        bm_core.fit(f, Z, K=1, alpha=0.5, sigma=None, include_L=False,
                    zeta_fixed=1.0, n_warmup=20, n_samples=20,
                    num_chains=2, seed=seed, progress=False)
        marks['fit2'] = time.time() - t2
    q.put(marks)


def main():
    ctx = mp.get_context('spawn')

    t = time.time()
    import jax                          # noqa: F401
    import numpyro                      # noqa: F401
    print(f'主进程 import jax+numpyro          : {time.time() - t:6.2f}s')

    def run_child(tag, do_import, do_fit, seed):
        q = ctx.Queue()
        p = ctx.Process(target=child_probe, args=(q, do_import, do_fit, seed))
        t0 = time.time()
        p.start()
        marks = q.get(timeout=300)
        p.join(10)
        total = time.time() - t0
        print(f'{tag:34s}: 总 {total:6.2f}s  明细 {marks}')
        return total

    run_child('spawn 空壳（不 import）', False, False, 0)
    run_child('spawn + import jax/numpyro', True, False, 0)
    run_child('spawn + import + 首次 fit', True, True, 1)
    run_child('spawn + import + 首次 fit（复测）', True, True, 2)


if __name__ == '__main__':
    main()
