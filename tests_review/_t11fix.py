# -*- coding: utf-8 -*-
"""T11：回收站上限与「可全部撤销」文案的一致性。

导入 60 条 → 清空（回收站上限 50）→ 全部撤销。期望：
- /api/clear 报 removed=60、trash_n=50、trash_dropped=10
- /api/restore all 报 restored=50（不是 60）
- 恢复的是最近 50 条（s10..s59），最早 10 条确实丢了

用法：python -X utf8 -I tests_review/_t11fix.py 8802
"""
import base64
import io
import json
import sys
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8802
URL = f'http://127.0.0.1:{PORT}'


def call(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(URL + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def csv_of(k):
    f = [1e4, 3e3, 1e3, 3e2, 1e2, 3e1, 1e1, 3.0, 1.0]
    zre = [10.0 + k * 0.01 + 50.0 / (1 + (1 / x) ** 2) for x in f]
    zim = [-50.0 * (1 / x) / (1 + (1 / x) ** 2) for x in f]
    return 'freq_Hz,Zre_ohm,Zim_ohm\n' + '\n'.join(
        f'{a},{b:.6f},{c:.6f}' for a, b, c in zip(f, zre, zim))


def main():
    out = io.StringIO()

    def say(*a):
        print(*a)
        print(*a, file=out)

    say('T11 回收站上限与撤销  port=%d' % PORT)
    say('=' * 56)
    call('/api/clear', {})

    ids = []
    for i in range(60):
        d = call('/api/import', {'files': [{
            'name': f's{i:02d}.csv',
            'b64': base64.b64encode(csv_of(i).encode()).decode()}]})
        it = (d.get('items') or [{}])[0]
        if not it.get('ok'):
            say(f'导入 s{i:02d} 失败：{it.get("error")}')
            return 1
        ids.append(it.get('id'))
    say(f'导入 {len(ids)} 条：{ids[0]} … {ids[-1]}')

    d = call('/api/clear', {})
    say(f'清空返回 removed={d.get("removed")} trash_n={d.get("trash_n")} '
        f'trash_cap={d.get("trash_cap")} trash_dropped={d.get("trash_dropped")}')

    r = call('/api/restore', {'all': True})
    say(f'全部撤销返回 restored={r.get("restored")} '
        f'n_spectra={r.get("n_spectra")} trash_dropped={r.get("trash_dropped")}')

    sp = call('/api/spectra').get('spectra') or []
    got = {s['id'] for s in sp}
    lost = [i for i in ids[:10] if i not in got]
    kept = [i for i in ids[10:] if i in got]
    say(f'恢复后谱数={len(sp)}；最早 10 条中缺失={len(lost)}；'
        f'后 50 条中在库={len(kept)}')

    ok = (d.get('removed') == 60 and d.get('trash_n') == 50
          and d.get('trash_dropped') == 10
          and r.get('restored') == 50 and len(sp) == 50
          and len(lost) == 10 and len(kept) == 50)
    say('=' * 56)
    say(f'结论：{"通过" if ok else "失败"}')
    with open('tests_review/t11_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out.getvalue())
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
