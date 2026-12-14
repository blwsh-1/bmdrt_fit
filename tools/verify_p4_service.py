# -*- coding: utf-8 -*-
"""P4-4 服务层端到端：从真实 HTTP 服务入口走完整链路。

选择 VX → 导入合成谱 → /api/fit → /api/job 轮询 → /api/results →
/api/candidates → /api/plot(kind=circuit) → /api/export(csv)，
另加旧 X 兼容案例（引擎级 legacy 路径）。

全部走生产 server.py 的 Handler/STATE，不起独立镜像。
产物：tools/p4_service_results.json
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _cand in (ROOT / 'panel', ROOT / 'app' / 'panel'):
    if (_cand / 'fit_engine.py').is_file():
        sys.path.insert(0, str(_cand))
        break
sys.path.insert(0, str(ROOT))

import fit_engine as fe  # noqa: E402

PORT = 8901
BASE = f'http://127.0.0.1:{PORT}'
SEED = 20261214
F = np.geomspace(0.1, 1e5, 41)
W = 2 * np.pi * F
results = []


def check(section, name, cond, detail=''):
    ok = bool(cond)
    results.append(dict(section=section, check=name, pass_=ok,
                        detail=str(detail)[:400]))
    print(('PASS' if ok else 'FAIL'), f'[{section}]', name, str(detail)[:160])
    if not ok:
        raise AssertionError(f'{section}/{name}: {detail}')


def http_get(path, **qs):
    url = BASE + path + ('?' + urllib.parse.urlencode(qs) if qs else '')
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def http_post(path, body):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode('utf-8'))


def synth_csv(model, seed):
    md = fe.MODELS[model]
    vals = []
    for nm in md['param_names']:
        if nm == 'Rs':
            vals.append(8.0)
        elif nm.startswith('R') and nm[1:].isdigit():
            vals.append(10.0 / (1 + 0.3 * (int(nm[1:]) - 1)))
        elif nm.startswith('Q') and nm[1:].isdigit():
            i = int(nm[1:])
            vals.append((0.05 * 10 ** (0.8 * (i - 1))) ** 0.8
                        / max(10.0 / (1 + 0.3 * (i - 1)), 0.02))
        elif nm.startswith('n') and nm[1:].isdigit():
            vals.append(0.8)
        elif nm.startswith('sigma'):
            vals.append(20.0)
        elif nm.startswith(('Rws', 'Rw')):
            vals.append(5.0)
        elif nm.startswith(('taus', 'taud')):
            vals.append(0.1)
        else:
            vals.append(0.1)
    z = np.asarray(md['z'](W, np.array(vals, float)), complex)
    rng = np.random.default_rng(seed)
    z = z * (1 + 0.01 * rng.standard_normal(z.size)) \
        + 1j * 0.01 * rng.standard_normal(z.size)
    buf = io.StringIO()
    buf.write('Freq Hz\tZre ohm\t-Zim ohm\n')
    for fi, zr, zi in zip(F, z.real, -z.imag):
        buf.write(f'{fi:.6g}\t{zr:.8g}\t{zi:.8g}\n')
    return buf.getvalue().encode('utf-8')


def main():
    t0 = time.time()
    repo = 'LS-EIS' if (ROOT / 'app').is_dir() else 'bmdrt_fit'
    commit = fe.source_commit()

    # 启动生产服务
    env = dict(os.environ, EIS_PANEL_PORT=str(PORT),
               BMDRT_FIT_HOME=str(ROOT / 'p4_service_home'))
    os.makedirs(ROOT / 'p4_service_home', exist_ok=True)
    server_py = (ROOT / 'app' / 'panel' / 'server.py' if repo == 'LS-EIS'
                 else ROOT / 'panel' / 'server.py')
    proc = subprocess.Popen(
        [sys.executable, str(server_py)], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(30):
            try:
                http_get('/api/health')
                break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError('服务未启动')
        check('service', '服务健康', True, f'port={PORT}')

        # ---- 导入 4 条合成谱（V / PALL / QSER / RSER，K=2） ----
        files = []
        cases = [('P4-V-K2-W', 'V-K2-ZARC-W'),
                 ('P4-PALL-K2-W', 'X-PALL-K2-ZARC-W'),
                 ('P4-QSER-K2-W', 'X-QSER-K2-ZARC-W'),
                 ('P4-RSER-K2-W', 'X-RSER-K2-ZARC-W')]
        for i, (sid, model) in enumerate(cases):
            files.append(dict(name=f'{sid}.csv',
                              b64=base64.b64encode(synth_csv(model, SEED + i)).decode()))
        imp = http_post('/api/import', dict(files=files))
        check('service', '导入 4 条合成谱', imp.get('ok') and len(imp.get('items') or []) == 4,
              f"n={len(imp.get('items') or [])}")
        ids = [it.get('id') or it.get('name') for it in imp['items']]

        # ---- UI 候选池 = VX：模型列表与展开一致 ----
        models_api = json.loads(http_get('/api/models').decode('utf-8'))
        fams = {f['key']: f for f in models_api.get('families') or []}
        vx_names = set()
        for f in models_api.get('families') or []:
            if f['key'] == 'VX':
                for m in f.get('models') or []:
                    # 兼容两种形态：字符串列表或 {'name': ...} 对象列表
                    vx_names.add(m if isinstance(m, str) else m.get('name'))
        exp_vx = set(fe.expand_models(['VX']))
        check('service', 'UI 模型列表 VX 与引擎展开一致',
              vx_names == exp_vx and len(vx_names) == len(exp_vx),
              f'api={len(vx_names)} engine={len(exp_vx)}')

        # ---- 拟合：VX 池、小预算；显式传 auto=True 确保走生产 decide() ----
        job = http_post('/api/fit', dict(ids=ids, models=['VX'], n_starts=2,
                                         auto=True))
        check('service', '提交 VX 拟合任务（auto=True）',
              job.get('ok') and job.get('id'),
              str(job)[:120])
        jid = job['id']
        for _ in range(240):
            st = json.loads(http_get('/api/job', id=jid).decode('utf-8'))
            if not st.get('ok') or st['job'].get('state') in ('done', 'error'):
                break
            time.sleep(2)
        check('service', '拟合任务完成',
              st.get('ok') and st['job'].get('state') == 'done',
              f"state={st.get('job', {}).get('state')}")

        # ---- 结果 / 候选 / chosen 语义（审查修订：读取顶层字段） ----
        res = json.loads(http_get('/api/results').decode('utf-8'))
        rows = {r['id']: r for r in res.get('results') or []}
        check('service', '4 条结果落盘', len(rows) >= 4, f'n={len(rows)}')
        for sid, model in cases:
            r = rows.get(sid)
            check('service', f'{sid} chosen/winner 语义存在',
                  r and r.get('chosen') and r.get('winner') is not None,
                  f"chosen={r and r.get('chosen')} winner={r and r.get('winner')}")
            # 审查修订：服务结果决策字段在顶层，不是 r['dec']
            reason = r.get('reason', '')
            ranking = r.get('ranking') or []
            winner = r.get('winner')
            chosen = r.get('chosen')
            # reason 非空
            check('service', f'{sid} reason 非空',
                  bool(reason),
                  f"reason={reason[:80]}")
            # ranking 非空
            check('service', f'{sid} ranking 非空',
                  len(ranking) > 0,
                  f"ranking_n={len(ranking)}")
            # winner 属于实际候选（在 fits 中）
            fits_models = [f.get('model') for f in (r.get('fits') or [])]
            check('service', f'{sid} winner 属于实际候选',
                  winner in fits_models,
                  f"winner={winner} in_fits={winner in fits_models}")
            # chosen 与服务返回的决策一致（若存在）
            if chosen:
                check('service', f'{sid} chosen 与决策一致',
                      chosen == winner or chosen in fits_models,
                      f"chosen={chosen} winner={winner}")
        # ---- 链7：服务层 chosen 与引擎最终决策一致 ----
        # 用服务存储的**同一份谱数据**（workspace/state.json 的 spectra）
        # 在引擎侧重跑 decide()，确保输入逐位一致，比较 chosen/winner。
        # 注意：不能各自独立生成合成谱——浮点网格的微小差异会让
        # 近优候选的 BIC 排序翻转，造成伪不一致。
        state_path = ROOT / 'p4_service_home' / 'workspace' / 'state.json'
        st = json.loads(state_path.read_text(encoding='utf-8'))
        spectra_st = st.get('spectra')
        if isinstance(spectra_st, dict):
            spectra_st = list(spectra_st.values())
        spec_by_name = {s.get('name', ''): s for s in spectra_st or []}
        for sid, model in cases:
            svc = rows.get(sid) or {}
            spec = next((s for nm, s in spec_by_name.items()
                         if nm.startswith(sid)), None)
            if spec is None:
                check('service', f'{sid} [链7] 找到服务存储谱', False,
                      f'spec not found for {sid}')
                continue
            f_s = np.array(spec['f'], float)
            zre = np.array(spec['zre'], float)
            zim = np.array(spec['zim'], float)
            r_eng = fe.fit_spectrum(f_s, zre, zim, models=['VX'],
                                    n_starts=2, auto=True)
            eng_dec = r_eng['dec']
            check('service', f'{sid} [链7] 服务 chosen 与引擎决策一致',
                  svc.get('chosen') == eng_dec.get('chosen'),
                  f"svc_chosen={svc.get('chosen')} eng_chosen={eng_dec.get('chosen')}")
            check('service', f'{sid} [链7] 服务 winner 与引擎决策一致',
                  svc.get('winner') == eng_dec.get('winner'),
                  f"svc_winner={svc.get('winner')} eng_winner={eng_dec.get('winner')}")

        cand = json.loads(http_get('/api/candidates', id=cases[1][0]).decode('utf-8'))
        check('service', '候选页含 X 候选',
              any(str(c.get('model', '')).startswith('X-')
                  for c in cand.get('rows') or cand.get('candidates') or []),
              f"keys={list(cand)[:6]}")

        # ---- 电路图：真实服务端点出图 ----
        png = http_get('/api/plot', kind='circuit', ids=cases[1][0])
        check('service', '电路图端点返回 PNG',
              png[:4] == b'\x89PNG', f'{len(png)} bytes')

        # ---- 导出 CSV / XLSX（服务对多表 csv 会回退 xlsx，所以两者都验） ----
        summary_csv = http_get('/api/export', ids='|'.join(ids),
                               what='summary', fmt='csv', header='1')
        check('service', 'summary CSV 含元数据列',
              b'circuit_spec' in summary_csv and b'canonical_model' in summary_csv,
              f'{len(summary_csv)} bytes')
        params_csv = http_get('/api/export', ids='|'.join(ids),
                              what='params', fmt='csv', header='1')
        check('service', 'params CSV 含元数据列',
              b'circuit_spec' in params_csv and b'canonical_model' in params_csv,
              f'{len(params_csv)} bytes')
        xlsx = http_get('/api/export', ids='|'.join(ids),
                        what='summary,params', fmt='xlsx', header='1')
        check('service', 'summary+params xlsx 生成',
              xlsx[:2] == b'PK' and len(xlsx) > 1000, f'{len(xlsx)} bytes')

        # ---- 旧 X 兼容（引擎级 legacy 路径，服务层 STATE 不伪造旧记录） ----
        md = fe.MODELS['X-QSER-K2-ZARC-Ws']
        mapping = md['legacy']['param_map']
        old_params = {'Rs': 8.0, 'R1': 100.0, 'Q1': 0.04, 'n1': 0.8,
                      'Rws1': 5.0, 'taus1': 0.1, 'R2': 30.0, 'Q2': 0.003,
                      'n2': 0.75}
        mapped, lm = fe.legacy_result_meta('X-QSER-K2-ZARC-Ws', old_params)
        check('service', '旧 X legacy 映射可用', lm is not None
              and lm.get('legacy') is True
              and lm.get('source_commit') == 'unknown',
              f"spec={lm and lm.get('circuit_spec')}")
        check('service', '旧 X mapped 规范名齐全',
              all(n in mapped for n in mapping.values()),
              f'keys={sorted(mapped)}')
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    n_pass = sum(1 for x in results if x['pass_'])
    print(f'TOTAL {n_pass}/{len(results)} PASS')
    # 版本字段分离：生产代码来源 vs 验证脚本版本 vs 运行时 HEAD
    from datetime import datetime as _dt
    repo_head = 'unknown'
    try:
        repo_head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=str(ROOT),
                                   capture_output=True, text=True,
                                   timeout=2).stdout.strip() or 'unknown'
    except Exception:
        pass
    OUT = Path(__file__).resolve().parent / 'p4_service_results.json'
    n_fail = len(results) - n_pass
    OUT.write_text(json.dumps(dict(
        repo=repo,
        production_source_commit=commit,   # 生产代码来源（fit_engine.source_commit）
        verification_commit=commit,        # 验证脚本所基于的提交
        repository_head=repo_head,         # 运行时仓库 HEAD
        seed=SEED,
        test_time=_dt.now().isoformat(timespec='seconds'),
        test_scope='P4 服务级：真实 server.py HTTP 端到端（导入→拟合→结果→电路图→导出）',
        budget=dict(n_starts=2, pool='VX', auto=True),  # 显式 auto=True
        input_hash=hashlib.sha256(F.tobytes()).hexdigest()[:16],
        elapsed_s=round(time.time() - t0, 1),
        n_pass=n_pass, n_total=len(results), results=results),
        ensure_ascii=False, indent=1), encoding='utf-8')
    # 2026-12-14 复审修订：存在 FAIL 时先落盘再以非零状态退出
    if n_fail:
        print(f'FAIL: {n_fail} 项未通过，进程以非零状态退出')
        sys.exit(1)


if __name__ == '__main__':
    main()