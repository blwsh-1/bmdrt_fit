# -*- coding: utf-8 -*-
"""X 族端到端：面板族选择 → 正式拟合 → 决策 → 电路图 → 导出 → 会话重载。"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(r'D:\bmdrt_fit')
OUT = ROOT / 'results' / 'x_family_validation'
OUT.mkdir(parents=True, exist_ok=True)
PORT = 8791
BASE = f'http://127.0.0.1:{PORT}'


def get(path, params=None):
    url = BASE + path + (('?' + urllib.parse.urlencode(params)) if params else '')
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.status, r.read()


def post(path, payload):
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.status, r.read()


def main():
    env = dict(os.environ, EIS_PANEL_PORT=str(PORT))
    proc = subprocess.Popen(
        [sys.executable, 'server.py'], cwd=str(ROOT / 'panel'), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = []
    checks = []
    try:
        ready = False
        for _ in range(40):
            try:
                st, body = get('/api/health')
                if st == 200:
                    ready = True
                    log.append('health: ' + body.decode('utf-8')[:200])
                    break
            except Exception:
                time.sleep(0.5)
        checks.append(dict(step='server_health', pass_=ready))

        st, body = get('/api/models')
        md = json.loads(body)
        fams = {f['key']: f for f in md.get('families', [])}
        x_models = [m['name'] for m in md.get('models', []) if m.get('family') == 'X']
        checks.append(dict(step='families_X_VX', pass_=('X' in fams and 'VX' in fams),
                           detail=sorted(fams)))
        checks.append(dict(step='api_models_x_count', pass_=len(x_models) == 36,
                           detail=len(x_models)))

        f = np.geomspace(0.1, 1e5, 61)
        z = 9 + 60 / (1 + (1j * 2 * np.pi * f * 0.1) ** 0.82) + 4 / np.sqrt(1j * 2 * np.pi * f)
        z = z - 1j * 0            # 负虚部，zim_sign=-1 由服务端还原
        csv = 'frequency_Hz,Zre_ohm,minus_Zim_ohm\n'
        csv += '\n'.join(f'{a:.8g},{b.real:.8g},{-b.imag:.8g}'
                         for a, b in zip(f, z)) + '\n'
        st, body = post('/api/import', {'files': [{
            'name': 'X_E2E_synthetic.csv',
            'b64': base64.b64encode(csv.encode()).decode(),
            'zim_sign': -1,
        }]})
        imp = json.loads(body)
        items = imp.get('items') or []
        sid = items[0].get('id') if items and items[0].get('ok') else None
        checks.append(dict(step='import_spectrum', pass_=bool(sid), detail=items[:1]))

        if sid:
            sel = ['X-PALL-K1-ZARC-W', 'X-QSER-K1-ZARC-Ws', 'X-RSER-K1-ZARC-Wo']
            st, body = post('/api/fit', {
                'ids': [sid], 'models': sel, 'n_starts': 6,
                'engine': 'ls', 'zim_sign': -1})
            fit = json.loads(body)
            job_id = fit.get('id')
            job = {}
            for _ in range(240):
                st, body = get('/api/job', {'id': job_id})
                job = (json.loads(body) or {}).get('job') or {}
                if job.get('state') in ('done', 'error', 'cancelled'):
                    break
                time.sleep(0.25)
            ok_fit = (bool(fit.get('ok')) and job.get('state') == 'done'
                      and sid in (job.get('results') or []))
            checks.append(dict(step='panel_fit_X', pass_=ok_fit,
                               detail={'ok': fit.get('ok'), 'state': job.get('state'),
                                       'done': job.get('done'),
                                       'errors': job.get('errors')}))
            rid = sid
            (OUT / 'x_e2e_fit_response.json').write_text(
                json.dumps({'sid': sid, 'job': job},
                           ensure_ascii=False, indent=1), encoding='utf-8')
            try:
                st, body = get('/api/candidates', {'id': rid})
                cand = json.loads(body)
            except Exception as e:
                st, cand = 404, {'ok': False, 'error': str(e)}
            checks.append(dict(step='candidate_rows', pass_=bool(cand.get('ok')),
                               detail={'n': len(cand.get('rows') or cand.get('candidates') or [])}))
            # 电路图：X 必须走 spec 通用画法，不从模型名硬画
            try:
                st, png = get('/api/plot', {'ids': rid, 'kind': 'circuit',
                                            'model': sel[1]})
                pdetail = {'status': st, 'bytes': len(png)}
            except Exception as e:
                st, png, pdetail = 404, b'', {'status': 404, 'error': str(e)}
            checks.append(dict(step='circuit_plot', pass_=(st == 200 and png[:8] == b'\x89PNG\r\n\x1a\n'),
                               detail=pdetail))
            st, body = post('/api/session/save', {'name': 'X_E2E_validation'})
            snap = json.loads(body)
            checks.append(dict(step='session_save', pass_=bool(snap.get('ok')),
                               detail=snap))
            st, body = post('/api/session/load',
                            {'name': snap.get('name')} if snap.get('ok') else {})
            reload = json.loads(body)
            checks.append(dict(step='session_reload', pass_=bool(reload.get('ok')),
                               detail=reload))
            st, blob = get('/api/export', {'ids': 'all', 'what': 'summary,params',
                                           'fmt': 'csv', 'header': '1'})
            checks.append(dict(step='export', pass_=(st == 200 and len(blob) > 50),
                               detail={'status': st, 'bytes': len(blob)}))
            (OUT / 'x_e2e_export.csv').write_bytes(blob)
    finally:
        try:
            proc.terminate()
            out, _ = proc.communicate(timeout=20)
            log.append('server_stdout_tail: ' + '\n'.join(out.splitlines()[-20:]))
        except Exception as e:
            proc.kill()
            log.append('server_terminate_error: ' + str(e))

    n_pass = sum(1 for c in checks if c['pass_'])
    report = dict(n_checks=len(checks), n_pass=n_pass, checks=checks, log=log)
    (OUT / 'x_e2e_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# X 族端到端调用链验证\n', f'{n_pass}/{len(checks)} 通过。\n',
             '| 步骤 | 结果 | 说明 |\n|---|---|---|\n']
    for c in checks:
        lines.append(f"| {c['step']} | {'PASS' if c['pass_'] else 'FAIL'} | "
                     f"{json.dumps(c.get('detail', ''), ensure_ascii=False)[:180]} |\n")
    (OUT / 'x_e2e_report.md').write_text(''.join(lines), encoding='utf-8')
    print('e2e', n_pass, '/', len(checks))


if __name__ == '__main__':
    main()
