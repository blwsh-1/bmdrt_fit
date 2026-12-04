# -*- coding: utf-8 -*-
"""T13：重复频率点。

1) 单元：merge_duplicate_freq 是否按 bm_real 同口径（组内 mean）合并，
   且 mask 的 index_map 正确；
2) 端到端：导入含重复频率的 CSV → notes 里必须写明合并了几组，
   点数变少、频率唯一；再用最小二乘拟合一次，确认拟合输入无重复点。

用法：python -X utf8 -I tests_review/_t13fix.py 8802 <目标仓库目录>
"""
import base64
import io
import json
import sys
import time
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8802
TARGET = sys.argv[2] if len(sys.argv) > 2 else '.'
URL = f'http://127.0.0.1:{PORT}'

sys.path.insert(0, TARGET)
import numpy as np  # noqa: E402
import spectrum_io  # noqa: E402


def call(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(URL + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


def main():
    out = io.StringIO()

    def say(*a):
        print(*a)
        print(*a, file=out)

    say('T13 重复频率点')
    say('=' * 56)

    # ---- 单元：与 bm_real 同口径 ----
    # 8 点、2 组重复（100 Hz×3、10 Hz×2）→ 合并后 5 个唯一频点，仍够拟合
    f = [100.0, 100.0, 100.0, 10.0, 10.0, 1.0, 0.1, 0.01]
    zr = [1.0, 3.0, 5.0, 10.0, 20.0, 30.0, 40.0, 45.0]
    zi = [-1.0, -3.0, -5.0, -10.0, -20.0, -30.0, -40.0, -45.0]
    f2, r2, i2, info = spectrum_io.merge_duplicate_freq(f, zr, zi)
    say(f'单元：输入 {info["n_in"]} 点 → 输出 {info["n_out"]} 点，'
        f'重复组 {info["dup_groups"]}，合并 {info["merged_points"]} 点')
    say(f'  频率 {list(f2)}  Zre {list(r2)}')
    say(f'  index_map {list(info["index_map"])}')
    unit_ok = (list(f2) == [100.0, 10.0, 1.0, 0.1, 0.01]
               and list(r2) == [3.0, 15.0, 30.0, 40.0, 45.0]
               and list(info['index_map']) == [0, 0, 0, 1, 1, 2, 3, 4])

    # ---- 端到端 ----
    call('/api/clear', {})          # 保证本次是首次导入，不会走判重分支
    csv = 'freq_Hz,Zre_ohm,Zim_ohm\n' + '\n'.join(
        f'{a},{b},{c}' for a, b, c in zip(f, zr, zi))
    d = call('/api/import', {'files': [{
        'name': 'dup_freq.csv', 'b64': base64.b64encode(csv.encode()).decode()}]})
    it = (d.get('items') or [{}])[0]
    say(f'导入 ok={it.get("ok")} id={it.get("id")} n={it.get("n")} '
        f'error={it.get("error")}')
    notes = it.get('notes') or []
    hit = [x for x in notes if '重复频率点' in x]
    say(f'  notes 里的重复点说明：{hit}')
    sid = it.get('id')

    # /api/spectra 不下发 f/zre/zim（只给元数据），用 n 字段核对存下来的点数
    sp = {s['id']: s for s in (call('/api/spectra').get('spectra') or [])}
    rec = sp.get(sid) or {}
    n_stored = rec.get('n')
    say(f'  存下来的点数 n={n_stored}（导入响应 n={it.get("n")}）')

    # ---- 拟合：确认输入已无重复点（fit_engine 的兜底不触发）----
    j = call('/api/fit', {'ids': [sid], 'models': ['V-K1-ZARC'],
                          'engine': 'ls', 'auto': False})
    jid = j.get('id')
    say(f'拟合任务 id={jid}')
    st = None
    for _ in range(120):
        time.sleep(0.5)
        st = call(f'/api/job?id={jid}').get('job') or {}
        if st.get('state') in ('done', 'error'):
            break
    say(f'  任务终态={st.get("state")} errors={st.get("errors")}')
    res = call('/api/results').get('results') or []
    row = next((r for r in res if r.get('id') == sid), {})
    say(f'  结果行 nmask={row.get("nmask")} chosen={row.get("chosen")} '
        f'rmse={row.get("rmse")}')

    ok = (unit_ok and it.get('ok') and not it.get('duplicate')
          and bool(hit) and it.get('n') == 5
          and n_stored == 5 and st.get('state') == 'done'
          and not st.get('errors'))
    say('=' * 56)
    say(f'结论：{"通过" if ok else "失败"}')
    with open('tests_review/t13_report.txt', 'w', encoding='utf-8') as fh:
        fh.write(out.getvalue())
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
