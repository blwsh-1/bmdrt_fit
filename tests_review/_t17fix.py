# -*- coding: utf-8 -*-
"""T17：任务历史保留策略。

造 260 条已结束 + 2 条运行中/排队，调 _prune_jobs，检查：
1) 已结束只剩 MAX_JOBS 条；2) 运行中/排队一条不少；3) 丢的是最老的那批。

用法：python -X utf8 -I tests_review/_t17fix.py <目标仓库目录>
"""
import sys
import tempfile
import time
from pathlib import Path

TARGET = sys.argv[1] if len(sys.argv) > 1 else '.'
sys.path.insert(0, TARGET)
sys.path.insert(0, TARGET + '/panel')
import os  # noqa: E402
os.chdir(TARGET)
import server  # noqa: E402

server._STATE_FILE = Path(tempfile.mkdtemp()) / 'state.json'

base = time.time() - 10000
server.STATE['jobs'].clear()
for i in range(260):
    server.STATE['jobs'][f'old{i:03d}'] = dict(
        id=f'old{i:03d}', state='done', total=1, done=1,
        current='', errors=[], started=base + i)
server.STATE['jobs']['live'] = dict(id='live', state='running', total=3, done=1,
                                    current='x', errors=[], started=base + 1)
server.STATE['jobs']['queued'] = dict(id='queued', state='queued', total=3, done=0,
                                      current='', errors=[], started=base + 2)

before = len(server.STATE['jobs'])
dropped = server._prune_jobs()
after = len(server.STATE['jobs'])
ids = set(server.STATE['jobs'])

print(f'目标={TARGET}')
print(f'清理前 {before} 条（已结束 260 + 运行中/排队 2）')
print(f'prune 返回 dropped={dropped}，清理后 {after} 条')
print(f'运行中/排队是否保留: live={"live" in ids} queued={"queued" in ids}')
print(f'最老的 60 条是否已丢: old000={"old000" not in ids} old059={"old059" not in ids}')
print(f'最新的那条是否还在: old259={"old259" in ids}')

ok = (dropped == 60 and after == server.MAX_JOBS + 2
      and 'live' in ids and 'queued' in ids
      and 'old000' not in ids and 'old059' not in ids and 'old259' in ids)
print('结论：' + ('通过' if ok else '失败'))
sys.exit(0 if ok else 1)
