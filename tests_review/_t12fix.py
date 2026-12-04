# -*- coding: utf-8 -*-
"""T12：并发导入同名不同内容文件。

期望：两份都保留（key 冲突时自动加后缀），不能静默覆盖其中一份。
用法：python -I tests_review/_t12fix.py 8801
"""
import base64
import io
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8801
URL = f'http://127.0.0.1:{PORT}'


def csv_of(scale):
    f = [1e4, 3e3, 1e3, 3e2, 1e2, 3e1, 1e1, 3.0, 1.0]
    zre = [10.0 * scale + 50.0 / (1 + (1 / x) ** 2) for x in f]
    zim = [-50.0 * (1 / x) / (1 + (1 / x) ** 2) for x in f]
    return 'freq_Hz,Zre_ohm,Zim_ohm\n' + '\n'.join(
        f'{a},{b:.6f},{c:.6f}' for a, b, c in zip(f, zre, zim))


def post(payload):
    req = urllib.request.Request(URL + '/api/import',
                                 data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    out = io.StringIO()

    def say(*a):
        print(*a)
        print(*a, file=out)

    say('T12 并发同名导入  port=%d' % PORT)
    say('=' * 56)
    # 每轮两个同名不同内容，8 轮并发，放大竞态窗口
    jobs = []
    for i in range(8):
        # 每轮两份内容都唯一（用 scale 区分），否则同内容会按设计判重，
        # 测的就不是"同名冲突"了。
        for scale in (100.0 + 2 * i, 101.0 + 2 * i):
            body = csv_of(scale)
            jobs.append({'name': 'same_name.csv',
                         'b64': base64.b64encode(body.encode()).decode()})

    with ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(post, [{'files': [j]} for j in jobs]))

    ids, errs, dups = [], 0, 0
    for d in results:
        it = (d.get('items') or [{}])[0]
        if not it.get('ok'):
            errs += 1
        elif it.get('duplicate'):
            dups += 1
        else:
            ids.append(it.get('id'))
    uniq = sorted(set(ids))
    say(f'提交 16 次（8 对同名不同内容）')
    say(f'失败={errs}  判重跳过={dups}  新增 id={len(ids)}  去重后={len(uniq)}')
    say(f'ids: {uniq}')

    with urllib.request.urlopen(URL + '/api/spectra', timeout=10) as r:
        spectra = json.loads(r.read().decode())
    rows = spectra.get('spectra') or []
    rows = [s for s in rows if str(s.get('name')) == 'same_name.csv']
    hashes = {s.get('data_hash') for s in rows}
    say(f'服务端 same_name.csv 条数={len(rows)}  不同 data_hash={len(hashes)}')

    ok = (errs == 0 and dups == 0 and len(rows) == 16
          and len(hashes) == 16 and len(uniq) == 16)
    say('=' * 56)
    say(f'结论：{"通过" if ok else "失败"}')
    with open('tests_review/t12_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out.getvalue())
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
