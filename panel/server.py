# -*- coding: utf-8 -*-
"""批量 EIS 拟合面板（独立服务，端口 8766）。

启动：D:/dmdrt/env/Scripts/python.exe D:/bmdrt/panel/server.py
浏览器：http://127.0.0.1:8766

端点：
  GET  /                    面板
  GET  /api/models          可选电路（含 V/NA 族级候选）
  POST /api/import          批量导入（base64 文件列表，复用 spectrum_io.parse）
  GET  /api/spectra         已导入谱列表
  POST /api/fit             批量拟合（后台线程，返回 job id；models 可填 V/NA）
  GET  /api/job?id=         进度
  POST /api/job/cancel {id} 取消 job：不再开始下一条谱，已完成的结果保留
                            （单条谱内部不可中断，state 置 cancelled）
  GET  /api/results         结果表（参数 + 门判据）
  GET  /api/candidates?id=  候选模型页：全池候选 + AICc/Δ + 可辨识性判定
  GET  /api/plot?kind=&ids=&data=&fit=&order=
                            出图：fit / compare / bode（数据点+拟合可选）
                                  candall（一条谱的全部候选叠一张图）
                                  drt（DRTtools 同款 Gaussian-RBF，λ 自动/手动）
                                  tafel / rpol（模型无关特征对比）
  GET  /api/drtpeaks?ids=&drtlambda=&drtgrid=&drtlmode=&order=&drtL=
                            DRT 逐峰表：积分电阻/λ 敏感性/窗口边缘/内部峰
  GET  /api/drtpersist?ids=&nmc=&noise=&rel=&dex=&drtlmode=...
                            MC 峰持久性：噪声重采样下每个峰的再现率 +
                            τ 的 2.5–97.5% 区间 + 峰数分布 + 多出的峰数
                            （只读，不改结果；persistence 是条件概率，
                             必须连同 noise_model / noise_rel 一起解读）
  GET  /api/export?ids=&what=&fmt=&header=&fitall=&model=
                            导出：ids=all|a|b（| 分隔）；what=summary,params,
                            nyquist,bode,resid,drt,peaks,kk,rpol；fmt=xlsx|zip|csv；
                            header=1|0；fitall=1 连全部候选曲线一起导；
                            model=名字 只导该拟合线（不可采纳时默认改用 winner）
  GET  /api/session/list      列出 results/ 下的 JSON 会话快照
  POST /api/session/save      保存快照到 results/（谱+结果，JSON）
  POST /api/session/load      从 results/ 或上传的 JSON 恢复快照
  POST /api/restore {id}      撤销上一次谱删除（谱和结果一起放回）
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import re
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib.lines import Line2D
from matplotlib.transforms import Bbox

PANEL = Path(__file__).resolve().parent
ROOT = PANEL.parent
# P0（打包）：冻结后 __file__ 在只读的 _MEIPASS 里，可写数据必须落 launcher
# 注入的 BMDRT_FIT_HOME（便携=exe 同级 data\，安装=%LOCALAPPDATA%\bmdrt_fit）。
# 不设该变量（直接 python panel/server.py）→ WS/SNAP_DIR 与改动前逐位一致。
_HOME = os.environ.get('BMDRT_FIT_HOME')
WS = (Path(_HOME) / 'workspace') if _HOME else PANEL / 'workspace'
WS.mkdir(parents=True, exist_ok=True)
# 会话快照默认写数据根 results/，和拟合结果放一起；目录不存在时自动建。
SNAP_DIR = (Path(_HOME) / 'results') if _HOME else ROOT / 'results'
SNAP_DIR.mkdir(parents=True, exist_ok=True)
SNAP_PREFIX = 'session_'
SNAP_RE = re.compile(r'^session_(\d{8}_\d{6})_(\d+)sp_(\d+)res(?:_(.+))?\.json$')
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PANEL))

import spectrum_io
import figstyle as FS
plt = FS.plt        # 惰性 pyplot 代理（见 figstyle）：第一次真正画图才导入
from circuit_builder import build_circuit
from fit_engine import (fit_spectrum, MODEL_NAMES, MODEL_DESC, MODELS,
                        FAMILY_MODELS, FAMILY_LABELS, FAMILY_VISIBLE,
                        expand_models, adopt_gate, adopt_note,
                        mid_flank_note,
                        n_free_params as _fe_n_free_params,
                        _CAND_META as _fe_CAND_META,
                        _CAND_PARAM_RE as _fe_CAND_PARAM_RE)

# 出图样式全部交给 figstyle：这里只留"用哪套主题"的默认值。
# 原来这行是 plt.rcParams.update(font.family='Microsoft YaHei', size=10, dpi=130)，
# 等于把一套样式钉死成全局常量，想换只能改代码。现在换成主题表，运行时可选。
FS.set_theme('screen')

STATE = {'spectra': {}, 'jobs': {}, 'results': {}, 'plots': {}, 'trash': {},
         # 被上限挤掉的历史条数：累计值，用来在界面上说清「不是全都能放回」
         'trash_dropped': 0}
# RLock：_save_state 内部要对 STATE 做快照（with LOCK），而 /api/session/load
# 是在已持锁的情况下调 _save_warn 的——普通 Lock 会自锁死（2026-12-12 修）。
LOCK = threading.RLock()
# matplotlib 的 rc_context 是"改全局再改回来"，不是线程安全的。面板是
# ThreadingHTTPServer，两个请求同时出图会互相串样式（A 图的刻度方向跑到 B 图上）。
# 出图本身 ~0.1-0.3 s，串行化的代价可以接受，换来的是不会出现"偶发的怪图"。
PLOT_LOCK = threading.Lock()
# 自定义电路注册到全局 MODELS 的键名固定为 CUSTOM；用一把锁把「注册→拟合→
# 清理」串起来，避免两个自定义 job 互相覆盖对方的电路串。
CUSTOM_LOCK = threading.Lock()
#: 请求体上限。导入是 base64 后的 xlsx，单个 12 MB 的文件 base64 后约 16 MB；
#: 一次拖三个已到极限。64 MB 足够，超出在读之前就拒（T15）。
MAX_BODY = 64 * 1024 * 1024
#: 任务历史保留上限（只算已结束的）。运行中/排队的一条都不删（T17）。
MAX_JOBS = 200
_JOB_LIVE = ('queued', 'running')
#: 回收站上限。界面文案必须与它一致：超过就先丢最老的（T11）。
TRASH_MAX = 50
SAFE = re.compile(r'^[A-Za-z0-9_\-\u4e00-\u9fff\.,\s\(\)\[\]]+$')

# --------------------------------------------------------------------------
# 持久化：谱与结果落盘 workspace/state.json，重启面板不再丢。
# 此前重启要重新导入 xlsx 并重跑拟合；jobs/plots 是过程态，不落盘。
# --------------------------------------------------------------------------
_STATE_FILE = WS / 'state.json'


def _save_state():
    """落盘会话状态；T08：返回 (ok, err)，调用方必须把失败透出给前端，
    不能内存改了就当成功。原子替换保证失败时旧档完整。"""
    tmp = None
    try:
        # 2026-12-12：先在锁内做浅拷贝再序列化。json.dumps 会遍历字典，而本函数
        # 在作业线程（_save_warn）与 HTTP 线程里都会调，另一边可能正增删谱/结果
        # → RuntimeError: dictionary changed size during iteration，被 except 吞成
        # 「状态持久化失败（重启后会丢）」：用户看到假告警，而这次改动确实没落盘。
        # 浅拷贝足够：所有写操作都是整体替换 dict 的条目，不在原 dict 上原地改。
        with LOCK:
            data = {'spectra': dict(STATE['spectra']),
                    'results': dict(STATE['results']),
                    'trash': dict(STATE.get('trash') or {}),
                    'trash_dropped': int(STATE.get('trash_dropped') or 0)}
        # 临时文件名必须每次唯一：以前固定叫 state.tmp，两个请求同时保存时
        # 一个正在写、另一个已经 replace，直接 PermissionError（WinError 32），
        # 界面就冒出「状态保存失败」的假告警。用 uuid 分开各写各的。
        tmp = _STATE_FILE.with_name(f'state.{uuid.uuid4().hex[:8]}.tmp')
        tmp.write_text(json.dumps(_finite(data), ensure_ascii=False),
                       encoding='utf-8')
        # Windows 上 replace 目标被别的句柄占用（并发保存/杀软扫描）会失败，
        # 短暂重试几次即可；失败也不影响旧档（原子替换）。
        last = None
        for i in range(5):
            try:
                os.replace(tmp, _STATE_FILE)
                return True, None
            except OSError as e:
                last = e
                time.sleep(0.05 * (i + 1))
        raise last
    except Exception as e:                # pragma: no cover
        print(f'[state] 保存失败：{type(e).__name__}: {e}', flush=True)
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
        return False, f'{type(e).__name__}: {e}'


def _save_warn():
    """调用 _save_state 并把失败转成响应字段（T08）：内存改了但没落盘，
    必须让前端知道——否则用户以为重启后还在，实际会丢。"""
    ok, err = _save_state()
    return None if ok else err


def _snap_check_spectra(sp):
    """T09：快照谱图结构校验。逐条查：f/zre/zim 是等长数组、≥4 点、
    全有限、f>0、mask 下标合法。返回 (clean, errors)，errors 非空时
    调用方必须整体拒绝——replace 是破坏性操作，坏数据绝不能先清状态
    再灌进来。面板自己导出的快照恒通过。"""
    clean, errs = {}, []
    for k, v in sp.items():
        if not isinstance(k, str) or not k or len(k) > 80:
            errs.append(f'谱 ID 非法：{str(k)[:30]!r}')
            continue
        if not isinstance(v, dict):
            errs.append(f'{k}: 不是对象')
            continue
        f, zre, zim = v.get('f'), v.get('zre'), v.get('zim')
        if not all(isinstance(a, list) for a in (f, zre, zim)):
            errs.append(f'{k}: f/zre/zim 必须都是数组')
            continue
        if not (len(f) == len(zre) == len(zim)):
            errs.append(f'{k}: 数组长度不一致（f={len(f)} zre={len(zre)} '
                        f'zim={len(zim)}）')
            continue
        if len(f) < 4:
            errs.append(f'{k}: 频点不足 4 个')
            continue
        bad = False
        for x in f:
            if not isinstance(x, (int, float)) or isinstance(x, bool) \
                    or not math.isfinite(x) or x <= 0:
                bad = True
                break
        if bad:
            errs.append(f'{k}: 频率含非数值/非有限/≤0')
            continue
        for arr in (zre, zim):
            if any(not isinstance(x, (int, float)) or isinstance(x, bool)
                   or not math.isfinite(x) for x in arr):
                errs.append(f'{k}: 阻抗含非数值或非有限值')
                bad = True
                break
        if bad:
            continue
        # T13：旧快照可能带着重复频率点（面板以前不去重）。这里合并掉，
        # 并把 mask 下标按 index_map 重映射——先合并再校验 mask，否则长度对不上。
        f2, zre2, zim2, dup = spectrum_io.merge_duplicate_freq(f, zre, zim)
        if dup['dup_groups']:
            v = dict(v)
            v['f'] = [float(x) for x in f2]
            v['zre'] = [float(x) for x in zre2]
            v['zim'] = [float(x) for x in zim2]
            m0 = v.get('mask')
            if isinstance(m0, list) and all(
                    isinstance(i, int) and not isinstance(i, bool)
                    and 0 <= i < len(f) for i in m0):
                v['mask'] = sorted({int(dup['index_map'][i]) for i in m0})
            v['notes'] = list(v.get('notes') or []) + [
                f"载入快照时合并重复频率点 {dup['dup_groups']} 组"
                f"（{dup['merged_points']} 点），与 bm_real 同口径取平均"]
            f = v['f']
        m = v.get('mask')
        if m is not None and (not isinstance(m, list)
                              or any(not isinstance(i, int) or isinstance(i, bool)
                                     or i < 0 or i >= len(f) for i in m)):
            errs.append(f'{k}: mask 下标非法')
            continue
        clean[k] = v
    return clean, errs


def _normalize_diffusion_bmd(results: dict) -> int:
    """旧数据兼容：2026-12 前快照的 params.diffusion_bmd 用内核旧名 "Ws"
    表示半无限（与拓扑层 Ws=透射撞名）。载入时统一改写成 "Winf"，只动内存
    不改写已存文件。返回改写的候选条数。params.diffusion 是面板口径，不动。"""
    n = 0
    for rec in results.values():
        for fit in (rec.get('fits') or []):
            p = fit.get('params') if isinstance(fit, dict) else None
            if isinstance(p, dict) and p.get('diffusion_bmd') == 'Ws':
                p['diffusion_bmd'] = 'Winf'
                n += 1
    return n


def _rebase_bic_weighted(results: dict) -> int:
    """旧数据兼容：把落盘的 LS 口径 BIC 改算成**加权** RSS 口径。

    2026-12 之前的 `fit_one` 用 `bic = n·ln(2·cost/n) + k·ln n`，其中
    `2·cost = Σ|Zm−Z|²/|Z|²` 已经是加权 RSS，但公式只在 |Z|≡1 时才等于
    「加权 RSS 的标准 BIC」。真实谱 |Z| 跨 10¹–10³ Ω，两种写法相差
        Δ = n·ln(mean|Z|²)
    对同一条谱的所有候选是**同一个平移**，因此不改变谁赢，却让 BIC 列与
    Rwp_w 列（`Σ|e/|Z||/Σ|1|`，权重项恰好就是加权 RSS）对不上账。

    修复版在 `fit_one` 里已直接按加权口径算；这里只处理**已存在的旧结果**。
    scale 从落盘的两个量反推（两者同源同一个加权残差）：
        rmse   = √(RSS/N̄) / √(mean|Z|²)      （无量纲，已归一）
        rwp_w% = √(RSS_w/N̄) · 100
    故 RSS_w/RSS = (rwp_w/100/rmse)²，新旧差 Δ = n·ln(RSS_w/RSS)
       Δ = 2n·ln(rwp_w / (100·rmse))
    n 取该谱实际点数×2。只动内存，不回写文件。返回改写的候选条数。
    """
    n = 0
    for rec in results.values():
        N = len(rec.get('f') or [])
        nn = 2 * N
        if not nn or not isinstance(rec.get('fits'), list):
            continue
        for fit in rec['fits']:
            if not isinstance(fit, dict):
                continue
            b, rm, rw = fit.get('bic'), fit.get('rmse'), fit.get('rwp_w')
            # BIC 通常是负数（n·ln(RSS/n)，RSS≪n），只有 rmse/rwp_w 必须 >0。
            if not all(isinstance(x, (int, float)) and np.isfinite(x)
                       for x in (b, rm, rw)):
                continue
            if not (rm > 0 and rw > 0):
                continue
            if fit.get('_bic_w_fixed'):
                continue
            delta = 2.0 * nn * math.log(rw / (100.0 * rm))
            fit['bic'] = float(b) + delta
            fit['_bic_w_fixed'] = True
            n += 1
    return n


def _load_state():
    """启动时恢复上次会话。坏文件直接忽略，面板照常空启动。"""
    if not _STATE_FILE.exists():
        return
    try:
        data = json.loads(_STATE_FILE.read_text(encoding='utf-8'))
        sp = data.get('spectra') or {}
        # T13：旧 state.json 可能是去重前写入的。恢复时合并一次并写进 notes，
        # 保证"拟合输入里没有重复点"对所有入口都成立。
        for _k, _v in list(sp.items()):
            try:
                _f2, _r2, _i2, _d = spectrum_io.merge_duplicate_freq(
                    _v.get('f') or [], _v.get('zre') or [], _v.get('zim') or [])
            except Exception:
                continue
            if _d['dup_groups']:
                _v = dict(_v)
                _v['f'] = [float(x) for x in _f2]
                _v['zre'] = [float(x) for x in _r2]
                _v['zim'] = [float(x) for x in _i2]
                _v['notes'] = list(_v.get('notes') or []) + [
                    f"启动恢复时合并重复频率点 {_d['dup_groups']} 组"
                    f"（{_d['merged_points']} 点），与 bm_real 同口径取平均"]
                sp[_k] = _v
        with LOCK:
            STATE['spectra'].update(sp)
            rs_nd = data.get('results') or {}
            _n = _normalize_diffusion_bmd(rs_nd)
            if _n:
                print(f'[state] 旧扩散名归一化：{_n} 个候选 diffusion_bmd Ws→Winf',
                      flush=True)
            STATE['results'].update(rs_nd)
            _bw = _rebase_bic_weighted(rs_nd)
            if _bw:
                print(f'[state] 旧结果 BIC 改算为加权重标口径：{_bw} 个候选',
                      flush=True)
            STATE['trash'].update(data.get('trash') or {})
            STATE['trash_dropped'] = int(data.get('trash_dropped') or 0)
        print(f'[state] 已恢复 {len(STATE["spectra"])} 条谱、'
              f'{len(STATE["results"])} 条结果、'
              f'{len(STATE["trash"])} 条回收站', flush=True)
    except Exception as e:                # pragma: no cover
        print(f'[state] 恢复失败：{type(e).__name__}: {e}', flush=True)


_load_state()


# --------------------------------------------------------------------------
# 会话快照：谱 + 结果原样写 JSON，默认落 results/，可整包回灌。
# 文件名带时间/谱数/结果数，列表接口只读文件名，不必每次解析几十 MB 的 JSON。
# --------------------------------------------------------------------------
def _snapshot_payload():
    with LOCK:
        spectra = dict(STATE['spectra'])
        results = dict(STATE['results'])
    return {'format': 'eis-session', 'version': 1,
            'saved_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'n_spectra': len(spectra), 'n_results': len(results),
            'spectra': spectra, 'results': results}


def _snap_name(nsp, nres):
    return (f'{SNAP_PREFIX}{time.strftime("%Y%m%d_%H%M%S")}'
            f'_{nsp}sp_{nres}res.json')


def _snap_rows():
    rows = []
    for p in sorted(SNAP_DIR.glob(SNAP_PREFIX + '*.json'), reverse=True):
        m = SNAP_RE.match(p.name)
        if not m:
            continue
        ts = m.group(1)
        rows.append({
            'name': p.name, 'path': str(p), 'size': p.stat().st_size,
            'saved_at': (f'{ts[:4]}-{ts[4:6]}-{ts[6:8]} '
                         f'{ts[9:11]}:{ts[11:13]}:{ts[13:15]}'),
            'n_spectra': int(m.group(2)), 'n_results': int(m.group(3))})
    return rows


def _prune_jobs():
    """丢掉最老的已结束任务，只留 MAX_JOBS 条历史。调用方必须已持 LOCK。

    T17：旧实现从不清理，STATE['jobs'] 单调增长（jobs 不落盘，重启才清空）。
    只在新建任务时触发一次，代价可忽略。state 不是 queued/running 的一律视为
    已结束；运行中/排队的一条都不动，避免「刚提交就查不到」。
    """
    done = [(j.get('started') or 0.0, jid)
            for jid, j in STATE['jobs'].items()
            if j.get('state') not in _JOB_LIVE]
    if len(done) <= MAX_JOBS:
        return 0
    done.sort()
    drop = done[:len(done) - MAX_JOBS]
    for _, jid in drop:
        STATE['jobs'].pop(jid, None)
    return len(drop)


def _trash_put(sid, spec, result):
    """谱删除先入回收站（最多 TRASH_MAX 条），让「撤销」 survive 面板重启。

    T11：超限时丢最老的一条，并把计数累加到 trash_dropped。界面上不能再说
    「可一次放回全部」——放回的永远只是最近 TRASH_MAX 条，这个数字要能报出来。
    """
    STATE['trash'][sid] = {'spectrum': spec, 'result': result,
                           'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    while len(STATE['trash']) > TRASH_MAX:
        STATE['trash'].pop(next(iter(STATE['trash'])))
        STATE['trash_dropped'] = int(STATE.get('trash_dropped') or 0) + 1


_BOOT_TS = time.time()


def _server_rev():
    """本进程的启动时间——真正代表「现在跑的是哪一版代码」。

    之前这里报的是 server.py 的 mtime，于是旧进程也显示最新时间，看起来像
    已经重启过，实际加载的仍是老逻辑（典型症状：页面有 KK 页，点下去 404
    「未知端点」）。改成进程启动时间后，和文件 mtime 一比就能看出该不该重启。
    """
    import datetime as _dt
    return _dt.datetime.fromtimestamp(_BOOT_TS).strftime('%m-%d %H:%M:%S')


def _code_mtime():
    """本进程加载的 .py 里最新的磁盘 mtime（server + 同目录模块）。

    只看 server.py 会漏掉 export_data.py / fit_engine.py / circuit_draw.py
    这类同目录模块：改了它们不重启，进程里仍是旧代码，页面却看不出来。
    """
    newest = 0.0
    for p in (Path(__file__),) + tuple(PANEL.glob('*.py')):
        try:
            newest = max(newest, p.stat().st_mtime)
        except Exception:
            pass
    return newest


def _file_rev():
    """代码文件在磁盘上的最后修改时间。"""
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(
            _code_mtime()).strftime('%m-%d %H:%M:%S')
    except Exception:                    # pragma: no cover
        return '?'


def _is_stale():
    """磁盘文件比进程新 = 改了代码没重启，进程里跑的还是旧逻辑。"""
    return _code_mtime() > _BOOT_TS + 1


def _finite(o):
    """出 JSON 前把 inf / nan 换成 None。

    `json.dumps` 默认把 inf 写成字面量 `Infinity`，而**浏览器的 `JSON.parse`
    会直接拒绝整个响应**。表现是「拟合跑完了，但结果表还是空、图也不画」，
    而且前端连错误都显示不出来——parse 在 .then 之前就抛了。
    实测某条 OER 谱上 K3/K4 不收敛，`rmse` 成 inf，整页就哑了。

    转 None 之后前端按 '—' 显示，其余字段照常。
    """
    if isinstance(o, bool) or o is None or isinstance(o, str):
        return o
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, (int, np.integer)):
        return int(o)
    if isinstance(o, np.floating):
        v = float(o)
        return v if np.isfinite(v) else None
    if isinstance(o, np.ndarray):
        return [_finite(v) for v in o.tolist()]
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [_finite(v) for v in o]
    return o


def _round_sig(x, sig=6):
    """按有效数字取整。参数跨 1e-12~1e7 量级，固定 6 位小数会把 62 nH 的 L
    显示成 0（看着像「加了 L 但 L=0 还拟合得更好」）。"""
    x = float(x)
    if x == 0.0 or not np.isfinite(x):
        return x
    return float('%.*g' % (sig, x))


def _safe_name(s):
    return bool(SAFE.match(s or '')) and '..' not in (s or '')


def _parse_upload(payload: dict) -> dict:
    """payload: {name, b64, zim_sign, xlsx_sheet} → 解析后的谱。"""
    name = payload.get('name') or 'spectrum'
    if not _safe_name(name):
        return {'ok': False, 'error': f'非法文件名：{name}'}
    try:
        raw = base64.b64decode(payload.get('b64') or '')
    except Exception as e:
        return {'ok': False, 'error': f'base64 解码失败：{e}'}
    tmp = WS / ('upload_' + uuid.uuid4().hex[:8] + Path(name).suffix)
    tmp.write_bytes(raw)
    try:
        p = spectrum_io.parse(tmp, sheet=payload.get('xlsx_sheet') or None)
        notes = list(p.notes)
        if p.kind == '|Z|/phase':
            mag, ph = p.v1, p.v2
            # T01 修复：单位判定统一走 spectrum_io.phase_unit（列名标记 >
            # 值域硬规则，判不出报错不猜）。旧判据 `max|ph|<=360 即度制`
            # 把弧度谱（max|ph|≤π）误当角度再 deg2rad 一遍，Zre 偏差可达
            # 数欧姆。payload 可选 phase_unit='deg'/'rad' 显式指定。
            forced = str(payload.get('phase_unit') or '').lower().strip()
            if forced not in ('deg', 'rad'):
                forced = ''
            unit = forced or spectrum_io.phase_unit(ph, p.phase_name)
            if unit is None:
                return {'ok': False,
                        'error': f'相位单位判不出来（列名 {p.phase_name!r} 无 '
                                 f'deg/rad，数值又都 ≤π，度/弧度皆可能）。'
                                 f'请重导并在界面选择相位单位（度/弧度），'
                                 f'或把表头改成 phase_deg / phase_rad。'}
            rad = np.deg2rad(ph) if unit == 'deg' else ph
            zre, zim = mag*np.cos(rad), mag*np.sin(rad)
            src = '（手动指定）' if forced else '（按列名/值域判定）'
            notes.append(f'|Z|/phase → Zre/Zim（相位按{"度" if unit == "deg" else "弧度"}）{src}')
        else:
            zre, zim = p.v1, p.v2
        # 自动判号与 dmdrt/bm_real.load_spectrum 同口径：
        # Im Z 几乎全为正（>=98%）说明导出的是 -Im 绘图量，取共轭还原。
        raw_sign = payload.get('zim_sign', 'auto')
        finite = np.isfinite(zim)
        pos_frac = float(np.mean(zim[finite] > 0)) if finite.any() else 0.0
        if raw_sign in ('auto', '', None, 0, '0'):
            sign = -1 if pos_frac >= 0.98 else 1
            notes.append(f'自动判号：Im>0 占 {pos_frac:.0%} → '
                         + ('取反（原列为 −Z"）' if sign == -1 else '保持原符号'))
        else:
            try:
                sign = int(raw_sign)
            except (TypeError, ValueError):
                sign = 1
            if sign not in (1, -1):
                sign = 1
            notes.append('手动指定虚部符号' + ('（取反）' if sign == -1 else ''))
        z = zre + 1j*zim*sign
        ok = np.isfinite(p.f).all() and np.isfinite(z.real).all() and np.isfinite(z.imag).all()
        if not ok or len(p.f) < 4 or np.any(p.f <= 0):
            return {'ok': False, 'error': '频率/阻抗含非有限值或频点不足 4 个'}
        # T13：重复频率点在这里合并，和 bm_real / fit_store 同口径（组内取平均）。
        # 以前面板只 argsort，重复点按两次权重进残差，同一份文件在面板与命令行
        # 结果不同，且界面上完全看不出来。合并放在原始校验之后：先按文件本身的
        # 点数判"够不够"，再合并；合并后不够 4 点时单独报，别混成"频点不足"。
        p.f, zre, zim, _dup = spectrum_io.merge_duplicate_freq(p.f, zre, zim)
        if _dup['dup_groups']:
            notes.append(f"重复频率点 {_dup['dup_groups']} 组"
                         f"（合并 {_dup['merged_points']} 点）已按 bm_real "
                         f"同口径取平均")
            if p.f.size < 4:
                return {'ok': False,
                        'error': f'合并 {_dup["merged_points"]} 个重复频率点后'
                                 f'只剩 {p.f.size} 点，至少要 4 个'}
            z = zre + 1j*zim*sign
        data_hash = hashlib.md5(
            np.ascontiguousarray(p.f, float).tobytes()
            + np.ascontiguousarray(z.real, float).tobytes()
            + np.ascontiguousarray(z.imag, float).tobytes()).hexdigest()[:16]
        # T12：去重判定、stem 冲突判定、写入必须在同一把锁里完成。
        # 旧写法是「锁内查重 → 出锁算 key → 再进锁写入」，两个同名不同内容的
        # 请求会各自看到 stem 不存在、算出同一个 key，后写的静默覆盖先写的。
        cond0, pot0 = _infer_cond_pot(name)
        cur0 = _infer_current(name)
        stem = Path(name).stem
        rec_common = dict(name=name, f=p.f.tolist(), zre=z.real.tolist(),
                          zim=z.imag.tolist(), kind=p.kind, sign=sign,
                          notes=notes, data_hash=data_hash,
                          condition=cond0,
                          current_mA=(float(cur0) if np.isfinite(cur0) else None),
                          potential_V=(float(pot0) if np.isfinite(pot0) else None),
                          im_pos_frac=round(pos_frac, 4),
                          n=len(p.f), fmin=float(p.f.min()),
                          fmax=float(p.f.max()),
                          zmin=float(abs(z).min()), zmax=float(abs(z).max()))
        with LOCK:
            dup = next((sid for sid, s in STATE['spectra'].items()
                        if s.get('data_hash') == data_hash), None)
            if dup:
                return {'ok': True, 'id': dup, 'duplicate': True,
                        'notes': notes + ['内容重复，已跳过（沿用首次导入）']}
            key = stem
            while key in STATE['spectra']:
                key = f'{stem}_{uuid.uuid4().hex[:4]}'
            rec = dict(rec_common, id=key)
            STATE['spectra'][key] = rec
        sw = _save_warn()
        return {'ok': True, 'id': key, 'n': rec['n'], 'notes': notes,
                **({'persist_error': sw} if sw else {})}
    except Exception as e:
        return {'ok': False, 'error': f'{type(e).__name__}: {e}'}
    finally:
        try: tmp.unlink()
        except Exception: pass


def _run_fit(job_id, ids, models, n_starts, auto, engine='ls', bayes=None,
             allow_extrapolate=False, custom=None):
    if custom and engine == 'bayes':
        # 贝叶斯走 bm_top.fit_topo，直接吃电路串，不需要往 MODELS 里注册；
        # 注册了反而会和 CUSTOM_LOCK 抢同一把锁。
        _run_fit_inner(job_id, ids, models, n_starts, auto, engine, bayes,
                       allow_extrapolate, custom_spec=custom['spec'])
        return
    if custom:
        # 自定义电路：临时注册成 MODELS['CUSTOM']，整轮拟合持锁，结束后删除。
        with CUSTOM_LOCK:
            MODELS['CUSTOM'] = build_circuit(
                custom['spec'], description='自定义电路',
                n_max=float(custom.get('n_max', 1.0)),
                neg_r=bool(custom.get('neg_r', False)))
            try:
                _run_fit_inner(job_id, ids, models, n_starts, auto, engine,
                               bayes, allow_extrapolate,
                               custom_spec=custom['spec'])
            finally:
                MODELS.pop('CUSTOM', None)
        return
    _run_fit_inner(job_id, ids, models, n_starts, auto, engine, bayes,
                   allow_extrapolate)


def _run_fit_inner(job_id, ids, models, n_starts, auto, engine='ls', bayes=None,
                   allow_extrapolate=False, custom_spec=None):
    cancelled = False
    # 谱内子进度回调：拟合线程每跑完一个起点就调一次，直接写进 job。
    # 以前前端只能拿「完成几条」，单条谱跑十几秒时进度条只能靠固定节拍的
    # 假爬升顶着（400 ms 涨 0.5%），看着像卡死；现在有真值了。
    # 只在变化够大时才写，避免几千次起点把 LOCK 抢得太频繁。
    _prog_state = {'last': -1.0}

    def _progress(frac, model='', k=0, kt=0):
        try:
            f = float(frac)
        except (TypeError, ValueError):
            return
        if model and _prog_state['last'] >= 0 and f - _prog_state['last'] < 0.01 \
                and f < 1.0:
            return
        _prog_state['last'] = f
        with LOCK:
            j = STATE['jobs'].get(job_id)
            if j is not None:
                j['sub'] = round(f, 4)
                j['cur_model'] = str(model or '')
                j['cur_start'] = int(k)
                j['cur_starts'] = int(kt)
                j['updated'] = time.time()

    try:
        with LOCK:
            STATE['jobs'][job_id]['state'] = 'running'
            STATE['jobs'][job_id]['total'] = len(ids)
        done = []
        for i, sid in enumerate(ids):
            # 取消只在**谱与谱之间**生效：单条谱内部的 LS 多起点 / NUTS 采样
            # 没有中断点，硬杀会留下半截结果。所以这里查到标志就停在这一条
            # 之前，已完成的结果原样保留，done 报实际完成数而不是 total。
            with LOCK:
                if STATE['jobs'][job_id].get('cancel'):
                    cancelled = True
            if cancelled:
                break
            with LOCK:
                rec = STATE['spectra'].get(sid)
            if rec is None:
                continue
            # 每条谱开始时把子进度清零，前端 (done+sub)/total 才连续
            _prog_state['last'] = -1.0
            with LOCK:
                j = STATE['jobs'].get(job_id)
                if j is not None:
                    j['sub'] = 0.0
                    j['cur_model'] = ''
                    j['cur_start'] = 0
                    j['cur_starts'] = 0
            try:
                _mask = rec.get('mask') or []
                # T05–T07：记录启动时的输入版本（数据 hash + mask）。完成时
                # 谱已删 → 丢弃不写回；输入变了 → 写回但标过期，不伪装成
                # 当前谱的结果。
                _dh0 = rec.get('data_hash') or ''
                out = fit_spectrum(np.array(rec['f']), np.array(rec['zre']),
                                   np.array(rec['zim']), models=models,
                                   n_starts=n_starts, auto=auto,
                                   engine=engine, bayes=bayes,
                                   allow_extrapolate=allow_extrapolate,
                                   custom=custom_spec, mask=_mask,
                                   progress=_progress)
                fit_rows, zfits, zfits_plot = [], {}, {}
                # 密网格出图：最小二乘的 zmodel 只算在实测频点上，61 个点连成
                # 折线看着"不平滑"（不是模型问题，是画法问题）。这里在频窗内重采样
                # 1200 点，图线才顺；数据点仍用原始频率。
                # 400 点不够：logspace 按频率均匀，而 Nyquist 弧长在低频端急剧
                # 增大（0.7V 弧尾未闭合时尤甚），0.1–0.13 Hz 只剩几个点、单段
                # 弧长上百 Ω，图上仍看得出折角。1200 点把该段压到 ~25 Ω/段。
                _f = np.asarray(rec['f'], float)
                fplot = np.logspace(np.log10(_f.min()), np.log10(_f.max()), 1200)
                for m, r in out['fits'].items():
                    zm = r.get('zmodel')
                    if zm is not None:
                        zfits[m] = [np.asarray(zm).real.tolist(),
                                    np.asarray(zm).imag.tolist()]
                    zm_plot = r.get('zmodel_plot')
                    if zm_plot is None and r.get('p') is not None and m in MODELS:
                        try:
                            zm_plot = MODELS[m]['z'](2*np.pi*fplot,
                                                     np.asarray(r['p'], float))
                        except Exception:
                            zm_plot = None
                    if zm_plot is not None:
                        zfits_plot[m] = [np.asarray(zm_plot).real.tolist(),
                                         np.asarray(zm_plot).imag.tolist()]
                    row = dict(model=m, rmse=round(r['rmse'], 5),
                               # 独立参数个数：直接数优化向量，比事后从 params
                               # 猜（里面混着元信息与别名）可靠得多
                               k=(int(np.size(r['p'])) if r.get('p') is not None
                                  else None),
                               bic=(None if r.get('bic') is None else round(r['bic'], 2)),
                               rwp=(round(float(r['rwp']), 3)
                                    if isinstance(r.get('rwp'), (int, float))
                                    and np.isfinite(r['rwp']) else None),
                               rwp_w=(round(float(r['rwp_w']), 3)
                                      if isinstance(r.get('rwp_w'), (int, float))
                                      and np.isfinite(r['rwp_w']) else None),
                               acf=(round(float(r['acf']), 3)
                                    if isinstance(r.get('acf'), (int, float))
                                    and np.isfinite(r['acf']) else None),
                               # 低/中/高三段相对残差（fit_engine._band_resid）。
                               # 这里是逐字段挑选，漏掉就整列显示「—」——旧结果
                               # 没有这个键，下面 _cand_rows 会拿 zfits 现算兜底。
                               band=(r.get('band') or None),
                               params={k: _round_sig(v) if isinstance(
                                   v, (int, float, np.floating)) else v
                                       for k, v in r['params'].items()},
                               # 参数可信度：相对标准误（±值）与相关性最强的一对。
                               # 决策门看前者，后者只作解释（RQ 元件天生高相关）。
                               rel_se=({k: round(float(v), 4) for k, v
                                        in (r.get('rel_se') or {}).items()}
                                       or None),
                               corr_top=(list(r['corr_top'][:2])
                                         + [round(float(r['corr_top'][2]), 4)]
                                         if r.get('corr_top') else None),
                               # T02：优化器状态（LS 候选才有）。未收敛候选在
                               # decide 里已判剔除，这里把 status/nfev/消息一并
                               # 落盘，界面、快照、导出都能看到终止原因。
                               opt=(r['opt'] if isinstance(r.get('opt'), dict)
                                    else None),
                               # T03：贝叶斯候选的采样诊断随结果行落盘
                               # （ranking 里已有 sample_verdict，这里保留
                               # 原始数值供导出与追溯）。
                               rhat_max=(float(r['rhat_max'])
                                         if isinstance(r.get('rhat_max'),
                                                       (int, float))
                                         and np.isfinite(r['rhat_max'])
                                         else None),
                               ess_min=(float(r['ess_min'])
                                        if isinstance(r.get('ess_min'),
                                                      (int, float))
                                        and np.isfinite(r['ess_min'])
                                        else None),
                               divergences=(int(r['divergences'])
                                            if isinstance(r.get('divergences'),
                                                          (int, float))
                                            else None),
                               bayes_notes=(list(r.get('bayes_notes') or [])
                                            or None))
                    fit_rows.append(row)
                cm = out['chosen']
                zfit = (out['fits'][cm]['zmodel'] if cm else None)
                cond_inf, pot_inf = _infer_cond_pot(rec['name'])
                cond_use = rec.get('condition') or cond_inf
                pot_use = rec.get('potential_V')
                if pot_use is None or not np.isfinite(pot_use):
                    pot_use = pot_inf
                with LOCK:
                    # T05–T07：完成时先对版本。谱已被删除/清空 → 直接丢弃
                    # （不重建孤立结果）；数据或 mask 变了 → 结果仍落盘但
                    # 标 stale，不伪装成当前输入算出的结果。
                    _cur = STATE['spectra'].get(sid)
                    if _cur is None:
                        STATE['jobs'][job_id]['errors'].append(
                            f'{sid}: 结果已丢弃（谱在拟合期间被删除）')
                        continue
                    _stale = ''
                    if (_cur.get('data_hash') or '') != _dh0:
                        _stale = '谱数据在拟合期间被替换（快照加载/重新导入）'
                    _mask_now = list(_cur.get('mask') or [])
                    if not _stale and _mask_now != list(_mask):
                        _n = len(_mask_now)
                        _stale = (f'坏点在拟合期间已改为 {_n} 个'
                                  f'（本结果按 {len(_mask)} 个坏点计算）')
                    STATE['results'][sid] = dict(
                        id=sid, name=_cur.get('name', rec['name']),
                        chosen=cm or 'NONE',
                        stale=_stale or None,
                        stale_mask=list(_mask_now),
                        condition=cond_use,
                        current_mA=(None if rec.get('current_mA') is None
                                    else round(float(rec['current_mA']), 4)),
                        potential_V=(None if pot_use is None or not np.isfinite(pot_use)
                                     else round(float(pot_use), 4)),
                        reason=(('已屏蔽 %d 个坏点；' % len(_mask)) if _mask
                                else '') + out['dec']['reason'],
                        nmask=len(_mask),
                        winner=out['dec']['winner'],
                        style=out['dec'].get('style'),
                        pruned=(out['dec'].get('pruned') or []),
                        # dbic=top1−top2；dbic_chosen=采纳者比全池最优差多少
                        dbic_chosen=(None if out['dec'].get('dbic_chosen') is None
                                     else round(float(out['dec']['dbic_chosen']), 2)),
                        dbic=(None if out['dec'].get('dbic') is None else
                              (round(float(out['dec']['dbic']), 2)
                               if np.isfinite(out['dec']['dbic']) else None)),
                        adopt=(out['dec'].get('adopt') or None),
                        # 低频可靠性只读诊断（2026-12-09）：reliable/near_edge/
                        # extrapolated，不参与判型，仅提示参数是否靠外推。
                        low_f_reliability=out['dec'].get('low_f_reliability'),
                        Rs_hf=round(out['Rs_hf'], 4),
                        Rpol=round(out['Rpol'], 4),
                        f_peak=round(out['f_peak'], 4),
                        ranking=(out['dec'].get('ranking')
                                 or _derive_ranking(fit_rows, cm)),
                        fits=fit_rows, f=out['f'].tolist(),
                        z=out['z'].real.tolist(), zi=out['z'].imag.tolist(),
                        # 全量数组（含被屏蔽的点，导入序）：画图用——屏蔽点要
                        # 以空心圈出现在原位，不能因为拟合滤掉就消失
                        f_all=[float(v) for v in rec['f']],
                        z_all=[float(v) for v in rec['zre']],
                        zi_all=[float(v) for v in rec['zim']],
                        zfit=(zfit.real.tolist() if zfit is not None else []),
                        zifit=(zfit.imag.tolist() if zfit is not None else []),
                        zfits=zfits, zfits_plot=zfits_plot,
                        fplot=(np.asarray(out['fplot']).tolist()
                               if out.get('fplot') is not None
                               else fplot.tolist()))
                done.append(sid)
            except Exception as e:
                # 报错只留一句 type+msg 时，用户拿到 "ImportError: cannot
                # import name 'convert_to_dataset' from 'arviz.data'" 也无从
                # 下手。把 traceback 末几帧（文件:行号 的函数名）一并记下，
                # 不改变对外的失败语义，只加定位信息。
                import traceback as _tb
                _frames = [f"{Path(fr.filename).name}:{fr.lineno} {fr.name}"
                           for fr in _tb.extract_tb(e.__traceback__)
                           if 'site-packages' not in fr.filename][-4:]
                with LOCK:
                    STATE['jobs'][job_id]['errors'].append(
                        f'{sid}: {type(e).__name__}: {e}'
                        + (f"（{' ← '.join(_frames)}）" if _frames else ''))
            with LOCK:
                STATE['jobs'][job_id]['done'] = i+1
                STATE['jobs'][job_id]['current'] = sid
                # 本条已完成：子进度归零，否则前端会看到 (done+1)/total 之后再
                # 叠一条旧的 sub，直接越过下一条谱的进度
                STATE['jobs'][job_id]['sub'] = 0.0
                STATE['jobs'][job_id]['cur_model'] = ''
        with LOCK:
            STATE['jobs'][job_id].update(
                state=('cancelled' if cancelled else 'done'),
                sub=0.0, cur_model='',
                done=(len(done) if cancelled else len(ids)),
                finished=time.time(), results=done,
                cancelled=bool(cancelled))
        if cancelled:
            with LOCK:
                STATE['jobs'][job_id]['errors'].append(
                    f'已取消：完成 {len(done)}/{len(ids)} 条（'
                    f'单条谱内部不可中断，停在当前谱之前）')
        sw = _save_warn()
        if sw:
            with LOCK:
                STATE['jobs'][job_id]['errors'].append(
                    f'状态持久化失败（重启后会丢）：{sw}')
    except Exception as e:
        with LOCK:
            STATE['jobs'][job_id].update(state='error',
                                         errors=[f'{type(e).__name__}: {e}'])


def _canon_cond(text):
    """把条件名归一到 OER / 环氧化；认不出就保留原名。"""
    s = str(text or '').strip()
    low = s.lower()
    if any(k in low for k in ('oer', 'oxygen evolution', '析氧')):
        return 'OER'
    if any(k in low for k in ('环氧化', 'epox', 'epoxidation')):
        return '环氧化'
    return s.strip('-_ .') or '未分组'


def _infer_cond_pot(name):
    """从文件名猜 (条件, 电位)；支持 0.7V / 0.7v / 0,7V / 0.7 伏 / 末尾 _0.7。

    条件名统一走 _canon_cond：OER/环氧化 无论写在前缀、后缀还是中文别名，
    Tafel / Rpol 图都按这两个组分开，不再因前缀不同而拆成多组。
    """
    # 不用 Path.stem：像 "MoO3-OER-1.2V" 无扩展名时会把 ".2V" 当后缀，电位读成 1.0。
    stem = re.sub(r'\.(?:csv|tsv|txt|dat|log|exp|z|imp|tab|xlsx|xlsm)$', '',
                  str(name), flags=re.I)
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*[Vv伏]', stem)
    if not m:
        m = re.search(r'[-_\s](\d+(?:[.,]\d+)?)\s*$', stem)
    pot = float(m.group(1).replace(',', '.')) if m else np.nan
    if m:
        cond = (stem[:m.start()] + stem[m.end():]).strip('-_ .') or stem
    else:
        cond = stem
    return _canon_cond(cond), pot


def _infer_current(name):
    """从文件名猜电流 (mA)：`2EMC1-1_0005mA.csv` → 5.0，`0.5mA` → 0.5。

    文件名里的 `0005mA` 是补零的 mA 整数，不是 0.005 mA；直接 float() 即可。
    失败返回 nan，调用方按「无电流」处理。
    """
    stem = re.sub(r'\.(?:csv|tsv|txt|dat|log|exp|z|imp|tab|xlsx|xlsm)$', '',
                  str(name), flags=re.I)
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*mA', stem, flags=re.I)
    if not m:
        return np.nan
    try:
        return float(m.group(1).replace(',', '.'))
    except ValueError:
        return np.nan


def _rpol_01hz(rec):
    """模型无关量：Zre(0.1 Hz) − Rs(HF 三点中位数)。

    频点先按 f 升序排：np.interp 要求 x 升序，且 Rs 必须取最高频末三点。
    原始 xlsx 常按 HF→LF 降序存盘，不排序时 Rs 会取到 0.1 Hz 点、
    interp 也会给出负值（实测 MoO3 OER 0.7V 得 -2154 Ω，实为 2535 Ω）。
    """
    f = np.asarray(rec['f'], float)
    z = np.asarray(rec['z'], float) + 1j*np.asarray(rec['zi'], float)
    if len(f) == 0:
        return np.nan
    o = np.argsort(f)
    f, z = f[o], z[o]
    rs = float(np.median(z.real[-3:]))
    z01 = float(np.interp(0.1, f, z.real)) if f.min() <= 0.1 <= f.max() else float(z.real[0])
    return z01 - rs


def _drt_gauss_curve(f, z, order=1, mode='pyDRTtools', lambda_method='manual',
                     lam=1e-3, shape_coeff=0.5, include_L=False,
                     fast_dec=2, slow_dec=1, cv_k=3, cv_robust=False,
                     basis='gaussian'):
    """DRTtools-Lite / pyDRTtools 同款 DRT。

    basis='gaussian'：Gaussian-RBF 基 + 精确导数内积惩罚（默认）。
    basis='pwl'：三角帽（piecewise-linear）基 + 差分惩罚，对应 DRTtools
    的 `basis_type='piecewise_linear'`。两者都是 Re+Im 复数联合拟合、
    Rs(/L) 列不罚；τ 中心取 1/f（DRTtools 口径，不是 1/(2πf)）。
    """
    from drt_gaussian import drt_gaussian
    return drt_gaussian(f, z, mode=mode, lam=lam,
                        lambda_method=lambda_method, derivative_order=order,
                        shape_coeff=shape_coeff, include_L=include_L,
                        fast_dec=fast_dec, slow_dec=slow_dec,
                        cv_k=cv_k, cv_robust=cv_robust, basis=basis)


def _result(rec_id):
    with LOCK:
        return STATE['results'].get(rec_id)


def _adopt_of(rec):
    """采纳门槛标记：adopt=None 表示「可采纳」，dict(ok=False) 表示超门槛。

    旧结果（这道门槛之前拟合的）没有该字段，读取时按已存 rwp_w 补算，**不写回
    state**——重拟合后自然带字段；这样面板一刷新就能看到红标，不用重跑。

    两道门（2026-12-07）：全谱加权 Rwp 超 1.5×，**或**中段（结构证据）被侧翼
    碾压 1.8× 而全谱几乎打平。旧结果没有 band 字段，这里用落盘的拟合曲线现算
    （与候选表「低/中/高%」列同一口径），保证补算结论与表里显示一致。
    """
    if not rec or rec.get('adopt') is not None:
        return rec.get('adopt') if rec else None
    ch = rec.get('chosen')
    fits = rec.get('fits') or []
    if not ch or ch == 'NONE' or not fits:
        return None
    band_of = {}
    try:
        N = len(rec.get('f') or [])
        zf = rec.get('zfits') or {}
        if N:
            f = np.asarray(rec['f'][:N], float)
            z = (np.asarray(rec['z'][:N], float)
                 + 1j*np.asarray(rec['zi'][:N], float))
            for fit in fits:
                nm = fit.get('model')
                if fit.get('band'):
                    band_of[nm] = fit['band']
                    continue
                pair = zf.get(nm)
                if not pair:
                    continue
                zr, zi_ = pair
                zm = (np.asarray(zr[:N], float)
                      + 1j*np.asarray(zi_[:N], float))
                band_of[nm] = _band_resid_rows(f, zm, z)
    except Exception:
        band_of = {}
    # 与 decide() 的 adopt_pool 同口径：未收敛候选不参与「全池最优」基准。
    # 否则一个未收敛链的假性小残差会把 chosen 连累成"不可采纳"。
    conv_fits = [f for f in fits
                 if not (f.get('params') or {}).get('unconverged')]
    if not conv_fits:          # 全部未收敛：退回全池（兜底，不让 chosen 裸奔）
        conv_fits = fits
    return adopt_gate(ch, {f.get('model'): f.get('rwp_w') for f in conv_fits},
                      band_by_model=band_of)


#: params 里混着的元信息 / 别名 / 派生量，不算独立拟合参数。
#: 实现已移到 `fit_engine.n_free_params`（跨族比较与候选表要共用同一口径），
#: 这里保留名字只为旧引用不断裂。
_CAND_META = _fe_CAND_META
_CAND_PARAM_RE = _fe_CAND_PARAM_RE


def _n_free_params(params, model=''):
    """数真正独立的拟合参数（委托 fit_engine.n_free_params）。

    保留这个薄壳而不是全仓改名：`_cand_rows`、BIC/AICc 反推、导出都用
    这个名字，改名会牵动几条互不相干的路径。语义见引擎层的 docstring。
    """
    return _fe_n_free_params(params, model)


def _band_resid_rows(f, zm, z):
    """低/中/高三段相对残差 RMS（%），口径同 `fit_engine._band_resid`。

    与 bm_kk 的 `_band_rms` 一起构成同一套口径：按 **log f 三分位**切段
    （不是按索引），频点疏密不均时仍按十倍频程切。端部偏差常来自电感 L /
    窗口外扩散尾这类「模型表达不了但物理正常」的东西，中段才是结构证据。
    只做展示，不参与任何判据。
    """
    f = np.asarray(f, float)
    zm = np.asarray(zm)
    z = np.asarray(z, complex)
    if f.size < 9 or not (f.size == z.size == zm.size):
        return None
    rel = np.abs(zm - z) / np.maximum(np.abs(z), 1e-30)
    lf = np.log10(f)
    q1, q2 = (float(x) for x in np.quantile(lf, [1.0/3.0, 2.0/3.0]))
    masks = {'low': lf <= q1, 'mid': (lf > q1) & (lf <= q2), 'high': lf > q2}
    if not all(bool(v.any()) for v in masks.values()):
        return None
    out = {k: round(float(np.sqrt(np.mean(rel[v] ** 2)) * 100), 3)
           for k, v in masks.items()}
    out['n'] = {k: int(v.sum()) for k, v in masks.items()}
    out['f_low_max'] = round(float(10 ** q1), 6)
    out['f_mid_max'] = round(float(10 ** q2), 6)
    return out


def _cand_rows(rec):
    """把一条结果的全部候选整理成「候选模型」页的表格行。

    设计要点（与「EIS Battery Intelligence」的候选表对齐，但多两列它没有的）：
      1. AICc 不重跑拟合，直接从 BIC 反推——两者同源同一个加权残差：
             BIC  = n·ln(RSS_w/n) + k·ln n
             AICc = n·ln(RSS_w/n) + 2k + 2k(k+1)/(n-k-1)
         所以 AICc = BIC - k·ln n + 2k + 2k(k+1)/(n-k-1)。旧结果也能立刻显示。
      2. RSS/RMSE 用 Ω²/Ω（对方的单位），从已存的归一化 rmse 反算：
             rmse_stored = sqrt(mean|r|² / mean|Z|²)  →  RSS = N·rmse²·mean|Z|²
      3. 「贴界」不是听描述，是拿参数跟 bounds 直接比；「最差 ±」来自 rel_se。
      4. 等价类：rwp_w 差 <0.005pp 的候选标成同一解——不同拓扑给出逐位相同的
         残差时，数据无法区分它们，18 行并列会误导成「在挑模型」。
    """
    fits = [d for d in (rec.get('fits') or []) if (d.get('params') or {})]
    f = rec.get('f') or []
    zre = rec.get('z') or []
    zim = rec.get('zi') or []
    N = min(len(f), len(zre), len(zim))
    n = 2 * N
    z = w = None
    mz2 = 1.0
    if N:
        z = np.asarray(zre[:N], float) + 1j * np.asarray(zim[:N], float)
        w = 2 * np.pi * np.asarray(f[:N], float)
        mz2 = float(np.mean(np.abs(z) ** 2)) or 1.0
    rk = {x.get('model'): x for x in (rec.get('ranking') or [])}
    chosen = rec.get('chosen')
    adopt = _adopt_of(rec)

    rows = []
    zfits = rec.get('zfits') or {}
    masked = bool(rec.get('nmask'))
    for d in fits:
        m = d.get('model')
        params = d.get('params') or {}
        k = int(d['k']) if d.get('k') else _n_free_params(params, m)
        bic = d.get('bic')
        rwp_w = d.get('rwp_w')
        # ---- RSS / RMSE（Ω²/Ω，与文献、其它软件同单位）与加权 BIC ----
        # 优先用落盘的拟合曲线现算：这样 BMDRT/贝叶斯引擎（不报 BIC）也能有
        # 同一口径的 BIC，且 BIC_w 与 decide() 的加权口径一致。
        # 有屏蔽点时曲线覆盖全网格、与拟合用的点子集不同，退回引擎报的值。
        rss = rss_w = rmse_ohm = None
        if zfits.get(m) and N:
            try:
                zr, zi_ = zfits[m]
                zf = (np.asarray(zr[:N], float)
                      + 1j * np.asarray(zi_[:N], float))
                err = zf - z
                rss = float(np.sum(np.abs(err) ** 2))
                rss_w = float(np.sum(np.abs(err) ** 2 / np.abs(z) ** 2))
                rmse_ohm = math.sqrt(rss / n)
            except Exception:
                rss = rss_w = rmse_ohm = None
        if rss is None and d.get('rmse') is not None and N:
            rss = N * float(d['rmse']) ** 2 * mz2
            rmse_ohm = math.sqrt(rss / n)
        if bic is None and rss_w and not masked:
            bic = n * math.log(max(rss_w / n, 1e-30)) + k * math.log(n)
        # ---- AICc（与 BIC 同源，不必重跑）：BIC − k·ln n + 2k + 2k(k+1)/(n−k−1) ----
        aicc = None
        if bic is not None and n > k + 1:
            try:
                aicc = (float(bic) - k * math.log(n) + 2 * k
                        + 2.0 * k * (k + 1) / (n - k - 1))
            except Exception:
                aicc = None
        # ---- 贴界：R 类参数离上下界 <0.1% 即算贴上/下界 ----
        at_bound = []
        if w is not None and m in MODELS:
            md = MODELS[m]
            try:
                b = (md['bounds'](w, z) if callable(md['bounds'])
                     else md['bounds'])
                lo = np.asarray(b[0], float)
                hi = np.asarray(b[1], float)
                for i, nm in enumerate(md.get('param_names') or []):
                    if not (nm == 'Rs' or nm.startswith('R')):
                        continue
                    v = params.get(nm)
                    if v is None or i >= len(lo):
                        continue
                    v = float(v)
                    if not np.isfinite(v) or not (hi[i] > lo[i] > 0):
                        continue
                    # 相对容差：R 的上下界是 0.01/10 × |Z|max，跨几个数量级，
                    # 用绝对容差会把 0.83 Ω 也当成「下界」。
                    if v >= hi[i] * 0.999:
                        at_bound.append(nm + '=上界')
                    elif v <= lo[i] * 1.001:
                        at_bound.append(nm + '=下界')
            except Exception:
                pass
        # ---- 最差电阻相对标准误 ----
        rel = d.get('rel_se') or {}
        worst = None
        for nm, v in rel.items():
            if v is None or not (nm == 'Rs' or nm.startswith('R')):
                continue
            if worst is None or float(v) > worst[1]:
                worst = (nm, float(v))
        acf = d.get('acf')
        band = d.get('band') or None
        # 旧结果没有 band 字段：拿落盘的拟合曲线现算（不重跑拟合）。
        # 分段口径必须与 fit_engine._band_resid / bm_kk._band_rms 一致——
        # 按 log f 三分位切，不按索引——否则同一条谱在 KK 页和候选页会给出
        # 两个数，比不显示更糟。
        if band is None and N and zfits.get(m):
            try:
                zr, zi_ = zfits[m]
                band = _band_resid_rows(
                    np.asarray(f[:N], float),
                    np.asarray(zr[:N], float) + 1j*np.asarray(zi_[:N], float), z)
            except Exception:
                band = None
        # ---- 判定：三档短标签（详情进 note），和「对方只给诊断、不给结论」区分开 ----
        vfull = (rk.get(m) or {}).get('verdict') or ''
        if m == chosen:
            verdict = '不可引用' if (adopt and adopt.get('ok') is False) else '采纳'
        elif vfull.startswith('剔除') or vfull == '回退':
            verdict = '不可用' if vfull.startswith('剔除') else '回退'
        elif (worst and worst[1] > 0.5) or at_bound:
            verdict = '不可用'
        else:
            verdict = '候选'
        # ---- 诊断：可核对的数字，不用「弱可辨识/协方差病态」这种笼统话 ----
        notes = []
        if at_bound:
            notes.append('、'.join(at_bound))
        if worst and worst[1] > 0.2:
            notes.append('%s ±%.0f%%' % (worst[0], worst[1] * 100))
        ct = d.get('corr_top')
        if (ct and len(ct) == 3 and isinstance(ct[2], (int, float, np.floating))
                and np.isfinite(ct[2]) and ct[2] >= 0.99):
            notes.append('%s↔%s ρ=%.4f' % (ct[0], ct[1], ct[2]))
        if acf is not None:
            notes.append('|r1|=%.2f' % float(acf))
        # T03：贝叶斯候选的采样可信度进候选页诊断列（与误差判定分列）。
        _sv = (rk.get(m) or {}).get('sample_verdict')
        if _sv and _sv not in ('采样可用',):
            notes.append(_sv)
        # bmdrt / 贝叶斯候选：把可核对的采样数字展开给用户，
        # 之前只有一句「未收敛对照」，展开和收起看到的一样多。
        _rk = rk.get(m) or {}
        for _key, _label in (('rhat_max', 'R̂max'), ('ess_min', 'ESS'),
                             ('ess_tail', 'ESS尾'), ('divergences', 'div'),
                             ('n_draw', 'draw')):
            _v = _rk.get(_key)
            if _v is None:
                continue
            if isinstance(_v, (int, float, np.floating)) and not np.isfinite(_v):
                continue
            notes.append('%s=%s' % (_label,
                         ('%g' % _v) if isinstance(_v, (int, float, np.floating))
                         else str(_v)))
        _stt = _rk.get('selection_status')
        if _stt:
            _gr = _rk.get('grade')
            notes.append('门禁=%s%s' % (_stt, ('/grade=%s' % _gr)
                                        if _gr is not None else ''))
        _cr = _rk.get('cmp_rank')
        if _cr is not None:
            try:
                _cr = int(_cr)
            except (TypeError, ValueError):
                pass
            notes.append('LOO配对#%s' % _cr)
        # 配对差与权重：ranking 行里早就有，但表里只展示名次（#0/#1），
        # 读者看不到「差多少」。名次差 1 可能是 dse 内的随机波动，也可能是
        # 实打实的一个 LOO 单位——不写数值就只能靠猜。
        # 口径照 bm_real.select_k：elpd_diff 以全局最优为基准、正数=更差；
        # dse 是逐点差的标准误，|Δ|<dse 时名次本身不成立。
        _ed, _dse = _rk.get('elpd_diff'), _rk.get('dse')
        if _ed is not None:
            try:
                _eds = ('%+.1f' % float(_ed))
            except (TypeError, ValueError):
                _eds = str(_ed)
            _dses = ''
            try:
                if _dse is not None and np.isfinite(float(_dse)):
                    _dses = '±%.1f' % float(_dse)
            except (TypeError, ValueError):
                _dses = ''
            notes.append('ΔELPD=%s%s' % (_eds, _dses))
        _wt = _rk.get('cmp_weight')
        if _wt is not None:
            try:
                _wt = float(_wt)
                if np.isfinite(_wt):
                    # 权重是 az.compare 的归一化 stacking 权重，长尾很多，
                    # 小于 0.1% 写成「<0.1%」比「0.000」有信息量。
                    notes.append('LOO权重=%s'
                                 % ('<0.1%' if 0 < _wt < 0.001
                                    else '%.1f%%' % (_wt * 100)))
            except (TypeError, ValueError):
                pass
        # 统一口径的自由参数个数：列里的 k 是引擎自己的 K（V 族=弧数，
        # n/a 族没有 K），跨族比较时读者要比的是"这条比那条多几个参数"，
        # 而 RMSE 同池比没有 BIC 的 ln n 惩罚替他们算这笔账。
        _knp = _rk.get('k_np')
        if _knp is not None and int(_knp) != k:
            notes.append('自由参数=%s' % _knp)
        if vfull and not vfull.startswith('采纳'):
            notes.append(vfull)
        al = (rk.get(m) or {}).get('alarm')
        if al:
            notes.append(al)
        rows.append(dict(
            model=m, k=k,
            rwp=d.get('rwp'), rwp_w=rwp_w,
            rss=None if rss is None else round(rss, 4),
            rmse=None if rmse_ohm is None else round(rmse_ohm, 5),
            bic=None if bic is None else round(float(bic), 2),
            aicc=None if aicc is None else round(aicc, 2),
            acf=None if acf is None else round(float(acf), 3),
            band=band,
            # 中段相对残差单独给一个顶层键：前端/结论卡要拿它跟采纳者对比
            # （「中段差 2 倍」这种话），埋在 band 里每次都要判空。
            mid=((band or {}).get('mid')),
            worst_se=None if not worst else dict(
                name=worst[0], pct=round(worst[1] * 100, 1)),
            at_bound=at_bound,
            verdict=verdict,
            note='；'.join(notes),
        ))

    # ---- ΔBIC / ΔAICc（以全池最优为基准）与等价类 ----
    bics = [r['bic'] for r in rows if r['bic'] is not None]
    aiccs = [r['aicc'] for r in rows if r['aicc'] is not None]
    b0 = min(bics) if bics else None
    a0 = min(aiccs) if aiccs else None
    for r in rows:
        r['dbic'] = (round(r['bic'] - b0, 2)
                     if (b0 is not None and r['bic'] is not None) else None)
        r['daicc'] = (round(r['aicc'] - a0, 2)
                      if (a0 is not None and r['aicc'] is not None) else None)
    rows.sort(key=lambda r: (r['rwp_w'] is None, r['rwp_w'] or 0))
    # 「拟合页模型下拉」的顺序：ranking ∪ 其余按**该引擎自己的口径**补齐。
    # 不能一律按 BIC：最小二乘 ranking 是 metric='BIC'，bmdrt 全自动是
    # metric='ELPD'（配对 LOO），贝叶斯混池是 'RMSE'——三者不可混排。
    # ranking 本身已经按引擎口径排好（采纳者置顶），原样保留其顺序；
    # 没进 ranking 的旧候选才按 ranking[0].metric 的同口径值补在后面。
    ranking = [x for x in (rec.get('ranking') or [])
               if isinstance(x, dict) and x.get('model')]
    metric = str((ranking[0].get('metric') if ranking else '') or 'BIC').upper()
    if metric == 'ELPD':
        # ELPD 越大越好，所以降序；缺失值排最后
        def _key(d):
            p = ((d.get('params') or {}).get('elpd')
                 if isinstance(d, dict) else None)
            return (p is None, -(float(p) if p is not None else 0))
    elif metric == 'RMSE':
        def _key(d):
            v = d.get('rmse') if isinstance(d, dict) else None
            return (v is None, float(v) if v is not None else 0)
    else:
        def _key(d):
            v = d.get('bic') if isinstance(d, dict) else None
            return (v is None, float(v) if v is not None else 0)
    rk = [str(x.get('model')) for x in ranking]
    fits = [d for d in (rec.get('fits') or [])
            if isinstance(d, dict) and d.get('model')]
    fits.sort(key=_key)
    sel_names = list(dict.fromkeys(
        rk + [str(d.get('model')) for d in fits]))
    sel_pos = {m: i + 1 for i, m in enumerate(sel_names)}
    for r in rows:
        r['sel_order'] = sel_pos.get(r['model'], 10 ** 6)
        r['sel_metric'] = metric      # 前端 tooltip 里写明口径，别让人误以为是 BIC
    # 排序键口径说明（fit_engine.decide 写在第 0 行上）：最小二乘的 BIC 与
    # rwp_w 同源、与不加权的 rmse 不同源，三者可以合法地给出相反次序。
    # 表头 tooltip 直接用这句，省得用户对着 rmse 列怀疑表排错了。
    # 旧结果没有 metric_note 字段——`_rebase_bic_weighted` 已经把它们的 BIC
    # 改算成加权口径了，所以这里按「LS 引擎 = 加权 BIC」补一句，别让老结果
    # 看起来像是没这个口径。
    metric_note = ''
    for x in ranking:
        if x.get('metric_note'):
            metric_note = str(x['metric_note'])
            break
    _bic_w = metric == 'BIC' and (
        any(isinstance(x.get('metric_note'), str) and '加权' in x['metric_note']
            for x in ranking)
        # 旧结果：BIC 已被 _rebase_bic_weighted 改算过（有标记即证明）
        or any((d.get('_bic_w_fixed') if isinstance(d, dict) else False)
               for d in (rec.get('fits') or [])))
    if not metric_note and _bic_w:
        metric_note = ('按加权 BIC 升序（采纳者置顶）：BIC 由模量加权残差 '
                       'Σ|Zm−Z|²/|Z|² 计算，与 Rwp_w 同源；rmse 列不加权，'
                       '两者可能给出相反次序')
    groups = []
    for i, r in enumerate(rows):
        r['rank'] = i + 1
        r['same_as'] = None
        if r['rwp_w'] is None:
            continue
        for g in groups:
            if abs(g['rwp_w'] - r['rwp_w']) < 0.005 and g['k'] == r['k']:
                r['same_as'] = g['rank']
                g['members'].append(r['model'])
                break
        else:
            groups.append(dict(rank=r['rank'], rwp_w=r['rwp_w'], k=r['k'],
                               members=[r['model']]))
    return dict(rows=rows,
                groups=[g for g in groups if len(g['members']) > 1],
                pruned=[p for p in (rec.get('pruned') or [])],
                chosen=chosen, winner=rec.get('winner'), adopt=adopt,
                sel_metric=metric, metric_note=metric_note,
                bic_weighted=bool(_bic_w))


def _kk_analyze(rec):
    """对一条谱跑 Lin-KK，返回逐点残差 / 重建曲线 / 建议坏点。

    在**全量数据**上跑（不套当前 mask）——KK 是模型无关检验，应该看到所有
    点；建议 → 屏蔽 → 再 KK 的迭代由调用方自己做。
    """
    import bm_kk
    f = np.asarray(rec['f'], float)
    z = (np.asarray(rec['zre'], float)
         + 1j * np.asarray(rec['zim'], float))
    out = bm_kk.lin_kk(f, z)
    combo = np.sqrt(out['res_re'] ** 2 + out['res_im'] ** 2)
    thr = max(5.0 * float(np.median(combo)), 0.05)
    sug = [int(i) for i in np.where(combo > thr)[0]]
    return {
        'f': f.tolist(),
        'combo': combo.tolist(),
        'res_re': np.asarray(out['res_re']).tolist(),
        'res_im': np.asarray(out['res_im']).tolist(),
        'zkk_re': np.asarray(out['Z_fit'].real).tolist(),
        'zkk_im': np.asarray(out['Z_fit'].imag).tolist(),
        'M': int(out['M']), 'mu': out['mu'],
        'M_scanned': int(out['M_scanned']),
        'L_fit': float(out['L_fit']),
        # 低/中/高三段残差（log f 三分位切段，与上游 dmdrt `_band_rms` 同口径）。
        # 端部偏差多来自 L / 窗口外扩散尾（Lin-KK 表达不了但物理正常），
        # 中段才是「数据自不自洽」的主证据——三者分列才能区分这两种情况。
        'rms_band': {k: (None if v is None or not np.isfinite(v) else float(v))
                     for k, v in (out.get('rms_band') or {}).items()},
        'band_f': out.get('band_f') or {},
        'suggested': sug, 'threshold': thr,
        'mask': list(rec.get('mask') or []),
    }


# 颜色不再在这里定义：走 figstyle.PALETTES（okabe_ito / npg / tab10 / mono），
# 按主题+调色板取。点形和线型仍在这里，因为它们跟"第几条谱"绑定，
# 是数据身份的一部分，不属于样式层。
AUTO_MARKERS = ['o', 's', '^', 'D', 'v', 'x', '+']
AUTO_LS = ['-', '--', '-.', ':']


def _alt_ls(base):
    """多阶曲线用：取一个与 base 不同的线型，保证一阶/二阶能区分。"""
    for cand in ('--', '-.', ':', '-'):
        if cand != base:
            return cand
    return '-'


def _series_style(rec, opts, idx, ls_key='ls_ny'):
    """逐条样式优先；未设置时按索引自动分配颜色/点形/线型。

    ls_key：ls_ny = Nyquist + Bode 共用；ls_drt = DRT / Tafel / Rpol 共用。
    旧版只有 ls_fq，读取时作为 ls_drt 的回退。
    """
    st = (opts.get('styles') or {}).get(rec.get('id')) or {}
    if st.get('hide'):
        return None
    # 配色索引必须按「全部结果的固定顺序」，不能按本次勾选的顺序：
    # 前端取色器按 results 全局序号取色，勾两条谱时服务端若从 0 重排，
    # 0100mA 在取色器里是紫色、图上却画成蓝色。colorder 由前端随请求下发。
    order = opts.get('colorder') or []
    if rec.get('id') in order:
        idx = order.index(rec['id'])
    # 取色走调色板（figstyle.PALETTES），不再钉死 tab10：
    # 换配色 = 面板上换一个下拉，9 张图一起变，且同一条谱跨图同色。
    color = FS.series_color(idx)
    ls = st.get(ls_key)
    if not ls and ls_key == 'ls_drt':
        ls = st.get('ls_fq')

    def _f(x):
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if np.isfinite(v) and v > 0 else None

    return dict(
        # 用户显式点过颜色 → 后面不要被"单谱双色"覆盖掉
        explicit=bool(st.get('color') or st.get('pcolor')),
        line=(st.get('color') or color),
        # 线色点色已合并成一个「颜色」：pcolor 只剩旧存档才有的字段，
        # 有就优先（尊重历史设置），没有就跟着 color 走，最后才回落自动色。
        point=(st.get('pcolor') or st.get('color') or color),
        marker=(st.get('marker') or AUTO_MARKERS[idx % len(AUTO_MARKERS)]),
        ls=(ls or AUTO_LS[idx % len(AUTO_LS)]),
        # 点大小 / 线宽：None = 用各图自己的默认（Nyquist 3.5、Bode 4、线 2）
        ms=_f(st.get('ms')), lw=_f(st.get('lw')),
        model=(st.get('model') or ''))


def _alarm(acf, thr=0.85):
    """acf 超阈值的提示语，与 fit_engine._acf_note 同口径。"""
    try:
        a = abs(float(acf))
    except (TypeError, ValueError):
        return None
    if not np.isfinite(a) or a <= thr:
        return None
    return f'残差有结构 acf={a:.2f}>{thr}'


def _derive_ranking(fit_rows, chosen):
    """dec 没给 ranking 时（手动指定模型/旧结果）按 BIC→RMSE 补齐候选排序。

    只留残差过关的前几名：**加权** Rwp 不高于最优 1.5 倍（与拟合同源）。
    acf 只标不筛——见 fit_engine._acf_note。
    """
    if not fit_rows:
        return []
    has_bic = any(r.get('bic') is not None for r in fit_rows)
    key, metric = ('bic', 'BIC') if has_bic else ('rmse', 'RMSE')
    rows = sorted(fit_rows, key=lambda r: (r.get(key) if r.get(key) is not None
                                           else float('inf')))
    rwps = [r['rwp_w'] for r in rows if r.get('rwp_w') is not None]
    min_rwp = min(rwps) if rwps else None
    out = []
    for r in rows:
        rwp, rwp_w, acf = r.get('rwp'), r.get('rwp_w'), r.get('acf')
        if r['model'] != chosen:
            if rwp_w is not None and min_rwp is not None:
                if rwp_w > max(min_rwp*1.5, min_rwp+0.3):
                    continue
        base = rows[0].get(key)
        v = r.get(key)
        out.append(dict(model=r['model'], metric=metric,
                        value=(round(float(v), 3) if v is not None else None),
                        delta=(round(float(v)-float(base), 3)
                               if (v is not None and base is not None) else None),
                        rmse=r.get('rmse'), rwp=rwp, rwp_w=rwp_w, acf=acf,
                        alarm=_alarm(acf),
                        verdict=('采纳' if r['model'] == chosen else '候选')))
        if len(out) >= 3:
            break
    if chosen and not any(x['model'] == chosen for x in out):
        r = next((x for x in rows if x['model'] == chosen), None)
        if r is not None:
            out.insert(0, dict(model=chosen, metric=metric,
                               value=r.get(key), delta=None,
                               rmse=r.get('rmse'), rwp=r.get('rwp'),
                               rwp_w=r.get('rwp_w'), acf=r.get('acf'),
                               alarm=_alarm(r.get('acf')), verdict='采纳'))
    return out[:4]


def _effective_model(opts, st):
    """出图模型优先级：全局统一模型 > 逐条样式模型 > 自动（采纳）。

    「统一出图模型」是用户为整张图显式选的电路（跨电压比对场景），
    必须压过逐条微调；两条都没给才回落到各谱自己的采纳模型。
    """
    g = str(opts.get('model') or '')
    if g and g != 'auto':
        return g
    m = str((st or {}).get('model') or '')
    return m or 'auto'


def _picked_model(rec, picked):
    """采纳/电路图用的模型：指定 → 采纳 → winner → 第一个候选。

    注意这里**不看**采纳门槛：即使 adopted=0，电路图也仍画那个被采纳
    （或回退）的电路，便于检查它为什么不合格。拟合线另走 `_fit_model`。
    """
    if picked and picked != 'auto' and rec.get('zfits') and picked in rec['zfits']:
        return picked
    if rec.get('chosen') and rec['chosen'] != 'NONE':
        return rec['chosen']
    if rec.get('winner'):
        return rec['winner']
    fits = rec.get('fits') or []
    return fits[0]['model'] if fits else None


def _fit_model(rec, picked=None):
    """拟合线专用：指定 → 可采纳的 chosen → winner → 第一个候选。

    采纳门槛（adopt.ok=False）表示 chosen 只是唯一过数值门的回退模型，
    残差明显劣于全池最优，不能拿它的 Rct/τ 当结论；画拟合线时改画
    winner，并在汇总表 fit_model 列写明实际用的是谁。
    """
    if picked and picked != 'auto' and rec.get('zfits') and picked in rec['zfits']:
        return picked
    ch = rec.get('chosen')
    if ch and ch != 'NONE' and _adopt_of(rec) is None:
        return ch
    if rec.get('winner'):
        return rec['winner']
    fits = rec.get('fits') or []
    return fits[0]['model'] if fits else None


def _resid_ylim(vals, ref=None, floor=1.0):
    """残差图纵轴：按数据量级定框，参考线（±5% / KK 阈值）放得下才为它撑高。

    原来拟合残差图写死 ±40%，残差都在 ±5% 时整张图大半是空的；KK 残差图
    则被 5×median 的阈值线撑到 ±10% 以上。统一成「数据定框」：参考线在
    1.35 倍以内就一起收进来，超出就不为它留白（调用方把图例文案改成
    「超出显示范围」）。返回 (±lim 的半幅, 参考线是否在范围内)。
    """
    v = np.abs(np.asarray(vals, float)).ravel()
    v = v[np.isfinite(v)]
    dmax = float(v.max()) if v.size else 0.0
    lim = max(dmax * 1.18, float(floor))
    if ref is None:
        return lim, False
    ok = float(ref) <= lim * 1.35
    if ok:
        lim = max(lim, float(ref) * 1.12)
    return lim, ok


def _legend(ax, opts=None, **kw):
    """统一图例：可拖拽定位（轴内归一坐标），底色/边框/字号跟主题走。

    位置语义：
      legendx/legendy < 0（默认 -1）→ 自动，交给 matplotlib 找空白处；
      ≥ 0 → 图例**左上角**钉在 (x, y) 这个轴内归一坐标上（0,0 左下，1,1 右上）。
    这样前端把鼠标位置换算成轴内坐标直接传进来即可，拖到哪就是哪。
    """
    opts = opts or {}
    kw.setdefault('fontsize', plt.rcParams.get('legend.fontsize', 7))
    kw.setdefault('ncol', 2)
    try:
        lx = float(opts.get('legendx', -1.0))
        ly = float(opts.get('legendy', -1.0))
    except (TypeError, ValueError):
        lx, ly = -1.0, -1.0
    # 兼容旧值：以前默认是 1.0/1.0（右上锚点），当成"自动"
    if abs(lx - 1.0) < 1e-9 and abs(ly - 1.0) < 1e-9:
        lx = ly = -1.0
    if lx >= 0 and ly >= 0:
        kw.setdefault('loc', 'upper left')
        # 注意 'best' 不能配 bbox_to_anchor（会把图例甩到坐标框外），所以自动档不传锚点
        kw.setdefault('bbox_to_anchor', (lx, ly))
        kw.setdefault('bbox_transform', ax.transAxes)
        # 锚点=图例左上角本身。默认 borderaxespad=0.5 会再顶开半个字号，
        # 导致"设 0.30 实际落在 0.308"，拖起来图例会跟手慢半拍。
        kw.setdefault('borderaxespad', 0.0)
    else:
        kw.setdefault('loc', 'best')
    kw.setdefault('frameon', plt.rcParams.get('legend.frameon', True))
    # 底色/边框不再写死。原来这里钉的是 framealpha=0 + edgecolor='none'，
    # 结果图例文字直接压在数据点和网格上（"看不清"的主因之一）。
    kw.setdefault('framealpha', plt.rcParams.get('legend.framealpha', 1.0))
    kw.setdefault('edgecolor', plt.rcParams.get('legend.edgecolor', 'black'))
    kw.setdefault('fancybox', plt.rcParams.get('legend.fancybox', False))
    leg = ax.legend(**kw)
    # 轴外图例（bbox_to_anchor 落在坐标框下方）必须参与 tight bbox，
    # 否则 savefig(bbox_inches='tight') 会把它裁掉——KK 重建图的图例
    # 就是这样消失的。轴内图例则关掉 in_layout，避免把坐标框推歪。
    ba = kw.get('bbox_to_anchor')
    outside = bool(ba and isinstance(ba, (tuple, list)) and len(ba) > 1
                   and float(ba[1]) < 0)
    leg.set_in_layout(bool(outside))
    leg._eis_outside = outside
    # 没有可见底色的图例压在数据上会看不清：给文字加一圈白描边，比整块白底干净。
    # 判定要看 alpha，不能只看 frameon——透明底是 frameon=True + framealpha=0，
    # 只看 get_visible() 会漏掉它，结果图例在曲线上一团糊。
    # 默认：看不见底 → 2pt 描边；有可见底 → 不描。样式面板可覆盖（0 = 不描）。
    _halo = (opts.get('style') or {}).get('leghalo')
    halo = 2.0 if _halo in (None, '') else float(_halo)
    fr = leg.get_frame()
    fa = fr.get_alpha()
    see_through = (not fr.get_visible()) or (fa is not None and float(fa) <= 0.01)
    if halo and see_through:
        import matplotlib.patheffects as pe
        for t in leg.get_texts():
            t.set_path_effects([pe.withStroke(linewidth=halo,
                                              foreground='white')])
    # 挂在轴上：_finish 里据此算出图例在轴内的矩形，前端只在图例上按下才拖
    ax._eis_legend = leg
    ax._eis_legend_auto = not (lx >= 0 and ly >= 0)
    # 太宽时要按新字号**重建**（Legend 没有 set_fontsize），所以把建图例的
    # 参数和描边值一起存下来。
    leg._eis_kw = dict(kw)
    leg._eis_halo = halo if see_through else 0
    # 用户在面板里显式填了图例字号，就别让 _shrink_legend 又悄悄缩回去
    try:
        leg._eis_user_fs = 'legfs' in (FS.parse_style(opts.get('style')) or {})
    except Exception:
        leg._eis_user_fs = False
    # 轴内图例不该反过来让 tight_layout 为它腾地方（比画幅还宽的图例会把
    # 坐标框整个推右）；轴外图例则要参与 tight bbox，否则会被裁掉。
    leg.set_in_layout(bool(getattr(leg, '_eis_outside', False)))
    return leg


# ---------------------------------------------------------------------------
# 画幅与收尾：全项目共用一张表 + 一个函数
# ---------------------------------------------------------------------------
# 原来 9 个分支各写 plt.subplots(figsize=(7.5, 6)) / (7.5, 6.6) / (7.5, 4.9)
# / (7.5, 4.6) / (7.5, 5) / (10, _h)，7 种写法散在各处；改画幅要逐个找。
# 现在按"图种"查表，想统一改宽度只动这里一行。
FIGSIZE = {
    'bode':   (7.5, 6.6),    # 上下两联，要高
    'nyq':    (7.5, 6.0),    # Nyquist / 对比 / 候选叠图 / KK 重建
    'resid':  (7.5, 4.6),    # 拟合残差（单条谱）
    'kkres':  (7.5, 4.9),    # KK 残差
    'drt':    (7.5, 5.0),
    'tafel':  (7.5, 5.0),
    'circuit': (10.0, 4.5),  # 电路图随层数长高，见 _circuit_height
}
KIND_FIG = {'bode': 'bode', 'compare': 'nyq', 'fit': 'nyq', 'candall': 'nyq',
            'kkrec': 'nyq', 'kkres': 'kkres', 'kk': 'kkres', 'resid': 'resid',
            'drt': 'drt', 'tafel': 'tafel', 'rpol': 'tafel',
            'circuit': 'circuit'}

# 画幅覆盖（英寸），由 _make_plot 在 PLOT_LOCK 内设置、出图后复位。
# 用模块变量而不是参数：_fig 有 9 个调用点，逐处传 opts 只会把样式泄漏回
# 各个分支——那正是这次重构要消灭的东西。锁保证同一时刻只有一个出图在跑。
_FIGSIZE_OVERRIDE = [None]          # [w_in, h_in] 或 None


def _mm_opt(opts, key):
    """从 opts['style'] 取毫米值，转英寸；没设或 <=0 返回 None。"""
    try:
        v = float((opts.get('style') or {}).get(key) or 0)
    except (TypeError, ValueError):
        return None
    return v / 25.4 if v > 0 else None


def _nice_upper(v):
    """把坐标上限抬到一个整齐刻度（1/1.2/1.5/2/2.5/3/4/5/6/8 ×10^k）。"""
    if not np.isfinite(v) or v <= 0:
        return v
    e = math.floor(math.log10(v))
    for m in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if v <= m * 10**e:
            return m * 10**e
    return 10.0**(e + 1)


def _nyquist_limit(recs, ratio=3.0):
    """Nyquist 等比例轴上限；**只在真的出现离群长尾时**才返回数值。

    为什么需要：一条 OCV 阻塞谱的尾巴可以比半圆高一个数量级，autoscale
    会把所有半圆压成贴着横轴的一条线——图没画错，是坐标被一个点定了。

    判据（与 ElectrochemMaster 的 robust axis limit 同思路，阈值自定）：
    若 全谱最大坐标 > max(各谱最大值的中位数×ratio, 全体 p95×2.5)，
    认定存在离群尾，把上限收到核心尺度（中位数×1.15 与 p95×1.35 取大）；
    否则返回 None，保持 autoscale——正常谱不该被这条规则改坐标。

    有负的 Z' 时直接放弃（等比例轴从 0 起会把负区裁掉，那种谱留给 autoscale）。
    """
    vals, per_max = [], []
    for rec in recs:
        zr = np.asarray(rec.get('z_all') or rec.get('z') or [], float)
        zi = np.asarray(rec.get('zi_all') or rec.get('zi') or [], float)
        if not zr.size or not zi.size:
            continue
        if float(np.nanmin(zr)) < 0:
            return None
        v = np.concatenate([zr, -zi])
        v = v[np.isfinite(v) & (v >= 0)]
        if not v.size:
            continue
        vals.append(v)
        per_max.append(float(np.max(v)))
    if not vals:
        return None
    n = len(vals)
    if n < 2:
        # 单条谱的尾巴就是它自己的信息（阻塞尾/扩散尾要看形状），不裁。
        return None
    allv = np.concatenate(vals)
    abs_max = float(np.max(allv))
    # 核心尺度：≥3 条取各谱最大值的中位数（单条离群谱不会污染中位）；
    # 只有 2 条时取较小者——由「干净的那条」定义半圆尺度。
    core = float(np.median(per_max)) if n >= 3 else float(np.min(per_max))
    if not (core > 0):
        return None
    if abs_max <= core * 5.0:
        return None
    return _nice_upper(core * 1.6)


def _fig(kind, nrows=1, sharex=False, height=None):
    """按图种取画幅。height 覆盖高度（电路图按层数长高）。

    画幅覆盖的语义：给了宽就按原比例缩放高度（只填"单栏 89mm"不用算高）；
    宽高都给就照办。这样"换画幅"不会顺手把图的形状改了。
    """
    w, h = FIGSIZE[KIND_FIG.get(kind, 'nyq')]
    if height:
        h = height
    ov = _FIGSIZE_OVERRIDE[0]
    if ov:
        ow, oh = ov
        if ow:
            if not oh:
                h = h * (ow / w)      # 只给宽：等比缩放，不变形
            w = ow
        if oh:
            h = oh
    if nrows > 1:
        return plt.subplots(nrows, 1, figsize=(w, h), sharex=sharex)
    return plt.subplots(figsize=(w, h))


def _axes_rect(fig, ax, dpi, crop=True):
    """算出坐标框在**最终 PNG 像素**里的位置，给前端做"拖图例"用。

    难点：savefig 用了 bbox_inches='tight'，图片被裁过，坐标框不在固定位置。
    这里用 get_tightbbox 复现同一个裁剪框，再换算成像素。
    crop=False（指定了毫米画幅、不裁）时按整张画幅算，pad 也不加。
    返回 [x, y, w, h, iw, ih]，原点在图片左上角。
    """
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    bb = ax.get_window_extent(r)                   # 单位：像素 @ fig.dpi
    f = float(fig.dpi)
    if crop:
        tb = fig.get_tightbbox(r)                  # 单位：英寸
        pad = matplotlib.rcParams.get('savefig.pad_inches', 0.1)
    else:
        tb = Bbox([[0.0, 0.0], list(fig.get_size_inches())])
        pad = 0.0
    return [
        round(float((bb.x0 / f - tb.x0 + pad) * dpi), 1),
        round(float((tb.y1 + pad - bb.y1 / f) * dpi), 1),
        round(float(bb.width / f * dpi), 1),
        round(float(bb.height / f * dpi), 1),
        round(float((tb.width + 2 * pad) * dpi), 1),
        round(float((tb.height + 2 * pad) * dpi), 1),
    ]


def _legend_rect(fig, axes):
    """图例在**轴内归一坐标**里的矩形 [x0, y0, w, h]，给前端做"只从图例上开始拖"。

    为什么不复用 _axes_rect 的像素坐标：图例锚点是轴内归一坐标，拖拽时
    直接算 (指针 − 抓取偏移) 就是新锚点，少一次换算、也不受 tight 裁剪影响
    （bbox_inches='tight' 只平移裁切、不缩放，轴内坐标因此保持不变）。
    """
    for a in axes:
        leg = getattr(a, '_eis_legend', None)
        if leg is None:
            continue
        try:
            fig.canvas.draw()                      # 图例尺寸要 draw 后才定
            p = leg.get_window_extent().transformed(a.transAxes.inverted())
            return [round(float(p.x0), 4), round(float(p.y0), 4),
                    round(float(p.width), 4), round(float(p.height), 4)]
        except Exception:
            return None
    return None


def _shrink_legend(fig, axes):
    """图例比画幅还宽就按比例缩字号（缩到放得下为止）。

    单栏 89mm 放 6 条「谱名 + 模型名」的图例，原字号能宽到 3.9in（比画幅宽）。
    matplotlib 的 Legend 没有 set_fontsize，所以按新字号把图例**重建**一次，
    重建后再补上文字白描边。4.5pt 是兜底：那种情况本来就该用双栏 183mm，
    或者少画几条谱。
    """
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    w_fig = float(fig.get_size_inches()[0]) * 0.95
    for a in axes:
        leg = getattr(a, '_eis_legend', None)
        kw = getattr(leg, '_eis_kw', None)
        if leg is None or not kw:
            continue
        try:
            # 用户自己填了字号就按他填的来：自动缩字本来是给默认长图例兜底，
            # 不能把显式设的 14pt 又压回 7pt（表现成"字号控件没用"）。
            if not getattr(leg, '_eis_user_fs', False):
                # 约束是**坐标框宽度**，不是画幅宽度：图例画在坐标框里，坐标框
                # 左边还有刻度/轴标签占位，按画幅宽度算出来的图例照样会顶出右边界。
                w_f = min(w_fig, a.get_window_extent(r).width / float(fig.dpi))
                w = leg.get_window_extent(r).width / float(fig.dpi)
                fs = float(kw.get('fontsize') or 7)
                if w > w_f > 0:
                    new = max(4.5, fs * w_f / w)
                    if new < fs - 0.1:
                        outside = bool(getattr(leg, '_eis_outside', False))
                        leg.remove()
                        kw2 = dict(kw, fontsize=new)
                        leg = a.legend(**kw2)
                        leg._eis_outside = outside
                        leg.set_in_layout(outside)
                        halo = getattr(leg, '_eis_halo', 0) or 0
                        if halo:
                            import matplotlib.patheffects as pe
                            for t in leg.get_texts():
                                t.set_path_effects(
                                    [pe.withStroke(linewidth=halo,
                                                   foreground='white')])
                        a._eis_legend = leg
                        fig.canvas.draw()
            # 4.5pt 兜底还放不下（条目实在太多）：贴齐坐标框左上角，
            # 别让 'best' 把它甩到左边盖住 y 刻度。自动档才动，用户摆过的不碰。
            if getattr(a, '_eis_legend_auto', True):
                w2 = leg.get_window_extent(r).width / float(fig.dpi)
                if w2 > a.get_window_extent(r).width / float(fig.dpi):
                    leg.set_loc('upper left')
                    leg.set_bbox_to_anchor((0.0, 1.0), a.transAxes)
        except Exception:
            pass


def _shrink_title(fig, ax):
    """标题比画幅还宽就按比例缩字号。

    指定毫米画幅后不裁边（见 _finish 里的 crop），标题一旦超宽就是被切掉，
    不是被裁到画幅外——所以只能缩。89mm 单栏 + 长谱名/模型名最容易撞上。
    """
    t = ax.title
    if not t.get_text():
        return
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    w_t = t.get_window_extent(r).width / float(fig.dpi)     # 英寸
    w_f = float(fig.get_size_inches()[0]) * 0.98
    if w_t > w_f > 0:
        t.set_fontsize(max(5.5, float(t.get_fontsize()) * w_f / w_t))


def _finish(fig, axes, opts, title_ax=None, meta=None):
    """所有图共用的收尾：轴装饰 → 布局 → 标题 → 出图。

    以前这段在 15 个分支里各写一遍（ax.grid(alpha=.3) 8 处、tight_layout
    8 处、savefig 1 处），任何一处漏了就是"这张图跟别的不一样"。
    现在样式只在这里落地一次：刻度方向、四边框、次刻度、网格、标签留白
    全部由当前主题（figstyle.THEMES）决定，分支里不再出现样式代码。

    meta 不为 None 时，把坐标框像素位置写进 meta['rect']，前端据此把鼠标
    位置换算成轴内坐标（拖图例）。

    opts['fmt'] / opts['dpi'] 决定输出格式：预览用 png+主题 dpi，
    "存图"用 pdf/svg（矢量，投稿可直接放进 AI/Inkscape 改）或 png@300。
    """
    for a in axes:
        FS.decorate(a)
    fig.tight_layout()
    t = opts.get('title')
    if t:
        (title_ax or axes[0]).set_title(t)
    # 指定了毫米画幅就**不裁边**：bbox_inches='tight' 会把画幅改掉（设 89mm
    # 实际输出 91.8mm），投稿尺寸就对不上了。不裁时 tight_layout 已经排好版。
    crop = _FIGSIZE_OVERRIDE[0] is None
    try:
        _shrink_legend(fig, axes)
    except Exception:
        pass
    try:
        _shrink_title(fig, title_ax or axes[0])
    except Exception:
        pass                              # 缩不了就让它超，不影响出图
    if meta is not None:
        try:
            meta['rect'] = _axes_rect(fig, title_ax or axes[0], fig.dpi, crop)
        except Exception:                     # 取不到就退回"不可拖"，不影响出图
            meta['rect'] = None
        try:
            meta['legrect'] = _legend_rect(fig, axes)
        except Exception:
            meta['legrect'] = None
        # 当前图上真实画出来的图例条目：前端「逐条改名」直接照这个列表填，
        # 不用猜模型名，改完整条目就能把括号里的模型名删掉。
        try:
            meta['labels'] = [t.get_text() for a in axes
                              if getattr(a, '_eis_legend', None) is not None
                              for t in a._eis_legend.get_texts()]
        except Exception:
            meta['labels'] = None
    fmt = str(opts.get('fmt') or 'png').lower()
    if fmt not in ('png', 'pdf', 'svg', 'eps'):
        fmt = 'png'
    try:
        dpi = float(opts.get('dpi') or 0)
    except (TypeError, ValueError):
        dpi = 0.0
    # dpi 跟主题走（screen/origin 150、legacy 130）：预览要小、导出再抬高
    if dpi > 0:
        fig.set_dpi(dpi)
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=fig.dpi,
                bbox_inches='tight' if crop else None)
    plt.close(fig)
    return buf.getvalue()


def _model_z_on(rec, mname, f_all):
    """在给定频点上取某模型的 Z，返回复数数组（取不到返回 None）。

    两条路：
      1. mname 在 MODELS 里 → 用参数化 z 函数按频点重算（可覆盖被屏蔽的点）；
      2. 不在 MODELS 里（BAYES_V_K1_W 这类拟合期拼出来的名字）→ 参数不足以
         重建整条谱，改用拟合时落盘的 zfits 曲线；频点不一致时按 log f 插值，
         插值范围外给 NaN（调用方按有限值过滤，不会画出假数据）。
    之前 resid 只认第 1 条，贝叶斯结果因此直接出空图。
    """
    f_all = np.asarray(f_all, float)
    if mname in MODELS:
        row = next((q for q in (rec.get('fits') or [])
                    if q.get('model') == mname), None)
        pn = MODELS[mname].get('param_names') or []
        if row and row.get('params') and pn:
            try:
                pv = np.array([row['params'][k] for k in pn], float)
                return np.asarray(MODELS[mname]['z'](2*np.pi*f_all, pv),
                                  dtype=complex)
            except Exception:
                pass
    zf = (rec.get('zfits') or {}).get(mname)
    ff = np.asarray(rec.get('f') or [], float)
    if not zf or not ff.size:
        return None
    zf = np.asarray(zf[0], float) + 1j*np.asarray(zf[1], float)
    if zf.size != ff.size:
        return None
    if zf.size == f_all.size and np.allclose(ff, f_all):
        return zf
    lf, la = np.log10(ff), np.log10(f_all)
    lo, hi = float(lf.min()), float(lf.max())
    out = np.full(f_all.size, np.nan + 1j*np.nan)
    ok = (la >= lo) & (la <= hi)
    out[ok] = (np.interp(la[ok], lf, zf.real)
               + 1j*np.interp(la[ok], lf, zf.imag))
    return out


def _style_str(opts, key, dflt=''):
    """取字符串型样式项（颜色等）；空值返回 dflt。"""
    v = (opts.get('style') or {}).get(key)
    return str(v) if v not in (None, '', 'auto') else dflt


def _style(opts, key, dflt):
    """从 opts['style'] 取一个逐项样式；没有就返回该图种的默认值。"""
    v = (opts.get('style') or {}).get(key)
    try:
        return float(v) if v not in (None, '', 'auto') else dflt
    except (TypeError, ValueError):
        return dflt


def _legend_label(legend, key, default):
    """图例改名：完整键优先，其次用最长的前缀键（省得输入整个模型名）。

    「MoO3-OER-1.0V=新名」改该谱的数据+拟合两条；
    「MoO3-OER-1.0V 拟合=新名」命中该谱全部拟合条目，不必写出 (模型名)。
    """
    if not legend:
        return default
    if key in legend:
        return legend[key]
    hits = [k for k in legend if k and k in key]
    if hits:
        return legend[max(hits, key=len)]
    return default


def _plot_data(ax, rec, label, opts, phase=False, magnitude=False,
               idx=0, ls_key='ls_ny'):
    """按开关叠加实测点与拟合曲线；逐条样式优先，未设时自动区分。"""
    st = _series_style(rec, opts, idx, ls_key=ls_key)
    if st is None:
        return
    legend = opts.get('legend', {})
    base = _legend_label(legend, label, label)
    # 数据点用全量数组（含被屏蔽的点）：屏蔽点画空心圈留在原位
    z = np.array(rec.get('z_all') or rec['z'])+1j*np.array(rec.get('zi_all') or rec['zi'])
    f = np.array(rec.get('f_all') or rec['f'])
    pcolor, lcolor = st['point'], st['line']
    # 只有一条谱时，"第 0 条/第 1 条谱"这种区分没意义，改成"实测 vs 拟合"
    # 分色——否则换配色在单谱图上一点反应都没有（点和线都是 palette[0]）。
    # 但用户逐条指定过颜色时以他为准，不能被这套默认盖掉。
    if opts.get('_dual') and not st.get('explicit'):
        pcolor = _style_str(opts, 'c_data') or pcolor
        lcolor = _style_str(opts, 'c_fit') or FS.series_color(1)
    ls, marker = st['ls'], st['marker']
    # 逐条样式 > 全局样式面板 > 本图种默认
    ms_pt = st.get('ms') or _style(opts, 'ms', 4.0 if (phase or magnitude) else 3.5)
    lw_ln = st.get('lw') or _style(opts, 'lw', 2.0)
    if opts['show_data'] and marker != 'none':
        if phase:
            y, x = np.degrees(np.arctan2(z.imag, z.real)), f
        elif magnitude:
            y, x = np.abs(z), f
        else:
            y, x = -z.imag, z.real
        # 单谱图只有一条谱，标签再带文件名就是废话（"2EMC1-1_0005mA 数据"），
        # 而且两列图例会宽到压出坐标框。这里只留"实测 / 拟合 · 模型"。
        lab = ('实测' if opts.get('_dual')
               else _legend_label(legend, label+' 数据', base+' 数据'))
        # 坏点下标存在**谱**上（STATE['spectra'][id]['mask']），result 里只有
        # nmask 计数。以前这里读 rec['mask']（result），永远为空——
        # 于是"重拟合剔除坏点"在图上完全看不出来，坏点还是实心点。
        # 按 id 回谱里取真正的下标，才画得出空心灰圈。
        sid = rec.get('id')
        with LOCK:
            spec = STATE['spectra'].get(sid) if sid else None
            raw_mask = list((spec or {}).get('mask') or [])
        mk = np.asarray(raw_mask or (rec.get('mask') or []), int)
        if mk.size:
            # 屏蔽点画成空心灰圈（不进拟合，但留在图上供人工检查）
            bad = np.zeros(len(x), bool)
            bad[mk[mk < len(x)]] = True
            ax.plot(x[~bad], y[~bad], marker=marker, ms=ms_pt,
                    lw=0, color=pcolor, label=lab)
            ax.plot(x[bad], y[bad], marker=marker, ms=ms_pt + 1.0, lw=0,
                    markerfacecolor='none', markeredgecolor='#999999',
                    markeredgewidth=1.2, linestyle='none')
        else:
            ax.plot(x, y, marker=marker, ms=ms_pt,
                    lw=0, color=pcolor, label=lab)
    if opts['show_fit']:
        # 出图模型优先级：全局统一（opts.model）> 逐条样式（st.model）> 自动
        picked = _effective_model(opts, st)
        # picked 不在该谱候选里时回落；不可采纳的谱改画 winner
        mname = _fit_model(rec, picked)
        if picked and picked not in ('auto', mname) \
                and not (rec.get('zfits') and picked in rec['zfits']):
            picked = mname  # 统一模型对该谱无曲线：回落，标注实际模型
        zfr, zfi = rec.get('zfit'), rec.get('zifit')
        xf = np.asarray(f)
        if mname and rec.get('zfits') and mname in rec['zfits']:
            zfr, zfi = rec['zfits'][mname]
        # 后验曲线有独立的密频率网格：只让线更顺，数据点仍用原始 f。
        if mname and rec.get('zfits_plot') and mname in rec['zfits_plot']:
            zfr, zfi = rec['zfits_plot'][mname]
            fp = np.asarray(rec.get('fplot') or [])
            if fp.size == len(zfr):
                xf = fp
            # 旧结果只存了 400 点密网格：低频弧尾单段仍有上百 Ω，图上看得
            # 出折角。这里按已拟合参数在 1200 点重算，只影响线的顺滑度，
            # 不重拟合、不改任何指标；参数缺失时静默退回原曲线。
            #
            # 但 n/a 族（T15–T17）的 param_names 不含 L/include_L，而实际
            # 拟合带了 L（detect_L）——按 param_names 重算会丢掉 L，画出
            # **另一条曲线**，和候选页直接读 zfits_plot 的结果对不上。
            # 这类模型一律不重算，直接用已存的密网格。
            _na = str(mname).startswith(('T15_', 'T16_', 'T17_', 'T18_'))
            if not _na and len(zfr) < 800 and mname in MODELS:
                row = next((q for q in (rec.get('fits') or [])
                            if q.get('model') == mname), None)
                if row and row.get('params'):
                    try:
                        pn = MODELS[mname].get('param_names') or []
                        pv = np.array([row['params'][k] for k in pn], float)
                        fa = np.asarray(rec.get('f_all') or rec.get('f') or [], float)
                        fd = np.logspace(np.log10(fa.min()), np.log10(fa.max()),
                                         1200)
                        zm = MODELS[mname]['z'](2*np.pi*fd, pv)
                        zfr, zfi = zm.real.tolist(), zm.imag.tolist()
                        xf = fd
                    except Exception:
                        pass
        if zfr:
            zf = np.array(zfr)+1j*np.array(zfi)
            if phase:
                y, x = np.degrees(np.arctan2(zf.imag, zf.real)), xf
            elif magnitude:
                y, x = np.abs(zf), xf
            else:
                y, x = -zf.imag, zf.real
            full = label+f" 拟合({mname})"
            lab = (f"拟合 · {mname}" if opts.get('_dual')
                   else _legend_label(legend, full, base+f" 拟合({mname})"))
            ax.plot(x, y, linestyle=ls, lw=lw_ln, color=lcolor, label=lab)
        else:
            ax.plot([], [], linestyle=ls, lw=1.5, color=lcolor,
                    label=_legend_label(legend, label+' 无采纳拟合',
                                        base+' 无采纳拟合'))


def _make_plot(kind, ids, opts=None, meta=None):
    """出图入口：定主题 → 加锁 → 交给 _draw。

    主题只在这一层定（opts['theme']，默认 screen）。_draw 里一个样式参数都不写，
    全部走 figstyle：换主题 = 换一个字符串，不用碰任何画图分支。

    meta：传一个 dict 进来，出图后会被填上 {'rect': [x,y,w,h,iw,ih]}，
    供前端把鼠标位置换算成轴内坐标（拖图例）。
    """
    opts = _default_opts(opts)
    theme = str(opts.get('theme') or 'screen')
    with PLOT_LOCK, FS.apply_theme(theme, opts.get('palette')):
        # 主题只是"一组默认值"，用户在样式面板里逐项改过就以他的为准
        FS.override(**FS.parse_style(opts.get('style')))
        ow, oh = _mm_opt(opts, 'wmm'), _mm_opt(opts, 'hmm')
        _FIGSIZE_OVERRIDE[0] = (ow, oh) if (ow or oh) else None
        try:
            return _draw(kind, ids, opts, meta)
        finally:
            _FIGSIZE_OVERRIDE[0] = None      # 不留到下一次出图


def _default_opts(opts=None):
    """补齐出图参数默认值。原来这段 dict 写在 _make_plot 里，
    调用方要自己拼一份完整的 opts 才能指定主题，容易漏字段。"""
    base = dict(show_data=True, show_fit=True, order='1',
                linecolor='auto', linestyle='auto', pointcolor='auto',
                marker='auto', model='auto', xaxis='auto', models='',
                resms='', styles={}, legendx=1.0, legendy=1.0, title='',
                legend={}, theme='screen', palette='okabe_ito', style={},
                sourceid='', colorder=[], fmt='png', dpi=0)
    if opts:
        base.update(opts)
    return base


def _source_rec(recs, opts):
    """单谱图（电路图/残差图）跟随前端「数据」下拉，别固定画第一条勾选谱。"""
    cid = str(opts.get('sourceid') or '').strip()
    if cid:
        r = _result(cid)
        if r is not None:
            return r
    return recs[0] if recs else None


def _draw(kind, ids, opts, meta=None):
    """按勾选谱出图：compare/bode 同图叠数据与拟合；drt/tafel/rpol 为特征图。

    这里只负责"画什么"——数据、坐标、标注。所有"长什么样"（刻度方向、
    四边框、次刻度、网格、图例底色、画幅、导出）在 _fig/_finish/figstyle 里，
    分支内不出现任何样式字面量。
    """
    recs = [r for sid in ids if (r := _result(sid)) is not None]
    if not recs and kind not in ('kkres', 'kkrec', 'kk'):
        # KK 三种 kind 走谱记录（模型无关检验，不要求先拟合）；其余依赖拟合结果
        return None
    # 点/线默认同色：每条谱由配色板分一个颜色，实测点与拟合线都用这个颜色。
    # 以前单谱走 _dual（实测蓝点 + 拟合橙线），但这会让"一条谱一个颜色"的
    # 视觉约定失效，切换谱时颜色跳来跳去。用户要求点线同色，故不再置 _dual。
    title_ax = None
    if kind == 'bode':
        fig, (axm, axp) = _fig('bode', nrows=2, sharex=True)
        title_ax = axm
        for i, rec in enumerate(recs):
            label = Path(rec['name']).stem
            _plot_data(axm, rec, label, opts,
                       magnitude=True, idx=i, ls_key='ls_ny')
            _plot_data(axp, rec, label, opts,
                       phase=True, idx=i, ls_key='ls_ny')
        for ax in (axm, axp):
            ax.set_xscale('log')
        axm.set_yscale('log')
        axm.set_ylabel('|Z| (Ω)'); axp.set_ylabel('相位 (°)')
        axp.set_xlabel('f (Hz)')
        axm.set_title('Bode：|Z| 与相位（数据点 + 拟合）')
        _legend(axm, opts, ncol=2)
    elif kind in ('compare', 'fit'):
        # Nyquist 已合并：'fit' 只是旧入口的别名，和 'compare' 出完全一样的图。
        # 单条谱 = 只画那一条；多条谱 = 全部叠在一张图上。
        fig, ax = _fig(kind)
        use = recs
        for i, rec in enumerate(use):
            label = Path(rec['name']).stem
            _plot_data(ax, rec, label, opts, idx=i)
        ax.set_xlabel("Z' (Ω)"); ax.set_ylabel("-Z'' (Ω)")
        if len(use) == 1:
            st0 = _series_style(use[0], opts, 0) or {}
            title_model = _fit_model(use[0], _effective_model(opts, st0))
            ax.set_title(f"Nyquist Plot — {Path(use[0]['name']).stem}"
                         f" — {title_model}")
        else:
            gm = str(opts.get('model') or '')
            if gm and gm != 'auto' and not any(
                    rec.get('zfits') and gm in rec['zfits'] for rec in recs):
                gm = ''  # 没有任何谱有该模型曲线：视同未选，标题回落
            ax.set_title('Nyquist Plot — 多条谱对比（数据点 + 采纳拟合）'
                         if gm in ('', 'auto')
                         else f"Nyquist Plot — 多条谱对比（统一模型：{gm}）")
        # 离群尾把半圆压平时才收坐标；正常谱保持 autoscale。
        # 「出图样式」里 nyqclip=0 可关掉这条规则。
        if str(opts.get('nyqclip', '1')).lower() not in ('0', 'false', 'no', 'off'):
            _lim = _nyquist_limit(use)
            if _lim:
                ax.set_xlim(0.0, _lim)
                ax.set_ylim(0.0, _lim)
        _legend(ax, opts, ncol=2)
    elif kind == 'candall':
        # 候选叠图（05 候选模型页）：一条谱的实测点 + 全部候选拟合曲线。
        # 目的不是「看谁贴得好」——残差小的往往是把低频尾巴用贴界的假电容
        # 补出来的；把它们画在一起，那条在窗口外才有峰的曲线就藏不住了。
        rec = recs[0]
        fig, ax = _fig('candall')
        o2 = dict(opts)
        o2['show_fit'] = False
        _plot_data(ax, rec, Path(rec['name']).stem, o2, idx=0)
        zf_all = rec.get('zfits_plot') or rec.get('zfits') or {}
        rows = {r.get('model'): r for r in (rec.get('fits') or [])}
        order = [r.get('model') for r in (rec.get('ranking') or [])
                 if r.get('model') in zf_all]
        order += [m for m in zf_all if m not in order]
        picked = [x for x in str(opts.get('models') or '').split('|') if x]
        if picked:
            order = [m for m in picked if m in zf_all] or order
        for j, m in enumerate(order):
            zr, zi_ = zf_all[m]
            zz = np.asarray(zr, float) + 1j * np.asarray(zi_, float)
            rw = (rows.get(m) or {}).get('rwp_w')
            lab = m + (f'  {rw}%' if rw is not None else '')
            ax.plot(zz.real, -zz.imag, '-', lw=1.5,
                    color=FS.series_color(j), label=lab, zorder=2)
        ax.set_xlabel("Z' (Ω)"); ax.set_ylabel("-Z'' (Ω)")
        ax.set_title(f"Nyquist — {Path(rec['name']).stem} — "
                     + ('指定候选' if picked else '全部候选')
                     + f"（{len(order)} 条）")
        if str(opts.get('nyqclip', '1')).lower() not in ('0', 'false', 'no', 'off'):
            _lim = _nyquist_limit([rec])
            if _lim:
                ax.set_xlim(0.0, _lim)
                ax.set_ylim(0.0, _lim)
        # 图例固定放左上：弧顶在右上，数据点全在弧上，左上这块是空的；
        # 用默认的 _legend（居中偏上）会压在弧顶的数据点上。
        _legend(ax, opts, loc='upper left', ncol=1,
                borderaxespad=.4)
    elif kind in ('kkres', 'kkrec', 'kk'):
        # Lin-KK 出图拆成两张独立单图，出图方式与 03 的拟合图一致
        # （单张 7.5 in 宽、同一套配色/字号/网格，点开可放大）：
        #   kkres = Re / Im 逐点相对残差 vs 频率（诊断标准）
        #   kkrec = Nyquist 测量 vs KK 重建（直观核对）
        # 数据来自谱本身（模型无关），不要求先有拟合结果。
        # 'kk' 保留为 kkres 的旧别名，老页面/旧书签仍能出图。
        #
        # 残差本身是复数：KK 的拟合误差 err=(Z−Z_KK)/|Z|，实部/虚部各自
        # 反映「阻性 / 容性」哪一侧不自洽，只画模 |err| 会把方向信息压掉。
        # 图例一律放到坐标轴外面（下方），不压在数据点上。
        rec = STATE['spectra'].get(ids[0])
        if rec is None:
            return None
        try:
            kk = _kk_analyze(rec)
        except Exception as e:
            raise ValueError(f'Lin-KK 检验失败：{e}') from None
        stem = Path(rec['name']).stem
        mu_txt = 'n/a' if kk['mu'] is None else f"{kk['mu']:.3f}"
        mask = set(kk['mask']); sug = set(kk['suggested'])
        if kind == 'kkrec':
            # Nyquist：测量点 + KK 重建曲线（与拟合图的 Nyquist 同观感）
            z = np.asarray(rec['zre'], float) + 1j*np.asarray(rec['zim'], float)
            zk = (np.asarray(kk['zkk_re'], float)
                  + 1j*np.asarray(kk['zkk_im'], float))
            fig, ax = _fig('kkrec')
            title_ax = ax
            p1, = ax.plot(z.real, -z.imag, 'o', ms=5.0,
                          color=FS.series_color(0), label='测量')
            p2, = ax.plot(zk.real, -zk.imag, '-', lw=1.8,
                          color=FS.series_color(1),
                          label=f"KK 重建（M={kk['M']} RC 串）")
            # 残差图会标红圈（建议）/灰叉（已屏蔽），重建图以前什么都不标——
            # 用户根本看不出哪些点被剔了。补上同一套标记。
            hid = sorted(mask)
            if hid:
                idx = np.asarray(hid, int)
                idx = idx[idx < len(z)]
                p3, = ax.plot(z.real[idx], -z.imag[idx], 'o', ms=8.0,
                              mfc='none', mec='#888888', mew=1.3,
                              ls='none', label=f'已屏蔽 {len(idx)} 点')
            hot = sorted(i for i in sug if i not in mask)
            if hot:
                idx = np.asarray(hot, int)
                idx = idx[idx < len(z)]
                p4, = ax.plot(z.real[idx], -z.imag[idx], 'o', ms=8.5,
                              mfc='none', mec='#d62728', mew=1.5,
                              ls='none', label=f'建议屏蔽 {len(idx)} 点')
            ax.set_xlabel("Z' (Ω)"); ax.set_ylabel("-Z'' (Ω)")
            ax.set_title(f"{stem} — KK 重建 vs 测量"
                         f"（M={kk['M']}, μ={mu_txt}）")
            # 不强制 equal aspect：与 03 的拟合图一致，按画幅给比例，
            # 否则窄频段数据会把 x 轴撑到几千 Ω、图上一大片空白
            # 图例放坐标轴外（下方），不压数据点；新增的屏蔽/建议标记也要列出来
            handles = [p1, p2]
            if hid:
                handles.append(p3)
            if hot:
                handles.append(p4)
            _legend(ax, opts, handles=handles, loc='upper center',
                    bbox_to_anchor=(0.5, -0.13), ncol=2,
                    frameon=False, borderaxespad=0, handletextpad=0.5,
                    columnspacing=1.6)
        else:
            # 残差：Re / Im 各一条相对残差
            f = np.asarray(kk['f'], float)
            rre = np.asarray(kk['res_re'], float) * 100.0
            rim = np.asarray(kk['res_im'], float) * 100.0
            thr = kk['threshold'] * 100.0
            fig, ax = _fig('kkres')
            title_ax = ax
            keep = [i for i in range(f.size) if i not in mask]
            # 纵轴自适应：KK 阈值是 5×median，常常到 ±10%，而残差只有 ±3%，
            # 为了那条线把半张图留白不值得。数据量级定框；阈值线放得下就一起
            # 给出来，放不下就不为它撑高，改在图例里注明超出显示范围。
            _lim, _thr_in = _resid_ylim(np.concatenate([rre, rim]), thr,
                                        floor=1.0)
            l_re, = ax.semilogx(f[keep], rre[keep], '-o', ms=4.2, lw=1.0,
                                color='#1f77b4', label='Re 相对残差', zorder=3)
            l_im, = ax.semilogx(f[keep], rim[keep], '-s', ms=4.0, lw=1.0,
                                color='#ff7f0e', label='Im 相对残差', zorder=3)
            l_th = ax.axhline(thr, color='#d62728', ls='--', lw=1.1,
                              label=(f'阈值 ±{thr:.1f}%' if _thr_in else
                                     f'阈值 ±{thr:.1f}%（超出显示范围）'))
            ax.axhline(-thr, color='#d62728', ls='--', lw=1.1)
            handles = [l_re, l_im, l_th]
            hot = [i for i in keep if i in sug]
            if hot:
                ax.semilogx(f[hot], rre[hot], 'o', ms=8.5, mfc='none',
                            mec='#d62728', mew=1.5, zorder=4)
                ax.semilogx(f[hot], rim[hot], 'o', ms=8.5, mfc='none',
                            mec='#d62728', mew=1.5, zorder=4)
                handles.append(Line2D([], [], marker='o', ls='none', ms=8.5,
                                      mfc='none', mec='#d62728', mew=1.5,
                                      label=f'建议屏蔽 {len(hot)} 点'))
            hidden = sorted(mask)
            if hidden:
                ax.semilogx(f[hidden], rre[hidden], 'x', ms=6,
                            color='#999999', zorder=2)
                ax.semilogx(f[hidden], rim[hidden], 'x', ms=6,
                            color='#999999', zorder=2)
                handles.append(Line2D([], [], marker='x', ls='none', ms=6,
                                      color='#999999',
                                      label=f'已屏蔽 {len(hidden)} 点'))
            ax.set_xscale('log')
            ax.set_xlabel('f (Hz)')
            ax.set_ylabel('相对残差 (%)')
            ax.set_ylim(-_lim, _lim)
            ax.set_title(f"{stem} — KK 残差（M={kk['M']}, μ={mu_txt}）")
            _legend(ax, opts, handles=handles, loc='upper center',
                    bbox_to_anchor=(0.5, -0.16), ncol=5,
                    frameon=False, borderaxespad=0, handletextpad=0.5,
                    columnspacing=1.6)
    elif kind == 'resid':
        # 拟合残差图：采纳模型在**全量**频点上重算（含被屏蔽点，空心标记），
        # Re / Im 相对残差各一条。看模型在哪段频段结构性偏差，Nyquist 图
        # 压得好不代表残差是白的。
        rec = _source_rec(recs, opts)
        if rec is None:
            return None
        # 残差图也必须跟「逐条样式 → 模型」和「统一模型」走：之前这里写死
        # `_effective_model(opts, {})`，把逐条样式丢掉了，右侧选了 V-K1-ZARC-W-L
        # 图上却仍画采纳模型的残差。
        st0 = _series_style(rec, opts, 0) or {}
        mname = _fit_model(rec, _effective_model(opts, st0))
        f_all = np.asarray(rec.get('f_all') or rec.get('f') or [], float)
        if not f_all.size or not mname:
            return None
        z_all = (np.asarray(rec.get('z_all') or rec.get('z'), float)
                 + 1j*np.asarray(rec.get('zi_all') or rec.get('zi'), float))
        zm_all = _model_z_on(rec, mname, f_all)
        if zm_all is None:
            return None
        err = (z_all - zm_all) / np.abs(zm_all)
        ok = np.isfinite(err.real) & np.isfinite(err.imag)
        mask = set((STATE['spectra'].get(rec.get('id')) or {}).get('mask') or [])
        keep = [i for i in range(f_all.size) if i not in mask and ok[i]]
        hidden = [i for i in sorted(mask) if i < ok.size and ok[i]]
        if not keep:
            return None
        fig, ax = _fig('resid')
        title_ax = ax
        # 纵轴按残差量级自适应：原来写死 ±40%，残差都在 ±5% 时整张图一大半
        # 是空的。±5% 判据线放得下就一起收进来，放不下就不为它留白。
        _lim, _ref_in = _resid_ylim(
            np.concatenate([err[keep].real*100, err[keep].imag*100]),
            5.0, floor=2.0)
        # 残差图是单条谱，跟着「逐条样式」里的点大小/线宽走（颜色仍按 Re/Im
        # 区分）。这里只有散点没有连线，所以线宽落在点描边上；描边封顶 2pt，
        # 否则线宽调到 4 以上时标记会糊成一团色块。
        _st = st0
        _ms = _st.get('ms') or 3.0
        # 残差点太多、太密时会糊成一片：单独给一个残差图点大小（03 页输入），
        # 不给就比 Nyquist 图的默认点小一档。
        try:
            _resms = float(opts.get('resms') or 0)
            if _resms > 0:
                _ms = _resms
        except (TypeError, ValueError):
            pass
        _lw = min(_st.get('lw') or 1.0, 2.0)
        ax.axhline(0, color='#666666', lw=1.0)
        for pm in (5, -5):
            ax.axhline(pm, color='#d62728', ls='--', lw=0.9, alpha=.7,
                       label=('±5% 判据' if (pm > 0 and _ref_in) else None))
        ax.semilogx(f_all[keep], err[keep].real*100, 'o',
                    ms=_ms, mew=_lw,
                    color='#1f77b4', label="Re 相对残差")
        ax.semilogx(f_all[keep], err[keep].imag*100, 's',
                    ms=_ms, mew=_lw,
                    color='#ff7f0e', label="Im 相对残差")
        if hidden:
            ax.semilogx(f_all[hidden], err[hidden].real*100, 'o', ms=_ms + 1.5,
                        mfc='none', mec='#999999', mew=max(_lw, 1.2),
                        label=f'已屏蔽 {len(hidden)} 点')
        ax.set_xscale('log')
        ax.set_xlabel('f (Hz)'); ax.set_ylabel('相对残差 (%)')
        ax.set_ylim(-_lim, _lim)
        ax.set_title(f"{Path(rec['name']).stem} — 残差（{mname}）")
        _legend(ax, opts, ncol=3)
    elif kind == 'drt':
        fig, ax = _fig('drt')
        orders = [1, 2] if str(opts['order']) == 'both' else [int(opts['order'])]

        # DRTtools 同款 Gaussian-RBF DRT（复数联合、精确导数惩罚）
        gk = dict(mode=str(opts.get('drtgrid', 'pyDRTtools')),
                  lambda_method=str(opts.get('drtlmode', 'cv1se')).lower(),
                  lam=float(opts.get('drtlambda', 1e-3)),
                  shape_coeff=float(opts.get('drtshape', 0.5)),
                  include_L=bool(opts.get('drtL', False)),
                  fast_dec=float(opts.get('drtfastdec', 2)),
                  slow_dec=float(opts.get('drtslowdec', 1)),
                  cv_k=int(opts.get('drtcvk', 3)),
                  cv_robust=bool(opts.get('drtcvrobust', False)),
                  basis=('pwl' if str(opts.get('drtmodel', 'gauss')).lower()
                         in ('pwl', 'piecewise', 'piecewise_linear')
                         else 'gaussian'))
        if gk['basis'] == 'pwl' and gk['mode'] not in ('padded',):
            # PWL 支持 τ=1/f 与 padded；extended 是 RBF 的固定 81 点网格
            gk['mode'] = 'pyDRTtools'
        # 所有谱共用一个 log τ 显示网格（pyDRTtools 两端多留 0.5 dec）
        pad = 0.5*np.log(10) if gk['mode'] == 'pyDRTtools' else 0.0
        lo = min(np.log(1.0/np.max(np.asarray(r['f'], float))) - pad
                 for r in recs)
        hi = max(np.log(1.0/np.min(np.asarray(r['f'], float))) + pad
                 for r in recs)
        grid_lg = np.linspace(lo, hi, 600)
        grid_tau = np.exp(grid_lg)
        # 数据频窗边界：τ=1/f 端点；默认只画窗内，取消勾选才显示窗外淡橙区
        win_lo = min(1.0/np.max(np.asarray(r['f'], float)) for r in recs)
        win_hi = max(1.0/np.min(np.asarray(r['f'], float)) for r in recs)
        no_clip = bool(opts.get('drtnoclip', True))
        if no_clip:
            m = (grid_tau >= win_lo) & (grid_tau <= win_hi)
            grid_lg, grid_tau = grid_lg[m], grid_tau[m]
        else:
            ax.axvspan(np.exp(lo), win_lo, color='#FAC775', alpha=.13, lw=0)
            ax.axvspan(win_hi, np.exp(hi), color='#FAC775', alpha=.13, lw=0)
            for tv in (win_lo, win_hi):
                ax.axvline(tv, color='#BA7517', ls=':', lw=0.9, alpha=.8)
        chosen_lams = []
        for i, rec in enumerate(recs):
            st = _series_style(rec, opts, i, ls_key='ls_drt')
            if st is None:
                continue
            f = np.array(rec['f'])
            z = np.array(rec['z'])+1j*np.array(rec['zi'])
            stem = Path(rec['name']).stem
            stem = _legend_label(opts.get('legend', {}), stem, stem)
            try:
                for od in orders:
                    res = _drt_gauss_curve(f, z, order=od, **gk)
                    chosen_lams.append(res['lambda_'])
                    # 每条谱的中心 τ 网格可能不同，插值到公共显示网格
                    g = np.interp(grid_lg, np.log(res['tau']), res['gamma'])
                    if opts.get('drtsmooth'):
                        # 压掉 RBF 逐频点带来的 <1% 起伏；只在显示层做，
                        # 峰表 / 导出仍是原始 gamma，避免改峰位和 Rp。
                        from scipy.signal import savgol_filter
                        win = min(31, (len(g) // 2) * 2 - 1)
                        if win >= 5:
                            g = savgol_filter(g, win, 3)
                    ls = st['ls'] if (len(orders) == 1 or od == 1) else _alt_ls(st['ls'])
                    tag = f"{od}阶" if len(orders) > 1 else ''
                    ax.semilogx(grid_tau, g, linestyle=ls, marker='',
                                color=st['line'], lw=(st.get('lw') or 1.8),
                                label=f"{stem} {tag}".strip())
            except Exception as e:
                ax.plot([], [], linestyle=st['ls'], color=st['line'],
                        label=f"{stem} 计算失败({type(e).__name__})")
        # 积分是 ∫γ dlnτ = Rp，dlnτ 无量纲，故 γ(lnτ) 量纲为 Ω；
        # Ω/s 对应的是 γ(τ)=γ(lnτ)/τ，别混用。
        ax.set_ylabel('γ(lnτ) (Ω)')
        lm = gk['lambda_method']
        if lm == 'manual' or not chosen_lams:
            lt = f"手动 λ={gk['lam']:g}"
        elif lm.startswith('cv'):
            lt = f"CV1SE λ={float(np.median(chosen_lams)):.2g}"
        else:
            lt = f"GCV λ={float(np.median(chosen_lams)):.2g}"
        otxt = '1+2阶' if len(orders) > 1 else f'{orders[0]}阶'
        if opts.get('drtsmooth'):
            otxt += ' · 平滑显示'
        btxt = 'PWL' if gk['basis'] == 'pwl' else 'Gaussian'
        ax.set_title(f"DRTtools DRT · {btxt} · {lt} · {otxt}")
        ax.set_xlabel('τ (s)')
        _legend(ax, opts, ncol=2)
    elif kind in ('tafel', 'rpol'):
        fig, ax = _fig('tafel')
        rows = []
        # 横轴优先用电流：一批「2EMC1-1_0050mA」这种文件名只有电流、没有电位，
        # 以前只能退化成导入序号（图上 1..9 的那个 bug）。
        want = str(opts.get('xaxis') or 'auto')
        cur_list = [rec.get('current_mA')
                    if rec.get('current_mA') is not None
                    else _infer_current(rec['name']) for rec in recs]
        pot_list = [rec.get('potential_V') for rec in recs]
        has_cur = all(v is not None and np.isfinite(v) for v in cur_list)
        has_pot = all(v is not None and np.isfinite(v) for v in pot_list)
        if want == 'current' or (want == 'auto' and has_cur and not has_pot):
            xmode = 'current'
        elif want == 'potential' or (want == 'auto' and has_pot):
            xmode = 'potential'
        elif want == 'index':
            xmode = 'index'
        else:
            xmode = 'potential'
        for i, rec in enumerate(recs):
            cond_inf, _ = _infer_cond_pot(rec['name'])
            cond = rec.get('condition') or cond_inf
            if xmode == 'current':
                cv = rec.get('current_mA')
                xval = (float(cv) if cv is not None
                        else float(_infer_current(rec['name'])))
                if not np.isfinite(xval):
                    xval = i + 1
            elif xmode == 'potential':
                xval = (float(rec['potential_V'])
                        if rec.get('potential_V') is not None
                        and np.isfinite(rec['potential_V']) else i + 1)
            else:
                xval = i + 1
            rows.append((cond, float(xval), _rpol_01hz(rec),
                         Path(rec['name']).stem, i))
        legend = opts.get('legend', {})
        for cond in dict.fromkeys(r[0] for r in rows):
            sub = sorted([r for r in rows if r[0] == cond], key=lambda x: x[1])
            idx0 = sub[0][4]
            st = _series_style(recs[idx0], opts, idx0, ls_key='ls_drt')
            if st is None:
                continue
            v = [r[1] for r in sub]; rp = [r[2] for r in sub]
            cond = legend.get(cond, cond)
            y = ([np.log10(1.0/r) if r > 0 else np.nan for r in rp]
                 if kind == 'tafel' else rp)
            mk = '' if st['marker'] == 'none' else st['marker']
            ax.plot(v, y, linestyle=st['ls'], marker=mk,
                    color=st['line'], markerfacecolor=st['point'],
                    markeredgecolor=st['point'],
                    lw=(st.get('lw') or 1.5), ms=(st.get('ms') or 6),
                    label=cond)
        xlabel = {'current': '电流 (mA)', 'potential': '电位 (V)',
                  'index': '导入序号'}[xmode]
        if xmode != 'index':
            xlabel += '（缺该值时按导入序号）'
        ax.set_xlabel(xlabel)
        if kind == 'tafel':
            ax.set_ylabel('log10(1/Rpol,0.1Hz)')
            ax.set_title('伪 Tafel：1/Rpol,0.1Hz vs ' + xlabel.split('（')[0]
                         + '（模型无关）')
        else:
            ax.set_ylabel('Rpol,0.1Hz (Ω)'); ax.set_yscale('log')
            ax.set_title('Rpol,0.1Hz 阻抗对比 vs ' + xlabel.split('（')[0]
                         + '（模型无关）')
        _legend(ax, opts, )
    elif kind == 'circuit':
        # 电路图只画一条谱。以前固定取 recs[0]，多谱勾选时上方「数据」
        # 下拉切到谁都不变，看着像切换坏了；现在按 sourceid 取谱。
        rec = _source_rec(recs, opts)
        if rec is None:
            return None
        st0 = _series_style(rec, opts, 0) or {}
        picked = _picked_model(rec, _effective_model(opts, st0))
        # 电路图不需要曲线，只要该模型拟合过（有 params）就能画
        want = _effective_model(opts, st0)
        if want and want != 'auto' and any(f['model'] == want for f in rec.get('fits', [])):
            picked = want
        if not picked:
            picked = 'M1_Rs_RctCPE'
        params = next((f['params'] for f in rec.get('fits', [])
                       if f['model'] == picked), {})
        # 电路图只认权威 result_meta：把所选候选的 result_meta 原样放进
        # params 视图，draw_circuit 优先读 result_meta.circuit_spec。
        # 这里不复制、不改写候选的 params 本体，仅拼一个传参视图；
        # 旧结果没有 result_meta 时 draw_circuit 会退回 params.spec。
        _fit = next((f for f in rec.get('fits', [])
                     if f['model'] == picked), None)
        if _fit is not None:
            _meta = _fit.get('result_meta') or _fit.get('params', {}).get('result_meta')
            if _meta:
                params = dict(params)
                params['result_meta'] = _meta
        # 画幅随层数长高：n/a 族每多一层就多一对横轨，固定 4.5 in 会把
        # 6 个单位的纵向压扁，R_ad/L_ad 的标签就压在元件符号上
        _mp = str(picked).upper()
        _h = 4.5
        if 'T18' in _mp or 'NESTED3' in _mp:
            _h = 6.6
        elif 'T16' in _mp or 'NESTED2' in _mp:
            _h = 5.6
        fig, ax = _fig('circuit', height=_h)
        from circuit_draw import draw_circuit
        show_vals = str(opts.get('values', '1')).lower() not in ('0', 'false', 'no', '')
        draw_circuit(ax, picked, params, stem=Path(rec['name']).stem,
                     show_values=show_vals)
        # 数据来源小标题（左对齐、小字灰色）：文件名 + 电位 + 采纳的电路模型。
        # 用户在「图标题」里填了内容时，末尾的 opts['title'] 会覆盖这一行。
        _src = f"数据来源：{rec['name']}"
        _pot = rec.get('potential_V')
        if _pot is not None:
            try:
                _src += f"（{float(_pot):.1f} V）"
            except (TypeError, ValueError):
                pass
        # 旧版贝叶斯结果只落了 R_inf/Rw/W/s_rel/Aw，没有逐弧的 R_i/n_i/Q_i，
        # 图下数值行会只剩 Rs 和扩散项。不说明的话看着就是「数值丢了」。
        # 中文在电路图那套字体下是方块，所以这句放在标题行（用中文字体），
        # 不塞进 draw_circuit。
        _hint = ''
        if re.match(r'BAYES_V_K\d+', str(picked).upper()) and 'R1' not in params:
            _hint = ' ｜ 旧版拟合结果缺逐弧 R/CPE 数值，重新拟合即可显示'
        ax.set_title(f"{_src} · {picked}{_hint}", loc='left',
                     fontsize=9.5, color='#555555')
    else:
        return None

    if title_ax is None:
        title_ax = ax
    # 收尾统一走 _finish：轴装饰（四边框/刻度/次刻度/网格）+ 布局 + 标题 + 出图。
    # 分支里不再出现 grid/tight_layout/savefig 这类样式代码。
    return _finish(fig, fig.axes, opts, title_ax, meta)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, data, ctype='application/json; charset=utf-8', code=200,
              extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200, extra=None):
        self._send(json.dumps(_finite(obj), ensure_ascii=False,
                              default=str).encode('utf-8'), code=code,
                   extra=extra)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        one = lambda k, d='': (q.get(k) or [d])[0]
        if u.path in ('/', '/index.html'):
            p = PANEL / 'panel.html'
            if not p.exists():
                return self._json({'error': 'panel.html 缺失'}, 404)
            return self._send(p.read_bytes(), 'text/html; charset=utf-8')
        if u.path == '/api/health':
            # rev/caps 是给前端做「代码是否真的加载了」的握手：Python 模块在进程
            # 启动时加载，改了 server.py 不重启就还是旧逻辑，页面却已经是新的。
            # 前端发现 caps 缺项时直接提示「重启面板」，不用再猜。
            return self._json({'ok': True, 'service': 'eis-batch-panel',
                               'rev': _server_rev(),
                               'rev_file': _file_rev(),
                               'stale': _is_stale(),
                               'caps': {'finite_json': True, 'custom': True,
                                        'persist': True,
                                        # KK 相关能力：谱体检页先握手再放行，
                                        # 旧进程没有 /api/kk，前端直接提示重启，
                                        # 不会再把 404 的「未知端点」丢给用户
                                        'kk': True, 'kk_plot': True,
                                        'mask_kk': True,
                                        # 导出接口版本：2 = 可选表/格式/表头，
                                        # 旧进程只有一表 CSV，前端据此提示重启
                                        'export': 2,
                                        # 会话快照/回收站：旧进程没有这三个端点
                                        'session': True, 'trash': True}})
        if u.path == '/api/models':
            from fit_engine import (MODEL_CIRCUIT, ALIAS, MODELS as _MODELS,
                                    K_SCAN_MAX, NA_LABELS, name_family)
            return self._json({'ok': True,
                               'models': [dict(name=n,
                                               label=(NA_LABELS.get(n)
                                                      or _MODELS[n].get('label')),
                                               desc=MODEL_DESC.get(n, ''),
                                               circuit=MODEL_CIRCUIT.get(n, ''),
                                               alias=ALIAS.get(n),
                                               K=_MODELS[n].get('K'),
                                               diffusion=_MODELS[n].get('diffusion'),
                                               with_L=_MODELS[n].get('with_L'),
                                               family=(name_family(n) or 'V'))
                                          for n in MODEL_NAMES],
                               'families': [dict(key=k, label=FAMILY_LABELS.get(k, k),
                                                 models=FAMILY_MODELS[k])
                                            for k in FAMILY_VISIBLE],
                               'k_scan_max': K_SCAN_MAX,
                               'naming': 'V-K<K>-<弧类型>[-<扩散>][-L]；'
                                         'X-{PALL|QSER|RSER}-K<K>-ZARC-{W|Ws|Wo}；'
                                         '扩散 W=半无限, Ws=有限长透射(tanh), '
                                         'Wo=有限长阻挡(coth)；与 bmdrt bm_diff 同式。'
                                         'X 特殊弧 τ_form 非物理 ZARC 时间常数'})
        if u.path == '/api/spectra':
            with LOCK:
                items = [{k: v for k, v in s.items() if k not in ('f','zre','zim')}
                         for s in STATE['spectra'].values()]
            return self._json({'ok': True, 'spectra': items})
        if u.path == '/api/points':
            # 原始数据点：给左侧编辑表用。`/api/spectra` 故意不回 f/zre/zim
            # （谱表只要元信息，几十条谱的原始点会让列表接口涨到几百 KB），
            # 所以单开一个按 id 取的端点。
            sid = one('id')
            with LOCK:
                rec = STATE['spectra'].get(sid)
                if rec is None:
                    return self._json({'ok': False, 'error': '谱不存在'}, 404)
                return self._json({'ok': True, 'id': sid,
                                   'name': rec.get('name') or sid,
                                   'n': int(rec.get('n') or 0),
                                   'f': list(rec.get('f') or []),
                                   'zre': list(rec.get('zre') or []),
                                   'zim': list(rec.get('zim') or [])})
        if u.path == '/api/session/list':
            return self._json({'ok': True, 'dir': str(SNAP_DIR),
                               'files': _snap_rows()})
        if u.path == '/api/job':
            with LOCK:
                job = STATE['jobs'].get(one('id'))
            return self._json({'ok': bool(job), 'job': job})
        if u.path == '/api/results':
            with LOCK:
                items = [{k: v for k, v in r.items()
                          if k not in ('f','z','zi','zfit','zifit','zfits',
                                       'zfits_plot','fplot',
                                       'f_all','z_all','zi_all')}
                         for r in STATE['results'].values()]
            for it in items:                       # 旧结果补算采纳门槛标记
                # `adopt` 键存在但为 None 是**最常见的旧结果**（旧版把 None 落盘了，
                # 表示当时可采纳）；只判 `'adopt' not in it` 会让中段新门在这批
                # 结果上永远不生效。所以 None 也补算——补算只读、不写回 state。
                #
                # **必须用 STATE 里的原始 rec 补算**：`items` 已经把 f/z/zfits 这些
                # 大数组剥掉了（避免每次刷新传几十 MB），而中段门要用落盘曲线现算
                # band——拿剥过的 item 去算只会静默失败、返回 None，看起来像
                # 「已判定可采纳」，比不补算更有害。
                if it.get('adopt') is None:
                    with LOCK:
                        raw = STATE['results'].get(it.get('id')) or it
                    ad = _adopt_of(raw)
                    it['adopt'] = ad
                    if ad:                         # 理由也补上，与重拟合后一致
                        it['reason'] = adopt_note(ad) + (it.get('reason') or '')
                        if ad.get('mid_flank'):
                            it['reason'] += ('；中段对照：'
                                             + mid_flank_note(ad['mid_flank']))
                else:
                    it['adopt'] = it.get('adopt')
                    # 旧版落盘的 ok=False 只有全谱门，没有中段对照；补一句中段
                    # 侧翼（若现算有），避免「全谱打平却被标不可采纳」无解释。
                    if '中段' not in (it.get('reason') or ''):
                        with LOCK:
                            raw = STATE['results'].get(it.get('id')) or {}
                        _ad2 = _adopt_of({**raw, 'adopt': None})
                        if _ad2 and _ad2.get('mid_flank'):
                            it['reason'] = ((it.get('reason') or '')
                                            + '；中段对照：'
                                            + mid_flank_note(_ad2['mid_flank']))
            for it in items:                       # 旧结果补电流（不写回 state）
                if it.get('current_mA') is None:
                    cv = _infer_current(it.get('name') or '')
                    if np.isfinite(cv):
                        it['current_mA'] = float(cv)
            return self._json({'ok': True, 'results': items})
        if u.path == '/api/candidates':
            """候选模型页的数据：一条谱的全部候选 + AICc/Δ + 可辨识性判定。

            只读，不重跑拟合（AICc 由已存 BIC 反推），所以旧结果也能看。
            """
            sid = one('id')
            with LOCK:
                rec = STATE['results'].get(sid)
            if rec is None:
                return self._json({'ok': False, 'error': '结果不存在'}, 404)
            try:
                out = _cand_rows(rec)
            except Exception as e:
                return self._json({'ok': False,
                                   'error': f'{type(e).__name__}: {e}'}, 400)
            return self._json(dict(ok=True, id=sid, name=rec.get('name'),
                                   potential_V=rec.get('potential_V'),
                                   reason=rec.get('reason'), **out))
        if u.path == '/api/kk':
            """Lin-KK 检验（JSON）：残差/重建数组 + M/μ + 建议坏点。

            谱体检页用：先拿这份 JSON 填信息行与「应用建议」，再请求
            /api/plot?kind=kk 出图。数组直接给前端，页面不二次解析图。
            """
            sid = one('id')
            with LOCK:
                rec = STATE['spectra'].get(sid)
            if rec is None:
                return self._json({'ok': False, 'error': '谱不存在'}, 404)
            try:
                kk = _kk_analyze(rec)
            except Exception as e:
                return self._json({'ok': False,
                                   'error': f'Lin-KK 检验失败：'
                                            f'{type(e).__name__}: {e}'}, 400)
            return self._json({'ok': True, 'id': sid, 'name': rec.get('name'),
                               **kk})
        if u.path == '/api/plot':
            ids_raw = one('ids')
            ids = ([x for x in ids_raw.split('|') if x] if '|' in ids_raw
                   else [x for x in ids_raw.split(',') if x])
            # DRTtools 同款 Gaussian-RBF DRT 参数
            def _num(key, dflt):
                try:
                    return float(one(key, str(dflt)))
                except ValueError:
                    return float(dflt)
            try:
                drtL = one('drtL', '0').lower() in ('1', 'true', 'yes', 'on')
            except Exception:
                drtL = False
            try:
                legend = json.loads(one('legend', '{}')) or {}
                if not isinstance(legend, dict):
                    legend = {}
            except (ValueError, TypeError):
                legend = {}
            try:
                styles = json.loads(one('styles', '{}')) or {}
                if not isinstance(styles, dict):
                    styles = {}
            except (ValueError, TypeError):
                styles = {}
            # 全局样式（主题之上逐项覆盖）：字号/刻度/边框/网格/图例底色/点线颜色。
            # 以前这层没接：figstyle.parse_style 收到空字典，样式面板等于摆设。
            try:
                style = json.loads(one('style', '{}')) or {}
                if not isinstance(style, dict):
                    style = {}
            except (ValueError, TypeError):
                style = {}
            try:
                legendx = float(one('legendx', '1.0'))
                legendy = float(one('legendy', '1.0'))
            except ValueError:
                legendx, legendy = 1.0, 1.0
            opts = dict(show_data=one('data', '1') != '0',
                        show_fit=one('fit', '1') != '0',
                        order=one('order', '1'),
                        linecolor=one('linecolor', 'auto'),
                        linestyle=one('linestyle', 'auto'),
                        pointcolor=one('pointcolor', 'auto'),
                        marker=one('marker', 'auto'), model=one('model', 'auto'),
                        xaxis=one('xaxis', 'auto'), models=one('models', ''),
        resms=one('resms', ''),
        # 单谱图（电路图/残差图）按前端上方「数据」下拉选谱
        sourceid=one('sourceid', '') or one('circuitid', ''),
        styles=styles, style=style,
                        # 全部结果的固定顺序（前端 results），用于自动配色对齐取色器
                        colorder=[x for x in one('colorder', '').split('|') if x],
                        legendx=legendx, legendy=legendy,
                        title=one('title', ''), legend=legend,
                        drtmodel=one('drtmodel', 'gauss'),
                        drtgrid=one('drtgrid', 'pyDRTtools'),
                        drtlmode=one('drtlmode', 'cv1se'),
                        drtlambda=_num('drtlambda', 1e-3),
                        drtshape=_num('drtshape', 0.5),
                        drtL=drtL,
                        drtnoclip=one('drtnoclip', '1').lower() in ('1', 'true', 'yes', 'on'),
                        # 仅显示平滑：不改拟合/λ 选择/逐峰表，导出默认不带
                        drtsmooth=one('drtsmooth', '0').lower() in ('1', 'true', 'yes', 'on'),
                        drtfastdec=_num('drtfastdec', 2),
                        drtslowdec=_num('drtslowdec', 1),
                        drtcvk=int(_num('drtcvk', 3)),
                        drtcvrobust=one('drtcvrobust', '0').lower() in ('1', 'true', 'yes', 'on'),
                        # 出图主题：screen（面板预览）/ origin（仿 Origin）/ journal（期刊单栏）
                        theme=one('theme', 'screen'),
                        palette=one('palette', 'okabe_ito'),
                        # 输出格式：预览 png；「存图」pdf/svg/png@300
                        fmt=one('fmt', 'png').lower(),
                        dpi=_num('dpi', 0))
            meta = {}
            png = _make_plot(one('kind', 'compare'), ids, opts, meta)
            if png is None:
                return self._json({'error': '无可绘图数据'}, 404)
            # 图例编辑面板要拿「当前图上真实画出来的条目」，复用同一套出图参数，
            # 否则改名框里的名字和图上对不上。
            if one('labels', '0').lower() in ('1', 'true', 'yes', 'on'):
                return self._json({'ok': True, 'labels': meta.get('labels') or []})
            # 坐标框像素位置：前端拿它把鼠标坐标换算成轴内归一坐标（拖图例）
            extra = {}
            if meta.get('rect'):
                extra['X-Axes-Rect'] = ','.join(f'{v:g}' for v in meta['rect'])
            if meta.get('legrect'):
                extra['X-Legend-Rect'] = ','.join(f'{v:g}' for v in meta['legrect'])
            fmt = str(opts.get('fmt') or 'png').lower()
            ctype = {'pdf': 'application/pdf',
                     'svg': 'image/svg+xml',
                     'eps': 'application/postscript'}.get(fmt, 'image/png')
            if one('dl', '0') in ('1', 'true', 'yes', 'on'):
                # 存图：给个像样的文件名，别让浏览器存成 "plot(3).pdf"
                name = one('name', 'EIS_plot').strip() or 'EIS_plot'
                name = re.sub(r'[\\/:*?"<>|\s]+', '_', name)[:80]
                extra['Content-Disposition'] = \
                    f'attachment; filename="{name}.{fmt}"'
            return self._send(png, ctype, extra=extra)
        if u.path == '/api/drtpeaks':
            """逐峰表：积分电阻 / λ 敏感性 / 窗口边缘 / 是否为内部峰。"""
            ids_raw = one('ids')
            ids = ([x for x in ids_raw.split('|') if x] if '|' in ids_raw
                   else [x for x in ids_raw.split(',') if x])
            def _num2(key, dflt):
                try:
                    return float(one(key, str(dflt)))
                except ValueError:
                    return float(dflt)
            try:
                pL = one('drtL', '0').lower() in ('1', 'true', 'yes', 'on')
            except Exception:
                pL = False
            pkw = dict(lam=_num2('drtlambda', 1e-3),
                       mode=str(one('drtgrid', 'pyDRTtools')),
                       lambda_method=str(one('drtlmode', 'cv1se')).lower(),
                       derivative_order=int(_num2('order', 1)),
                       shape_coeff=_num2('drtshape', 0.5),
                       include_L=pL,
                       fast_dec=_num2('drtfastdec', 2),
                       slow_dec=_num2('drtslowdec', 1),
                       cv_k=int(_num2('drtcvk', 3)),
                       cv_robust=one('drtcvrobust', '0').lower() in ('1', 'true', 'yes', 'on'),
                       basis=('pwl' if str(one('drtmodel', 'gauss')).lower()
                              in ('pwl', 'piecewise', 'piecewise_linear')
                              else 'gaussian'))
            if pkw['derivative_order'] not in (1, 2):
                pkw['derivative_order'] = 1
            if pkw['basis'] == 'pwl' and pkw['mode'] not in ('padded',):
                pkw['mode'] = 'pyDRTtools'
            from drt_gaussian import analyze_peaks
            rows = []
            for sid in ids:
                rec = _result(sid)
                if rec is None:
                    continue
                try:
                    f = np.asarray(rec['f'], float)
                    z = np.asarray(rec['z'], float) + 1j*np.asarray(rec['zi'], float)
                    r = analyze_peaks(f, z, **pkw)
                    r['id'] = sid
                    r['name'] = rec['name']
                    rows.append(r)
                except Exception as e:
                    rows.append(dict(id=sid, name=rec.get('name', sid),
                                     error=f'{type(e).__name__}: {e}', peaks=[]))
            return self._json({'ok': True, 'rows': rows, 'params': pkw})
        if u.path == '/api/drtpersist':
            """MC 峰持久性：给定噪声模型下每个 DRT 峰的重现率（只读）。

            与 /api/drtpeaks 同一套 DRT 参数，另加：
              nmc=50      重采样次数（上限 2000）
              noise=auto  auto|kk|manual；auto=KK 可用就用 KK，否则退回 DRT 残差
              rel=        手动相对噪声（noise=manual 或给了它就直接用它）
              dex=0.15    峰匹配容差（log10 τ）
              seed=0
            返回的 persistence 是**条件概率**（只在 noise_model 假设下成立），
            noise_model / noise_rel 必须跟着结果一起展示，否则数字无法复现。
            """
            ids_raw = one('ids')
            ids = ([x for x in ids_raw.split('|') if x] if '|' in ids_raw
                   else [x for x in ids_raw.split(',') if x])

            def _num3(key, dflt):
                try:
                    return float(one(key, str(dflt)))
                except ValueError:
                    return float(dflt)
            try:
                pL = one('drtL', '0').lower() in ('1', 'true', 'yes', 'on')
            except Exception:
                pL = False
            pkw = dict(lam=_num3('drtlambda', 1e-3),
                       mode=str(one('drtgrid', 'pyDRTtools')),
                       lambda_method=str(one('drtlmode', 'cv1se')).lower(),
                       derivative_order=int(_num3('order', 1)),
                       shape_coeff=_num3('drtshape', 0.5),
                       include_L=pL,
                       fast_dec=_num3('drtfastdec', 2),
                       slow_dec=_num3('drtslowdec', 1),
                       basis=('pwl' if str(one('drtmodel', 'gauss')).lower()
                              in ('pwl', 'piecewise', 'piecewise_linear')
                              else 'gaussian'))
            if pkw['derivative_order'] not in (1, 2):
                pkw['derivative_order'] = 1
            if pkw['basis'] == 'pwl' and pkw['mode'] not in ('padded',):
                pkw['mode'] = 'pyDRTtools'
            noise = str(one('noise', 'auto')).lower()
            rel_raw = one('rel', '')
            noise_rel = None
            if rel_raw not in ('', 'nan'):
                try:
                    noise_rel = float(rel_raw)
                except ValueError:
                    noise_rel = None
            if noise_rel is not None and noise_rel <= 0:
                noise_rel = None
            if noise_rel is not None:
                noise = 'manual'
            n_mc = int(max(1, min(2000, _num3('nmc', 50))))
            dex = float(max(1e-3, _num3('dex', 0.15)))
            seed = int(_num3('seed', 0))
            from drt_gaussian import drt_persistence
            rows = []
            for sid in ids:
                rec = _result(sid)
                if rec is None:
                    continue
                t0 = time.time()
                try:
                    f = np.asarray(rec['f'], float)
                    z = np.asarray(rec['z'], float) + 1j*np.asarray(rec['zi'], float)
                    r = drt_persistence(f, z, n_mc=n_mc, noise=noise,
                                        noise_rel=noise_rel, delta_dex=dex,
                                        seed=seed, **pkw)
                    r['id'] = sid
                    r['name'] = rec.get('name')
                    r['elapsed_s'] = round(time.time() - t0, 3)
                    rows.append(r)
                except Exception as e:
                    rows.append(dict(id=sid, name=rec.get('name', sid),
                                     error=f'{type(e).__name__}: {e}',
                                     peaks=[]))
            return self._json({'ok': True, 'rows': rows,
                               'params': dict(pkw, n_mc=n_mc, noise=noise,
                                              noise_rel=noise_rel, dex=dex,
                                              seed=seed)})
        if u.path == '/api/export':
            """导出：范围 / 内容 / 格式 / 表头都由前端传，默认「勾选的全部表」。

            ids=all|a|b  what=summary,params,nyquist,bode,resid,drt,peaks,kk,rpol
            fmt=xlsx|zip|csv  header=1|0  fitall=1（拟合线含全部候选）
            model=名字 只导这一条拟合线；默认不可采纳改用 winner
            按图拆：每条谱、每张图各一个数据集，Origin 直接可用
            drt* 与 /api/plot 同口径，保证导出的 DRT 与屏幕上是同一条。
            """
            import export_data
            ids_raw = one('ids') or 'all'
            with LOCK:
                items = list(STATE['results'].values())
                specs = dict(STATE['spectra'])
            if ids_raw not in ('all', '*'):
                want = [x for x in re.split(r'[|,]', ids_raw) if x]
                order = {sid: i for i, sid in enumerate(want)}
                items = [r for r in items if r.get('id') in order]
                items.sort(key=lambda r: order.get(r.get('id'), 1 << 30))
            if not items:
                return self._json({'error': '没有可导出的结果'}, 404)
            # 旧结果补算采纳标记（汇总表的 adoptable 列要用），只动副本
            items = [dict(r, adopt=_adopt_of(r)) for r in items]
            what = [w.strip() for w in (one('what') or '').split(',') if w.strip()]
            if not what:
                what = ['summary', 'params', 'nyquist', 'bode', 'resid']
            # 旧前端/旧书签：data=实测点、spec=实测+拟合+残差、fit=拟合线，
            # 现在都并进按图拆分的 nyquist/bode/resid
            what = [{'data': 'nyquist', 'spec': 'nyquist', 'fit': 'nyquist'}
                    .get(w, w) for w in what]
            fmt = (one('fmt') or 'xlsx').lower()
            header = (one('header', '1') or '1').lower() not in (
                '0', 'false', 'no', 'off')
            fit_all = (one('fitall', '0') or '0').lower() in (
                '1', 'true', 'yes', 'on')
            # 指定模型画拟合线：留空走默认（不可采纳→winner），
            # 指定后该谱没有这条曲线就只导实测点，不偷偷换线。
            fit_model = str(one('model', '') or '').strip()
            try:
                drtL = one('drtL', '0').lower() in ('1', 'true', 'yes', 'on')
            except Exception:
                drtL = False
            try:
                _order = str(one('order', '1') or '1')
                _orders = ([1, 2] if _order == 'both'
                           else [2 if _order == '2' else 1])
                drt_kw = dict(
                    mode=one('drtgrid', 'pyDRTtools') or 'pyDRTtools',
                    lambda_method=(one('drtlmode', 'cv1se') or 'cv1se').lower(),
                    lam=float(one('drtlambda', '1e-3') or 1e-3),
                    shape_coeff=float(one('drtshape', '0.5') or 0.5),
                    include_L=drtL,
                    fast_dec=float(one('drtfastdec', '2') or 2),
                    slow_dec=float(one('drtslowdec', '1') or 1),
                    cv_k=int(float(one('drtcvk', '3') or 3)),
                    cv_robust=(one('drtcvrobust', '0') or '0').lower() in (
                        '1', 'true', 'yes', 'on'),
                    basis=('pwl' if str(one('drtmodel', 'gauss')).lower()
                           in ('pwl', 'piecewise', 'piecewise_linear')
                           else 'gaussian'),
                    derivative_order=_orders[0],
                    orders=_orders,
                )
                if drt_kw['basis'] == 'pwl' and drt_kw['mode'] not in ('padded',):
                    drt_kw['mode'] = 'pyDRTtools'
            except Exception:
                drt_kw = dict(mode='pyDRTtools', lambda_method='cv1se',
                              lam=1e-3, shape_coeff=0.5, include_L=False,
                              fast_dec=2, slow_dec=1, cv_k=3, cv_robust=False,
                              basis='gaussian',
                              derivative_order=1, orders=[1])
            try:
                tables = export_data.build_datasets(
                    items, specs, what, models=MODELS, drt_kw=drt_kw,
                    kk_fn=_kk_analyze, rpol_fn=_rpol_01hz,
                    header=header, fit_all=fit_all, fit_model=fit_model)
            except Exception as e:
                return self._json({'error': f'导出失败：'
                                            f'{type(e).__name__}: {e}'}, 500)
            if not tables:
                return self._json({'error': '没有选中的导出内容'}, 400)
            ts = export_data.stamp()
            meta = {'导出时间': time.strftime('%Y-%m-%d %H:%M:%S'),
                    '谱数': len(items),
                    '内容': '、'.join(dict.fromkeys(t['group'] for t in tables)),
                    '表头': '有' if header else '无（纯数值）',
                    '拟合线': (f'指定 {fit_model}（没有该模型的谱不导拟合线）'
                              if fit_model else
                              ('全部候选' if fit_all else
                               '默认：可采纳用 chosen，不可采纳用 winner')),
                    'DRT 参数': f"λ={drt_kw['lam']:g}，"
                                f"{drt_kw['lambda_method']}，"
                                f"{drt_kw['mode']}，"
                                f"阶={drt_kw['derivative_order']}"}
            try:
                if fmt == 'zip':
                    data = export_data.to_zip(tables, meta)
                    ext, ctype = 'zip', 'application/zip'
                elif fmt == 'csv' and len(tables) == 1:
                    data = export_data.to_csv(tables)
                    ext, ctype = 'csv', 'text/csv; charset=utf-8'
                else:
                    data = export_data.to_xlsx(tables, meta)
                    ext = 'xlsx'
                    ctype = ('application/vnd.openxmlformats-officedocument'
                             '.spreadsheetml.sheet')
            except Exception as e:
                return self._json({'error': f'打包失败：'
                                            f'{type(e).__name__}: {e}'}, 500)
            fn = f'EIS_export_{len(items)}sp_{ts}.{ext}'
            return self._send(data, ctype, extra={
                'Content-Disposition': f'attachment; filename="{fn}"'})
        return self._json({'error': '未知端点'}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        # T15：先看长度再决定读不读。以前无条件 read(n)，30 MB 非法体也整包进内存
        # 才回 400；现在超限直接 413 并关连接，body 一个字节都不读。
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            self.close_connection = True
            return self._json({'ok': False, 'error': 'Content-Length 不是整数'},
                              400, extra={'Connection': 'close'})
        if n < 0:
            self.close_connection = True
            return self._json({'ok': False, 'error': 'Content-Length 为负'},
                              400, extra={'Connection': 'close'})
        if n > MAX_BODY:
            self.close_connection = True
            return self._json(
                {'ok': False,
                 'error': f'请求体 {n / 1048576:.1f} MB 超过上限 '
                          f'{MAX_BODY // 1048576} MB；请分批导入'},
                413, extra={'Connection': 'close'})
        raw = self.rfile.read(n)
        if u.path == '/api/import':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            files = body.get('files') or []
            out = []
            for it in files:
                out.append(_parse_upload(it))
            return self._json({'ok': True, 'items': out})
        if u.path == '/api/custom/check':
            # 自选电路串的即时校验：给可视化搭建器用。参数名/个数必须走
            # ls_topo.assign_params（第一条裸 R 叫 Rs、Q 与 Qw 共用一条 CPE
            # 序号…），前端照抄一份迟早会和引擎对不上，所以只在这里算一次。
            # 用 POST 而不是 GET：串里有 + | ( )，走 query 要先 encodeURIComponent，
            # 少一层编码少一处出错。
            try:
                body = json.loads(raw.decode('utf-8') or '{}')
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            spec = str(body.get('spec') or '').strip()
            if not spec:
                return self._json({'ok': False, 'error': '电路串为空'}, 200)
            if len(spec) > 400:
                return self._json({'ok': False, 'error': '电路串过长'}, 200)
            try:
                m = build_circuit(spec, description='校验',
                                  n_max=float(body.get('n_max', 1.0) or 1.0),
                                  neg_r=bool(body.get('neg_r', False)))
                return self._json({'ok': True, 'spec': spec,
                                   'nparam': int(m['nparam']),
                                   'names': list(m.get('param_names') or [])})
            except Exception as e:
                return self._json({'ok': False,
                                   'error': f'{type(e).__name__}: {e}'}, 200)
        if u.path == '/api/fit':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            ids = body.get('ids') or list(STATE['spectra'])
            spec = str(body.get('custom') or '').strip()
            # 只填了自定义电路、一个模板都没勾时，不要回落到「整个 V 族」——
            # 那会把 8–12 个模板一起跑（用户没要求，还慢几十秒）。
            models = expand_models(
                body.get('models') or ([] if spec else ['V']))
            # ---- 自定义电路：先编译校验 ----
            # 自定义电路只是**额外**候选，不是整批的前提。勾了模板、这一栏又留了
            # 半截串（编辑到一半、或上次粘贴的残留，实测就是 "R + ("）时，不该
            # 让 18 个模板全部作废——那种 400 在前端只表现为「进度 0% + 一行红
            # 字」，看着像整批拟合坏了，用户还以为是自己选的候选有问题。
            # 有其它候选就降级成「跳过自定义 + 带串提醒」，只有它单独跑才报错。
            custom = None
            custom_warn = None
            if spec and body.get('engine') == 'bmdrt_auto':
                return self._json({'ok': False,
                                   'error': 'bmdrt 全自动只支持内置结构（V 族 K 扫描 / '
                                            'T15–T17）；自定义电路请选「最小二乘」或'
                                            '「贝叶斯 NUTS」'}, 400)
            if spec:
                adv = bool(body.get('custom_adv', False))
                try:
                    probe = build_circuit(spec, n_max=1.5 if adv else 1.0,
                                          neg_r=adv)
                except Exception as e:
                    if not models:
                        return self._json({'ok': False,
                                           'error': f'电路串解析失败：{e}'}, 400)
                    custom_warn = (f'自定义电路串无效，本轮已跳过：{e}'
                                   f'；其余 {len(models)} 个候选照常拟合')
                    spec = ''
                else:
                    if probe['nparam'] > 20:
                        too_many = (f'参数太多（{probe["nparam"]} 个），'
                                    f'超过 20 个基本无法定解')
                        if not models:
                            return self._json({'ok': False,
                                               'error': f'{too_many}；电路串：{spec!r}'},
                                              400)
                        custom_warn = f'自定义电路{too_many}，本轮已跳过'
                        spec = ''
                    else:
                        custom = dict(spec=spec, adv=adv,
                                      n_max=1.5 if adv else 1.0, neg_r=adv)
                        if 'CUSTOM' not in models:
                            models = list(models) + ['CUSTOM']
            bad = [m for m in models if m not in MODELS and m != 'CUSTOM']
            if bad:
                return self._json({'ok': False,
                                   'error': f'未知电路 {bad}；用 /api/models 查可用列表'}, 400)
            models = [m for m in models if m != 'CUSTOM' or custom]
            # 起点数：默认 None = 按参数量自适应（4 参 12 / 7 参 9 / 10+ 参 8）。
            # 实测 8 起点与 16 起点收敛到同一 Rwp，耗时降到 1/3。
            _ns = body.get('n_starts')
            n_starts = (max(1, min(40, int(_ns)))
                        if _ns not in (None, '', 0) else None)
            # 自定义电路给足起点：它的初值启发式（首 R 取高频截距、其余取
            # span/2）是按「Rs + 若干相似弧」设计的，套到任意拓扑上命中率低。
            # 实测 3E-3 上 p9 电路 8 起点停在 wRwp 2.55%，16 起点到 2.22%，
            # 24/32 不再改善；单次约 1 s，值得。
            if custom and (n_starts is None or n_starts < 16):
                n_starts = 16
            auto = bool(body.get('auto', True))
            engine = body.get('engine') if body.get('engine') in (
                'ls', 'bayes', 'bmdrt_auto') else 'ls'
            bayes = body.get('bayes') if isinstance(body.get('bayes'), dict) else {}
            # bmdrt 全自动：预算默认锁 bmdrt 原版 3000/1000/3（前端 autobox
            # 的默认值）。此前把预算整个剥掉，是因为贝叶斯盒子的 1000/600
            # 会让 K2/K3 门禁失败、候选曲线不可信；现在预算输入独立放在
            # autobox，用户显式调低属于自主选择，reason 里会写门禁失败。
            # V 支由 bm_real.KW.update 读取，n/a 支由 _aligned_na_cfg 读取，
            # 两条路同口径。cfg 只保留这些键，避免把贝叶斯档的其它字段混进来。
            if engine == 'bmdrt_auto':
                bayes = {k: bayes[k] for k in
                         ('seed', 'fast_k', 'family_route', 'family_route_margin',
                          'n_warmup', 'n_samples', 'num_chains', 'budget_note',
                          'grade1_override', 'dse_mult')
                         if k in bayes}
            allow_extrapolate = bool(body.get('allow_extrapolate', False))
            if not ids:
                return self._json({'ok': False, 'error': '没有可拟合的谱'}, 400)
            job_id = uuid.uuid4().hex[:8]
            with LOCK:
                STATE['jobs'][job_id] = dict(id=job_id, state='queued', total=len(ids),
                                             done=0, current='', errors=[],
                                             cancel=False, cancelled=False,
                                             started=time.time(),
                                             # 谱内子进度（0–1）+ 当前候选与起点
                                             sub=0.0, cur_model='',
                                             cur_start=0, cur_starts=0,
                                             updated=time.time())
                _prune_jobs()
            th = threading.Thread(target=_run_fit,
                                  args=(job_id, ids, models, n_starts, auto,
                                        engine, bayes, allow_extrapolate,
                                        custom), daemon=True)
            th.start()
            _resp = {'ok': True, 'id': job_id}
            if custom_warn:
                _resp['warn'] = custom_warn
            return self._json(_resp, 202)
        if u.path == '/api/derive':
            # 按坏点下标"另存新谱"：把坏点从数据里真正剔除，生成一条新谱，
            # 原谱和原结果完全不动。前端随后用当前电路设置拟合新谱。
            # 之所以不做成"改原谱的 mask"，是因为那样必须重拟合且会覆盖结果，
            # KK 又故意用全量数据，用户看到的就是"应用了但什么都没变"。
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            sid = body.get('id')
            with LOCK:
                rec = STATE['spectra'].get(sid)
            if rec is None:
                return self._json({'ok': False, 'error': '谱不存在'}, 404)
            try:
                mask = sorted({int(i) for i in (body.get('mask') or [])})
            except (TypeError, ValueError):
                return self._json({'ok': False, 'error': '坏点下标必须是整数'}, 400)
            if not mask:
                return self._json({'ok': False, 'error': '没有要剔除的点'}, 400)
            f0, zr0, zi0 = (list(rec['f']), list(rec['zre']), list(rec['zim']))
            n0 = len(f0)
            if mask[0] < 0 or mask[-1] >= n0:
                return self._json({'ok': False,
                                   'error': f'下标越界（谱共 {n0} 点，0–{n0-1}）'}, 400)
            drop = set(mask)
            keep = [i for i in range(n0) if i not in drop]
            if len(keep) < 4:
                return self._json({'ok': False,
                                   'error': '剔除后不足 4 点，无法拟合'}, 400)
            new = {k: (list(v) if isinstance(v, list) else v)
                   for k, v in rec.items()}
            new['f'] = [f0[i] for i in keep]
            new['zre'] = [zr0[i] for i in keep]
            new['zim'] = [zi0[i] for i in keep]
            new['n'] = len(keep)
            new['fmin'] = float(min(new['f']))
            new['fmax'] = float(max(new['f']))
            new['mask'] = []
            stem = Path(str(rec.get('name') or sid)).stem
            suffix = ''
            with LOCK:
                while (sid + '_clean' + suffix) in STATE['spectra']:
                    suffix = str(int(suffix or '0') + 1) if suffix else '2'
                new['id'] = sid + '_clean' + suffix
                new['name'] = f"{stem}_去{len(mask)}点.csv"
                new['notes'] = list(rec.get('notes') or []) + [
                    f'由 {stem} 剔除坏点 {mask} 派生（原谱保留）']
                new['data_hash'] = hashlib.md5(
                    json.dumps([new['f'], new['zre'], new['zim']]).encode()
                ).hexdigest()[:16]
                STATE['spectra'][new['id']] = new
            sw = _save_warn()
            return self._json({'ok': True, 'id': new['id'], 'name': new['name'],
                               'n': new['n'], 'removed': len(mask),
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/mask':
            # 坏点屏蔽：手动给下标列表，或 mode='auto' 按采纳模型的残差建议。
            # 下标一律是**导入序**（与 rec['f']/谱表顺序一致），0 基。
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            sid = body.get('id')
            with LOCK:
                rec = STATE['spectra'].get(sid)
            if rec is None:
                return self._json({'ok': False, 'error': '谱不存在'}, 404)
            n = int(rec.get('n') or len(rec.get('f') or []))
            if body.get('mode') == 'auto':
                # 自动检测：r_i = |Z_i − Z_fit_i| / |Z_i|，r > max(5×中位数, 5%)
                # 判为离群。没有拟合结果时给不出建议。
                # 注意这是**模型相关**的残差法：模型错了好点也会上榜，与坏点
                # 互相污染；要模型无关的自洽性检验用 mode='kk'（Lin-KK）。
                res = STATE['results'].get(sid)
                if not res or not res.get('z') or not res.get('zfit'):
                    return self._json({'ok': False,
                                       'error': '该谱还没有拟合结果，无法按残差检测'}, 400)
                z = np.asarray(res['z'], complex)
                zf = np.asarray(res['zfit'], complex)
                r = np.abs(z - zf) / np.abs(z)
                thr = max(5.0 * float(np.median(r)), 0.05)
                sug = [int(i) for i in np.where(r > thr)[0]]
                return self._json({'ok': True, 'suggested': sug, 'threshold': thr})
            if body.get('mode') == 'kk':
                # Lin-KK 检验（模型无关）：一串线性 RC 元件柔性拟合全谱，
                # 与其余谱线不自洽的点（毛刺/漂移/非线性）残差冒尖。
                # 用全量数据（不套当前 mask）——迭代用法：KK 建议 → 屏蔽 → 再 KK。
                try:
                    import bm_kk
                except Exception as e:
                    return self._json({'ok': False,
                                       'error': f'KK 模块不可用（需 impedance.py）：'
                                                f'{type(e).__name__}: {e}'}, 400)
                f = np.asarray(rec['f'], float)
                z = np.asarray(rec['zre'], float) + 1j*np.asarray(rec['zim'], float)
                try:
                    g = bm_kk.lin_kk(f, z)
                except Exception as e:
                    return self._json({'ok': False,
                                       'error': f'Lin-KK 拟合失败：'
                                                f'{type(e).__name__}: {e}'}, 400)
                r = np.sqrt(np.asarray(g['res_re'])**2
                            + np.asarray(g['res_im'])**2)
                thr = max(5.0 * float(np.median(r)), 0.05)
                sug = [int(i) for i in np.where(r > thr)[0]]
                return self._json({'ok': True, 'suggested': sug, 'threshold': thr,
                                   'kk': {'M': g['M'], 'mu': g['mu'],
                                          'r_all': float(np.sqrt(np.mean(r**2)))}})
            try:
                mask = sorted({int(i) for i in (body.get('mask') or [])})
            except (TypeError, ValueError):
                return self._json({'ok': False, 'error': '坏点下标必须是整数'}, 400)
            if mask and (mask[0] < 0 or mask[-1] >= n):
                return self._json({'ok': False,
                                   'error': f'下标越界（谱共 {n} 点，0–{n-1}）'}, 400)
            with LOCK:
                rec['mask'] = mask
                if sid in STATE['results']:
                    STATE['results'][sid]['nmask'] = len(mask)
            sw = _save_warn()
            return self._json({'ok': True, 'mask': mask,
                               'note': '重新拟合后生效',
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/job/cancel':
            """请求取消一个正在跑的拟合 job（幂等）。

            语义是「不再开始下一条谱」，不是「立刻停」：单条谱内部的 LS
            多起点 / NUTS 采样没有中断点。已完成的结果全部保留，job 的
            done 报实际完成数，state 置 'cancelled'。
            """
            try:
                body = json.loads(raw.decode('utf-8') or '{}')
            except Exception:
                body = {}
            jid = str(body.get('id') or one('id', '') or '')
            with LOCK:
                j = STATE['jobs'].get(jid)
                if j is None:
                    return self._json({'ok': False, 'error': 'job 不存在'}, 404)
                if j.get('state') in ('done', 'error', 'cancelled'):
                    return self._json({'ok': True, 'job': j,
                                       'note': 'job 已结束，无需取消'})
                j['cancel'] = True
                j['cancel_at'] = time.time()
                snap = dict(j)
            return self._json({'ok': True, 'job': snap,
                               'note': '取消已登记：将在当前这条谱结束后生效'
                                       '（单条谱内部不可中断）'})
        if u.path == '/api/set_points':
            # 左侧「原始数据点」表的保存。有 id → 覆盖该谱；new=True → 新建。
            # 改点等于换了数据：该谱原有的拟合结果和出图缓存必须一起清掉，
            # 否则结果表里会留着一条和数据对不上的旧结论。
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            try:
                f = np.asarray(body.get('f') or [], float)
                zre = np.asarray(body.get('zre') or [], float)
                zim = np.asarray(body.get('zim') or [], float)
            except (TypeError, ValueError):
                return self._json({'ok': False,
                                   'error': '频率/实部/虚部必须都是数字'}, 400)
            if not (len(f) == len(zre) == len(zim)):
                return self._json({'ok': False,
                                   'error': '三列长度不一致（%d/%d/%d）'
                                            % (len(f), len(zre), len(zim))}, 400)
            if len(f) < 3:
                return self._json({'ok': False, 'error': '至少需要 3 个点'}, 400)
            if not (np.isfinite(f).all() and np.isfinite(zre).all()
                    and np.isfinite(zim).all()):
                return self._json({'ok': False, 'error': '有非数字/NaN/Inf 的单元格'}, 400)
            if (f <= 0).any():
                return self._json({'ok': False, 'error': '频率必须 > 0（对数横轴）'}, 400)
            o = np.argsort(f)
            f, zre, zim = f[o], zre[o], zim[o]
            z = zre + 1j*zim
            sid = str(body.get('id') or '')
            is_new = bool(body.get('new'))
            name = str(body.get('name') or '').strip()
            with LOCK:
                if is_new:
                    # id 会进 URL（/api/points?id=）和快照文件名，只留 ASCII
                    # 安全字符；显示名（rec['name']）保留用户输入的原文。
                    _raw = name or 'manual'
                    base = re.sub(r'[^0-9A-Za-z_.-]+', '_', _raw).strip('_.-')
                    if not base:
                        base = 'manual'
                    elif base != _raw:
                        # 原名含中文/空格：保留可读的 ASCII 部分，但加前缀，
                        # 免得「手工谱A」被剥成光秃秃的 'A' 看不出是哪条。
                        base = 'manual_' + base
                    sid = base
                    _i = 2
                    while sid in STATE['spectra']:
                        sid = '%s_%d' % (base, _i)
                        _i += 1
                    rec = {'id': sid, 'notes': ['手工编辑（原始数据点表）'],
                           'condition': '', 'kind': 'manual', 'sign': 1}
                else:
                    rec = STATE['spectra'].get(sid)
                    if rec is None:
                        return self._json({'ok': False, 'error': '谱不存在'}, 404)
                    rec = dict(rec)
                old_n = int(rec.get('n') or 0)
                rec.update(
                    name=(name or rec.get('name') or sid),
                    f=f.tolist(), zre=zre.tolist(), zim=zim.tolist(),
                    n=int(len(f)), fmin=float(f.min()), fmax=float(f.max()),
                    zmin=float(np.abs(z).min()), zmax=float(np.abs(z).max()),
                    im_pos_frac=round(float((zim > 0).mean()), 4),
                    data_hash=None)
                # 点数变了，原来的坏点下标就失效了；点数没变就留着（顺序按频率
                # 排过，但表本来就是升序，下标一一对应）。
                if int(len(f)) != old_n:
                    rec['mask'] = []
                STATE['spectra'][sid] = rec
                STATE['results'].pop(sid, None)
                STATE['plots'].pop(sid, None)
            sw = _save_warn()
            return self._json({'ok': True, 'id': sid, 'n': int(len(f)),
                               'note': '已写入；该谱原有的拟合结果已清除',
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/set_condition':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)
            sid = body.get('id')
            cond = str(body.get('condition') or '').strip()[:40]
            if not _safe_name(cond or 'x'):
                return self._json({'ok': False, 'error': f'非法组名：{cond}'}, 400)
            cond_use = _canon_cond(cond)
            with LOCK:
                if sid not in STATE['spectra']:
                    return self._json({'ok': False, 'error': '谱不存在'}, 404)
                STATE['spectra'][sid]['condition'] = cond_use
                if sid in STATE['results']:
                    STATE['results'][sid]['condition'] = cond_use
            sw = _save_warn()
            return self._json({'ok': True, 'condition': cond_use,
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/dedup':
            with LOCK:
                seen, drop = set(), []
                for sid, s in STATE['spectra'].items():
                    h = s.get('data_hash')
                    if h is not None and h in seen:
                        drop.append(sid)
                    else:
                        seen.add(h)
                for sid in drop:
                    STATE['spectra'].pop(sid, None)
                    STATE['results'].pop(sid, None)
            sw = _save_warn() if drop else None
            return self._json({'ok': True, 'removed': len(drop), 'ids': drop,
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/remove':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception:
                body = {}
            sid = body.get('id')
            with LOCK:
                spec = STATE['spectra'].pop(sid, None)
                res = STATE['results'].pop(sid, None)
                existed = spec is not None
                if existed:
                    _trash_put(sid, spec, res)
            sw = _save_warn() if existed else None
            return self._json({'ok': True, 'removed': 1 if existed else 0,
                               'id': sid,
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/restore':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception:
                body = {}
            restore_all = str(body.get('all') or '').lower() in (
                '1', 'true', 'yes', 'on')
            with LOCK:
                if restore_all:
                    ids = list(STATE['trash'])
                    if not ids:
                        return self._json({'ok': False, 'error': '回收站是空的'}, 404)
                    restored = 0
                    for k in ids:
                        item = STATE['trash'].pop(k, None)
                        if item and item.get('spectrum') is not None:
                            STATE['spectra'][k] = item['spectrum']
                            if item.get('result') is not None:
                                STATE['results'][k] = item['result']
                            restored += 1
                    return_id = f'{restored} 条'
                    n_restored = restored
                else:
                    sid = body.get('id') or next(reversed(list(STATE['trash'])), None)
                    item = STATE['trash'].get(sid)
                    if item is None:
                        return self._json({'ok': False,
                                           'error': '回收站里没有这条谱'}, 404)
                    STATE['trash'].pop(sid, None)
                    STATE['spectra'][sid] = item.get('spectrum')
                    if item.get('result') is not None:
                        STATE['results'][sid] = item['result']
                    return_id = sid
                    n_restored = 1
            sw = _save_warn()
            return self._json({'ok': True, 'id': return_id,
                               'restored': n_restored,
                               'trash_cap': TRASH_MAX,
                               'trash_dropped': int(STATE.get('trash_dropped') or 0),
                               'n_spectra': len(STATE['spectra']),
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/clear':
            with LOCK:
                removed = len(STATE['spectra'])
                for sid in list(STATE['spectra']):
                    _trash_put(sid, STATE['spectra'][sid],
                               STATE['results'].get(sid))
                STATE['spectra'].clear(); STATE['results'].clear()
                trash_n = len(STATE['trash'])
                dropped = int(STATE.get('trash_dropped') or 0)
            sw = _save_warn()
            return self._json({'ok': True, 'removed': removed,
                               'trash_n': trash_n, 'trash_cap': TRASH_MAX,
                               'trash_dropped': dropped,
                               **({'persist_error': sw} if sw else {})})
        if u.path == '/api/session/save':
            try:
                body = json.loads(raw.decode('utf-8')) if raw else {}
            except Exception:
                body = {}
            label = re.sub(r'[\\/:*?"<>|\s]+', '_',
                           str(body.get('name') or '')).strip('_')[:40]
            payload = _snapshot_payload()
            base = (f'{SNAP_PREFIX}{time.strftime("%Y%m%d_%H%M%S")}'
                    f'_{payload["n_spectra"]}sp_{payload["n_results"]}res')
            name = base + ('_' + label if label else '') + '.json'
            if (SNAP_DIR / name).exists():          # 同一秒内连点两次
                name = base + '_' + uuid.uuid4().hex[:4] + '.json'
            path = SNAP_DIR / name
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(_finite(payload), ensure_ascii=False,
                                      indent=1), encoding='utf-8')
            tmp.replace(path)                       # 原子落盘
            return self._json({'ok': True, 'name': name, 'path': str(path),
                               'n_spectra': payload['n_spectra'],
                               'n_results': payload['n_results'],
                               'bytes': path.stat().st_size})
        if u.path == '/api/session/load':
            try:
                body = json.loads(raw.decode('utf-8'))
            except Exception as e:
                return self._json({'ok': False, 'error': f'请求不是合法 JSON：{e}'}, 400)
            content = body.get('content')
            name = str(body.get('name') or '')
            if content is not None:
                try:
                    payload = json.loads(content) if isinstance(content, str) else content
                except Exception as e:
                    return self._json({'ok': False,
                                       'error': f'快照 JSON 解析失败：{e}'}, 400)
                src = '上传文件'
            else:
                if not name or not _safe_name(name):
                    return self._json({'ok': False, 'error': '快照文件名非法'}, 400)
                path = SNAP_DIR / name
                if not path.exists():
                    return self._json({'ok': False, 'error': '快照不存在'}, 404)
                try:
                    payload = json.loads(path.read_text(encoding='utf-8'))
                except Exception as e:
                    return self._json({'ok': False,
                                       'error': f'快照读取失败：{e}'}, 500)
                src = name
            if not isinstance(payload, dict):
                return self._json({'ok': False, 'error': '快照内容不是对象'}, 400)
            if payload.get('format') not in (None, 'eis-session'):
                return self._json({'ok': False, 'error': '不是 EIS 会话快照'}, 400)
            sp, rs = payload.get('spectra') or {}, payload.get('results') or {}
            if not isinstance(sp, dict) or not isinstance(rs, dict):
                return self._json({'ok': False, 'error': '快照结构不正确'}, 400)
            # T09：改动任何现有状态之前先整体校验。校验不过直接拒绝，
            # replace 不再出现「先清空、后灌入损坏数据」。
            sp_ok, errs = _snap_check_spectra(sp)
            rs_ok = {}
            for k, v in rs.items():
                if not isinstance(v, dict) or not isinstance(k, str) \
                        or not k or len(k) > 80:
                    errs.append(f'结果 {str(k)[:30]!r}：对象非法')
                    continue
                if not isinstance(v.get('chosen'), str) or not v.get('chosen'):
                    errs.append(f'结果 {k}：缺 chosen 字段')
                    continue
                rs_ok[k] = v
            if errs:
                return self._json({
                    'ok': False, 'error': '快照校验失败，未做任何改动',
                    'details': errs[:12], 'n_errors': len(errs)}, 400)
            mode = str(body.get('mode') or 'merge').lower()
            _nd = _normalize_diffusion_bmd(rs_ok)
            if _nd:
                print(f'[session/load] 旧扩散名归一化：{_nd} 个候选 '
                      f'diffusion_bmd Ws→Winf', flush=True)
            with LOCK:
                pre_s = set(STATE['spectra'])
                if mode == 'replace':
                    STATE['spectra'].clear(); STATE['results'].clear()
                # T10：merge 的同 ID 冲突不再静默覆盖——进来的谱改 ID 另存
                # （与导入重名同规则），结果跟着新 ID；明确报冲突数。
                conflicts = 0
                remap = {}
                for k, v in sorted(sp_ok.items()):
                    tgt = k
                    cur = STATE['spectra'].get(k)
                    if cur is not None and (cur.get('data_hash')
                                            != v.get('data_hash')):
                        tgt = f'{k}_{uuid.uuid4().hex[:4]}'
                        remap[k] = tgt
                        conflicts += 1
                    vv = dict(v)
                    vv['id'] = tgt
                    STATE['spectra'][tgt] = vv
                added_r = dropped_r = 0
                for k, v in sorted(rs_ok.items()):
                    tgt = remap.get(k, k)
                    if tgt not in STATE['spectra']:
                        dropped_r += 1        # 悬空引用：谱没进来，结果不跟
                        continue
                    if tgt in STATE['results']:
                        conflicts += 1
                    else:
                        added_r += 1
                    vv = dict(v)
                    vv['id'] = tgt
                    STATE['results'][tgt] = vv
                # new_spectra 语义不变：加载前不存在的 ID 数
                added_s = sum(1 for k in sp_ok if k not in pre_s)
                sw = _save_warn()
            return self._json({
                'ok': True, 'source': src, 'mode': mode,
                'loaded_spectra': len(sp_ok), 'loaded_results': len(rs_ok),
                'new_spectra': added_s, 'new_results': added_r,
                'conflicts': conflicts, 'dropped_results': dropped_r,
                'n_spectra': len(STATE['spectra']),
                'n_results': len(STATE['results']),
                **({'persist_error': sw} if sw else {})})
        return self._json({'error': '未知端点'}, 404)


def main():
    import os
    port = int(os.environ.get('EIS_PANEL_PORT', 8766))
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'EIS 批量拟合面板：http://127.0.0.1:{port}', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
