"""F-05b：`bayes` 引擎并发是否同样崩（numpyro trace 栈冲突）。

`bmdrt_auto` 并发已在 race_real.py 里实测到
`AssertionError: all sites must have unique names but got 'R_inf' duplicated`。
本脚本验证这条是否同样命中 `bayes` 引擎——两者都走 `bm_core.fit` → numpyro，
根因是 `numpyro.primitives._PYRO_STACK` 是**模块级全局 list**，不是线程局部。

三组对照：
  serial   —— 同一线程先后跑两条，预期正常（证明模型本身没问题）
  overlap  —— 两个线程同时跑，预期撞栈
  distinct —— 两条**不同**的谱（排除"同谱同参数名"这个干扰项）
"""
import sys
import threading
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'panel'), str(ROOT / 'tools')]

import numpy as np                     # noqa: E402
import parity_check as pc              # noqa: E402
import fit_engine                      # noqa: E402

CFG = dict(n_warmup=100, n_samples=160, num_chains=2)


def spectrum(seed):
    rng = np.random.default_rng(seed)
    case = pc.make_cases(rng)[seed % 10]
    m, p, spec = pc.panel_inputs(case)
    f = np.logspace(-2, 5, 32)
    Z = m['z'](2 * np.pi * f, p)
    n = 0.01 * (rng.standard_normal(f.size) + 1j * rng.standard_normal(f.size))
    return f, Z * (1 + n), spec


def one(tag, seed, res):
    f, Z, spec = spectrum(seed)
    try:
        out = fit_engine.fit_spectrum(f, Z.real, Z.imag, models=['V'],
                                      engine='bayes', bayes={**CFG, 'seed': 1})
        res[tag] = ('ok', out.get('chosen'), spec)
    except Exception as e:                       # noqa: BLE001
        res[tag] = ('ERR', f'{type(e).__name__}: {str(e)[:110]}', spec)


def run(mode, seeds):
    res = {}
    if mode == 'serial':
        for i, s in enumerate(seeds):
            one(f'#{i+1}', s, res)
    else:
        ts = [threading.Thread(target=one, args=(f'#{i+1}', s, res), daemon=True)
              for i, s in enumerate(seeds)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(600)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='')
    a = ap.parse_args()

    lines = ['# F-05b · `bayes` 引擎并发（numpyro trace 栈冲突）', '',
             '`numpyro.primitives._PYRO_STACK` 是**模块级全局 list**（已核实），'
             '所有 `seed` / `trace` / `substitute` 上下文都往里压。'
             '面板的 job 是 `threading.Thread`，因此两个 job 同时进入 numpyro 建模时，'
             '栈会交错 —— 报错形式就是 trace 校验：`all sites must have unique names`。', '',
             f'预算 {CFG["n_warmup"]}/{CFG["n_samples"]}/{CFG["num_chains"]} 链（面板默认值）。', '']

    lines += ['| 场景 | job | 结果 | 谱 |', '|---|---|---|---|']
    verdict = {}
    for mode, seeds, label in (('serial', [1, 2], '同线程先后（对照）'),
                               ('overlap', [1, 2], '两线程同时·同谱参数族'),
                               ('distinct', [1, 5], '两线程同时·不同电路')):
        res = run(mode, seeds)
        for k, v in res.items():
            lines.append(f'| {label} | {k} | {v[0]} `{v[1]}` | `{v[2]}` |')
        verdict[mode] = all(v[0] == 'ok' for v in res.values())

    lines += ['', '## 判定', '']
    if verdict.get('serial') and not verdict.get('overlap'):
        lines += ['**并发导致崩溃，串行正常。** 同一份代码、同一组预算，'
                  '差别只在「是否同时进入 numpyro」，因此根因是线程共享 trace 栈，'
                  '不是模型或数据问题。', '',
                  '这只影响 `bayes` 与 `bmdrt_auto`（都走 `bm_core.fit`）；'
                  '`ls` 引擎是纯 numpy/scipy，不受影响。']
    elif not verdict.get('serial'):
        lines += ['串行也失败 → 不是并发问题，先查单条谱的拟合本身。']
    else:
        lines += ['未复现并发崩溃（可能采样太快、窗口太窄）——需加大预算重试。']

    lines += ['', '## 对面板的含义', '',
              '- 现状：**两个用户/两个标签页同时做贝叶斯或全自动拟合，后进入者大概率直接报错**，'
              '而且报的是 numpyro 内部断言，用户无法归因。',
              '- `ls` 引擎可并发。',
              '- 修复方向同 F-05：进程级互斥（把 numpyro 调用串行化），'
              '或用 `multiprocessing` 隔离每个 job。后者更彻底，且能顺带解决 F-05 的全局量污染。', '']

    text = '\n'.join(lines)
    print(text)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding='utf-8')
    return 0 if verdict.get('serial') and verdict.get('overlap') else 1


if __name__ == '__main__':
    raise SystemExit(main())
