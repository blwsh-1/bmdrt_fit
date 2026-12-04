"""F-05 复现：`fit_spectrum_bmdrt_auto` 的进程级全局状态污染。

为什么替换 `bm_real.run`：本脚本审的是**封装层的全局状态操作**
（`bm_real.KW` / `bm_real.OUT` / `contextlib.redirect_stdout`），
不是 NUTS 本身。把内核计算换成受控假函数，可以精确控制两个 job 的交错时点，
让 3000×1000×3 链的采样变成秒级；而封装层代码一行没动，结论同样成立。

三个观察点：
  A. `OUT`：请求期间被另一个 job 的 finally 提前改回 → 结果写错目录
  B. `KW`  ：后退出者把先退出者留下的值当"原值"保存 → 永久残留
  C. `stdout`：`redirect_stdout` 换的是全局 `sys.stdout`，交错后恢复成 StringIO

对照组：两个 job **串行**执行，预期环境干净——用来证明污染由重叠引起，
而不是脚本自身副作用。
"""
import sys
import threading
import contextlib
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'panel')]

import numpy as np                     # noqa: E402
import fit_engine                      # noqa: E402
import bm_real                         # noqa: E402

F = np.logspace(-2, 5, 40)
ZRE = np.full(40, 50.0)
ZIM = np.full(40, -5.0)

ENC = '/d/bmdrt_fit/panel/workspace/results/bmdrt_auto'
REAL_STDOUT = sys.stdout


class _Stop(Exception):
    """假 run 的退出信号：让封装层走 finally 但不进后处理。"""


def snapshot(tag, when):
    return {
        f'{tag}__{when}__out': str(bm_real.OUT),
        f'{tag}__{when}__kw_seed': bm_real.KW.get('seed'),
        f'{tag}__{when}__stdout_is_real': sys.stdout is REAL_STDOUT,
    }


def build_fake(obs, mode):
    """mode='overlap' 两 job 交错；mode='serial' 不交错。"""
    barrier = threading.Barrier(2) if mode == 'overlap' else None
    a_left = threading.Event()

    def fake_run(*a, **k):
        tag = threading.current_thread().name
        obs.update(snapshot(tag, 'enter'))
        if barrier is not None:
            try:
                barrier.wait(timeout=15)
            except Exception as e:                       # noqa: BLE001
                obs[f'{tag}__barrier_error'] = repr(e)
        if mode == 'overlap' and tag == 'A':
            obs.update(snapshot(tag, 'exit'))            # A 的 finally 尚未执行
            raise _Stop()                                # A 先退出 → finally 立即改写 OUT
        if tag == 'B':
            a_left.wait(timeout=15)                      # B 等 A 完全退出后再走
        obs.update(snapshot(tag, 'exit'))                # 对应 bm_real.py:3218 读 OUT 落盘
        raise _Stop()

    return fake_run, a_left


def run_job(tag, cfg, a_left, obs):
    threading.current_thread().name = tag
    try:
        fit_engine.fit_spectrum_bmdrt_auto(F, ZRE, ZIM, models=['V'], cfg=cfg)
    except _Stop:
        pass
    except Exception as e:                               # noqa: BLE001
        obs[f'{tag}__error'] = repr(e)
    finally:
        if tag == 'A':
            a_left.set()


def env_state():
    return {
        'OUT': str(bm_real.OUT),
        'KW_seed': bm_real.KW.get('seed'),
        'KW_n_warmup': bm_real.KW.get('n_warmup'),
        'stdout_is_real': sys.stdout is REAL_STDOUT,
        'stdout_type': type(sys.stdout).__name__,
    }


def reset_env():
    bm_real.KW.clear()
    bm_real.KW.update(n_warmup=3000, n_samples=1000, num_chains=3, seed=0)
    bm_real.OUT = Path('figures')
    sys.stdout = REAL_STDOUT


def experiment(mode):
    obs = {}
    fake, a_left = build_fake(obs, mode)
    orig = bm_real.run
    bm_real.run = fake
    before = env_state()
    try:
        if mode == 'overlap':
            ts = [threading.Thread(target=run_job, args=('A', {'seed': 11}, a_left, obs),
                                   daemon=True),
                  threading.Thread(target=run_job, args=('B', {'seed': 22}, a_left, obs),
                                   daemon=True)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(30)
        else:
            run_job('A', {'seed': 11}, a_left, obs)
            run_job('B', {'seed': 22}, a_left, obs)
    finally:
        bm_real.run = orig
    after = env_state()
    return before, after, obs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='')
    a = ap.parse_args()

    lines = ['# F-05 复现 · `fit_spectrum_bmdrt_auto` 进程级全局污染', '',
             '被审代码：`panel/fit_engine.py:1931-1964`（`bm_real.KW` / `bm_real.OUT` / '
             '`redirect_stdout` 的保存—改写—还原）。',
             '调用方：`panel/server.py:1978` `threading.Thread(..., daemon=True)` —— '
             'job 是线程，共享进程全局。', '',
             '**方法**：`bm_real.run` 换成受控假函数（只替换 NUTS 计算，'
             '封装层的全局操作一行未改），用 barrier 精确控制两个 job 的交错时点。', '']

    results = {}
    for mode in ('serial', 'overlap'):
        reset_env()
        before, after, obs = experiment(mode)
        results[mode] = (before, after, obs)

    # ---------- 对照组 ----------
    b, aft, _ = results['serial']
    lines += ['## 对照组：两个 job 串行', '',
              '| 状态 | `bm_real.OUT` | `KW.seed` | `sys.stdout` 是真 stdout |',
              '|---|---|---|---|']
    lines.append(f"| 开始前 | `{b['OUT']}` | {b['KW_seed']} | {b['stdout_is_real']} |")
    lines.append(f"| 结束后 | `{aft['OUT']}` | {aft['KW_seed']} | {aft['stdout_is_real']} |")
    clean_serial = (aft['OUT'] == b['OUT'] and aft['KW_seed'] == b['KW_seed']
                    and aft['stdout_is_real'])
    lines += ['', f"结论：{'干净，符合预期' if clean_serial else '**也已污染**'}"
                  '（此组用于证明污染由 job 重叠引起，而非脚本副作用）。', '']

    # ---------- 实验组 ----------
    b, aft, obs = results['overlap']
    lines += ['## 实验组：两个 job 重叠（前端连点两次 fit 即可触发）', '',
              '### 观察点 A —— 运行中的 job 读到的 `OUT` 被另一个 job 的 finally 改回', '',
              '| 时点 | `bm_real.OUT` |', '|---|---|']
    for k in ('A__enter__out', 'B__enter__out', 'A__exit__out', 'B__exit__out'):
        if k in obs:
            lines.append(f"| {k.replace('__', ' ')} | `{obs[k]}` |")
    wrong_dir = obs.get('B__exit__out') != ENC
    lines += ['',
              '- A、B 各自把 `figures` 与面板目录当成「原值」存下。',
              '- A 先结束，`finally` 把**全局** `OUT` 写回 `figures`，而 B 还在 `run` 里。',
              '- B 走到 `bm_real.py:3218` 读 `OUT` 时拿到的就是 `figures` —— '
              '**图与电路图写到项目根 `D:\\bmdrt_fit\\figures\\`，不是面板目录**。',
              '- B 结束再把自己的「原值」（面板目录）写回 → 面板进程的 `OUT` '
              f'永久停在 `{aft["OUT"]}`，此后命令行跑 `bm_real.py` 的产物也落这里。',
              '',
              f"{'**已复现：B 的落盘目录错。**' if wrong_dir else '未复现目录错位。'}",
              '注意 `plot_real` / `draw_circuit` 也在 `run` 里（3221/3228 行），'
              '即**两个线程同时在进程内调用 matplotlib**：这既是目录错位，也是'
              '另一条并发隐患（记为 F-08，需单独验证 pyplot 全局状态）。', '']

    lines += ['### 观察点 B —— `KW` 还原错位，永久残留', '',
              '| 时点 | `KW.seed` |', '|---|---|']
    for k in ('A__enter__kw_seed', 'B__enter__kw_seed',
              'A__exit__kw_seed', 'B__exit__kw_seed'):
        if k in obs:
            lines.append(f"| {k.replace('__', ' ')} | {obs[k]} |")
    lines.append(f"| **两个 job 都结束后** | **{aft['KW_seed']}** |")
    lines += ['',
              '读法：`A enter` 已是 11（A 自己写的），`A exit` 已是 22（**A 运行期间被 B 顶替**），'
              '`B exit` 是 0（A 的 `finally` 已还原），**最终却是 11**（B 的 `finally` '
              '把它当「原值」写回）。',
              '',
              '此后任何走 `bm_real` 的调用都沿用这个 seed（`bm_real.py:98` 的模块默认是 0）。',
              '',
              '触发条件：`server.py:1966` 对 `bmdrt_auto` 只保留 `seed` / `fast_k` 两个字段，'
              '而 `panel.html:1266` **无条件**发送 `seed`（默认 0）→ `cfg` 恒非空 → '
              '`if cfg:` 恒真 → 这段代码每次执行都进。'
              '两个 job 的 seed 相同时残留值恰好等于原值（表面无害），'
              '**不同 seed 才会留下错值**，所以这条是「条件性必现」。', '']

    lines += ['### 观察点 C —— `sys.stdout` 被换成已离开上下文的 StringIO', '',
              '| 时点 | `sys.stdout` 是真 stdout |', '|---|---|']
    for k in ('A__enter__stdout_is_real', 'B__enter__stdout_is_real',
              'A__exit__stdout_is_real', 'B__exit__stdout_is_real'):
        if k in obs:
            lines.append(f"| {k.replace('__', ' ')} | {obs[k]} |")
    lines += ['',
              '`contextlib.redirect_stdout` 交换的是**全局** `sys.stdout`，不是线程局部。',
              'B 进入时把 A 的 StringIO 存成自己的 old；A 先退出、恢复真 stdout（'
              '所以 B 结束**前**看到的还是真 stdout）；B 的 `__exit__` 又把 A 的 StringIO '
              f'写回去 —— **B 结束之后，进程的 stdout 是 `{aft["stdout_type"]}`**。',
              '',
              '后果：服务此后的所有日志写进一个无人读取的内存缓冲，表现为'
              '「跑完第二个 job 之后控制台再无输出」；缓冲只增不减，是内存泄漏。',
              '本脚本第一版就踩了这个坑：报告已算完，`print(text)` 却全进了那个 StringIO，'
              '终端一片空白 —— 这正是用户会看到的现象，只是更难归因。', '']

    # ---------- 判定 ----------
    p0 = []
    if wrong_dir:
        p0.append(f'正在运行的 job B 读到 `OUT = {obs.get("B__exit__out")}`，'
                  f'图落到了错误目录（应为 `{ENC}`）')
    if aft['OUT'] != b['OUT']:
        p0.append(f'`bm_real.OUT` 残留为 `{aft["OUT"]}`（原值 `{b["OUT"]}`）')
    if aft['KW_seed'] != b['KW_seed']:
        p0.append(f'`bm_real.KW["seed"]` 残留为 {aft["KW_seed"]}（原值 {b["KW_seed"]}）')
    if not aft['stdout_is_real']:
        p0.append(f'`sys.stdout` 残留为 `{aft["stdout_type"]}`')

    lines += ['## 判定', '']
    if p0:
        lines += ['**F-05 成立，P0。** 两个 `bmdrt_auto` job 重叠后，进程环境出现'
                  '**永久性**污染（只有重启进程才清）：', '']
        lines += [f'{i}. {x}；' for i, x in enumerate(p0, 1)]
        lines += ['',
                  '所以这不是「偶发串号」，而是**一次重叠之后，该进程后续所有结果都受影响**：'
                  '图落到 `figures/`、CLI 产物跟着面板跑、日志永久静默。',
                  '',
                  '触发面：用户开两个标签页、或连点两次「全自动拟合」，即可命中。'
                  '单 job 内多条谱是串行循环（`_run_fit` 遍历 ids），不触发。']
    else:
        lines += ['未检出污染。']

    lines += ['', '## 修复方向（仅记录，不在本次审查内改）', '',
              '1. **最小改动**：把 `bm_real.KW` / `bm_real.OUT` / stdout 重定向挪到'
              '**进程级互斥**下——一个模块级 `threading.Lock()`，整段 '
              '`try/finally` 包在锁里。代价：两个 `bmdrt_auto` job 串行化'
              '（本来就是 3000×1000×3 的重活，串行不会让单 job 变慢）。',
              '2. **根治**：`bm_real.run` 收 `kw` / `out` 显式参数，而不是读模块全局。'
              '但这是改内核接口，属于 §7 不做清单里的"不重构"，需单独立项。',
              '3. **stdout 单独处理**：即便加了锁，`redirect_stdout` 仍会吞掉其它线程的日志。'
              '更好的做法是给 `bm_real` 传一个 `verbose` 开关或 logging handler，'
              '而不是重定向全局 stdout。',
              '']

    text = '\n'.join(lines)
    sys.stdout = REAL_STDOUT          # 必须先恢复：实验组的 finally 已把它换成 StringIO
    print(text)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding='utf-8')
    return 1 if p0 else 0


if __name__ == '__main__':
    raise SystemExit(main())
