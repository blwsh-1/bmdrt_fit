# -*- coding: utf-8 -*-
"""T12 单进程竞态：把锁窗口显式撑开，验证"同名不同内容"不再互相覆盖。

直接调 server._parse_upload（跳过 HTTP 层），在 _infer_cond_pot 里注入 0.3 s
延迟——修复前的代码在「查重出锁」与「写入进锁」之间正好要经过它，窗口被撑到
必现；修复后这段在锁外/锁内合并成一次原子操作，延迟不再产生竞态。

用法：python -I tests_review/_t12unit.py <目标仓库目录>
"""
import base64
import sys
import threading
import time

TARGET = sys.argv[1] if len(sys.argv) > 1 else '.'
sys.path.insert(0, TARGET)
sys.path.insert(0, TARGET + '/panel')

import os
os.chdir(TARGET)
import server  # noqa: E402

# 证据脚本不应碰到真实/共享的 state.json（同机可能还有服务在跑，会抢 state.tmp）。
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
server._STATE_FILE = Path(tempfile.mkdtemp()) / 'state.json'


def csv_of(scale):
    f = [1e4, 3e3, 1e3, 3e2, 1e2, 3e1, 1e1, 3.0, 1.0]
    zre = [10.0 * scale + 50.0 / (1 + (1 / x) ** 2) for x in f]
    zim = [-50.0 * (1 / x) / (1 + (1 / x) ** 2) for x in f]
    return 'freq_Hz,Zre_ohm,Zim_ohm\n' + '\n'.join(
        f'{a},{b:.6f},{c:.6f}' for a, b, c in zip(f, zre, zim))


orig = server._infer_cond_pot


def slow(*a, **k):
    time.sleep(0.3)
    return orig(*a, **k)


server._infer_cond_pot = slow
server.STATE['spectra'].clear()

payloads = [
    {'name': 'race.csv', 'b64': base64.b64encode(csv_of(7.0).encode()).decode()},
    {'name': 'race.csv', 'b64': base64.b64encode(csv_of(8.0).encode()).decode()},
]
res = [None, None]


def run(i):
    res[i] = server._parse_upload(payloads[i])


t0 = time.time()
ts = [threading.Thread(target=run, args=(i,)) for i in (0, 1)]
[t.start() for t in ts]
[t.join() for t in ts]

kept = {k: v.get('data_hash') for k, v in server.STATE['spectra'].items()}
print(f'目标={TARGET}')
print(f'返回 id: {[r.get("id") for r in res]}')
print(f'返回 ok: {[r.get("ok") for r in res]}')
print(f'STATE 保留 {len(kept)} 条, hash={sorted(kept.values())}')
print(f'耗时 {time.time() - t0:.2f}s')
ok = (len(kept) == 2 and len(set(kept.values())) == 2
      and len({r.get('id') for r in res}) == 2)
print('结论：' + ('通过' if ok else '失败（后写覆盖先写）'))
sys.exit(0 if ok else 1)
