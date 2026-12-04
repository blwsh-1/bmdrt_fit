# -*- coding: utf-8 -*-
"""N02：并发保存状态时的临时文件冲突。

20 个线程同时调 _save_state。修复前临时文件固定叫 state.tmp，会互相抢
（PermissionError / WinError 32），界面冒出「状态保存失败」的假告警；
修复后每次唯一命名 + 失败重试，应全部成功且落盘内容完整可解析。

用法：python -X utf8 -I tests_review/_n02fix.py <目标仓库目录>
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

TARGET = sys.argv[1] if len(sys.argv) > 1 else '.'
sys.path.insert(0, TARGET)
sys.path.insert(0, TARGET + '/panel')
import os  # noqa: E402
os.chdir(TARGET)
import server  # noqa: E402

home = Path(tempfile.mkdtemp())
server._STATE_FILE = home / 'state.json'
server.STATE['spectra'] = {f's{i}': {'id': f's{i}', 'name': f's{i}.csv',
                                     'data_hash': f'h{i}'} for i in range(30)}
server.STATE['results'] = {}
server.STATE['trash'] = {}
server.STATE['trash_dropped'] = 3

res = []
lock = threading.Lock()


def work():
    r = server._save_state()
    with lock:
        res.append(r)


ts = [threading.Thread(target=work) for _ in range(20)]
[t.start() for t in ts]
[t.join() for t in ts]

ok_n = sum(1 for ok, _ in res if ok)
errs = [e for ok, e in res if not ok]
print(f'目标={TARGET}')
print(f'20 次并发保存：成功 {ok_n}，失败 {len(errs)}')
for e in sorted(set(errs))[:3]:
    print(f'  失败样例：{e}')
leftover = [p.name for p in home.glob('*.tmp')]
print(f'残留临时文件：{leftover}')
try:
    d = json.loads((home / 'state.json').read_text(encoding='utf-8'))
    n = len(d.get('spectra') or {})
    print(f'落盘可解析：谱 {n} 条，trash_dropped={d.get("trash_dropped")}')
except Exception as e:
    n = -1
    print(f'落盘解析失败：{e}')

ok = ok_n == 20 and not leftover and n == 30
print('结论：' + ('通过' if ok else '失败'))
sys.exit(0 if ok else 1)
