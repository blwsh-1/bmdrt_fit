"""导出：按「图」拆成一张张干净的表，直接能导进 Origin。

为什么按图拆而不是给一张大长表：

- Nyquist / 对比图 / Bode / 残差 是同一组复阻抗的不同投影，但 Origin 里
  画图要的是「一列 X + 一列 Y」，长表（带 sample 列）还得先筛选；
- 拟合线是 1200 点密网格，实测点只有 61 个，两者行数不同，硬塞进一张表
  只能补空行；
- 所以每条谱、每张图各出一个文件：实测点一个、拟合线一个。Origin 里
  「数据当散点 + 拟合当线」两下拖进同一图层就叠上了，不用对齐行。

对比图不单独出：它就是 Nyquist 的多谱叠加，勾 Nyquist 拿到每条谱的数据，
在 Origin 里把多个文件拖进一个图层即可。

文件结构（zip 按图分文件夹）：

    Nyquist/01_<样品>_数据.csv      Zre, -Zim
    Nyquist/01_<样品>_拟合.csv      Zre, -Zim（密网格）
    Bode/01_<样品>_Zmag数据.csv     f, |Z|
    Bode/01_<样品>_相位数据.csv     f, 相位
    Bode/01_<样品>_Zmag拟合.csv     f, |Z|（密网格）
    Bode/01_<样品>_相位拟合.csv     f, 相位（密网格）
    残差/01_<样品>_ReIm.csv         f, Re 残差%, Im 残差%
    DRT/01_<样品>_gamma.csv         tau, gamma（两列）
    KK/01_<样品>_残差.csv           f, Re%, Im%, 建议屏蔽, 已屏蔽
    KK/01_<样品>_重建.csv           f, 实测 Zre/-Zim, KK 重建 Zre/-Zim
    Rpol/Rpol伪Tafel.csv            E, Rpol, log10(1/Rpol)（多谱一张）
    峰表/DRT峰表.csv
    参数/拟合参数.csv
    汇总/结果汇总.csv

xlsx 则是同一批数据集，一张表一个 sheet。
"""
from __future__ import annotations

import csv
import io
import math
import re
import time
import zipfile
from pathlib import Path

import numpy as np

#: 导出项（前端复选框的值）。顺序即 zip 文件夹 / xlsx sheet 的顺序。
KEYS = ('summary', 'params', 'nyquist', 'bode', 'resid', 'drt', 'peaks',
        'kk', 'rpol')
GROUP = {
    'summary': '汇总',
    'params': '参数',
    'nyquist': 'Nyquist',
    'bode': 'Bode',
    'resid': '残差',
    'drt': 'DRT',
    'peaks': '峰表',
    'kk': 'KK',
    'rpol': 'Rpol',
}
GROUP_SHORT = {'汇总': 'Sum', '参数': 'Par', 'Nyquist': 'Nyq', 'Bode': 'Bode',
               '残差': 'Res', 'DRT': 'DRT', '峰表': 'Peak', 'KK': 'KK',
               'Rpol': 'Rpol'}

GROUP_DESC = {
    '汇总': '一谱一行：采纳模型、BIC 最优、实际画拟合线的模型（fit_model）、'
            '可采纳标记、Rs/Rpol/f峰、两种 Rwp、RMSE/BIC/ACF、坏点数、'
            '判定理由原文。adoptable=0 时 fit_model 自动改用 winner；'
            'metric_model 指采纳/回退模型（只作参考），Rwp/RMSE/BIC 等列'
            '取的是 fit_model，与导出的拟合线同一口径。',
    '参数': '一行=一个候选电路（电路图用 is_chosen=1，拟合线用 is_fitline=1）。'
            '单位：Rs/R*/Rct 为 Ω，Q* 为 F·s^(n−1)，n* 无量纲，'
            'W* 为 Ω·s^-0.5（半无限）或 Ω（有限长），L 为 H。',
    'Nyquist': '数据文件=实测点（有坏点时多一列 masked=1 标出）；拟合文件=实际'
               '选中的拟合线模型在 1200 点 log 密网格上的正演曲线。'
               '不可采纳的谱自动改用 winner；前者散点、后者连线，同一图层叠加。',
    'Bode': '|Z| 与相位**各一个文件**（X 都是 f）：`Zmag数据/Zmag拟合` 与 '
            '`相位数据/相位拟合`。拟合线模型口径同 Nyquist。'
            '要画双 Y 轴时把两张表放进同一图层即可。',
    '残差': '拟合线模型在实测频点上的相对残差 (Z−Zfit)/|Zfit|×100，'
            'Re 阻性、Im 容性。分母是 |Zfit|，与 03 页残差图同式。',
    'DRT': 'Gaussian-RBF DRT 的 γ(lnτ)，单位 Ω。两列：tau 是 X、gamma 是 Y；'
           'γ 对 lnτ 积分即极化电阻 Rp。要换算频率用 f=1/(2πτ)，'
           '峰位对应的 f 已在「峰表」里给出，曲线文件不再重复一列。',
    '峰表': 'DRT 逐峰：峰位 τ/f、谷底间积分电阻、占 Rp 比例、λ 敏感性、'
            '窗口边缘、是否支持为内部峰。',
    'KK': '残差文件=(Z−Zkk)/|Z|×100（分母是实测 |Z|，与拟合残差不同）；'
          '重建文件=实测 vs KK 重建的 Nyquist，两组点差一个残差，所以不必'
          '单独再导「KK 重建」——它就在这个文件里。',
    'Rpol': '模型无关量 Rpol = Zre(0.1 Hz) − Rs(高频三点中位数)。'
            'Rpol 图取 Rpol_0p1Hz_ohm，伪 Tafel 取 log10_1_over_Rpol。',
}


def _f(v):
    """转 float；None / nan / inf 一律 None（Excel 与 CSV 都留空）。"""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _sample(rec):
    return Path(str(rec.get('name') or rec.get('id') or '')).stem


def _pot(rec):
    return _f(rec.get('potential_V'))


def _picked_model(rec):
    """采纳/电路图口径：采纳 → winner → 第一个候选（不看采纳门槛）。"""
    ch = rec.get('chosen')
    if ch and ch != 'NONE':
        return ch
    if rec.get('winner'):
        return rec['winner']
    fits = rec.get('fits') or []
    return fits[0]['model'] if fits else None


def _unadoptable(rec):
    """采纳模型是否被门槛判为不可引用（含旧结果按 rwp_w 补算）。"""
    ad = rec.get('adopt')
    if isinstance(ad, dict):
        return ad.get('ok') is False
    if 'adopt' in rec:
        return False
    ch = rec.get('chosen')
    if not ch or ch == 'NONE':
        return False
    try:
        from fit_engine import adopt_gate
        return adopt_gate(ch, {f.get('model'): f.get('rwp_w')
                               for f in (rec.get('fits') or [])}) is not None
    except Exception:
        return False


def _fit_model(rec, override=None):
    """拟合线专用：显式指定 → 可采纳的 chosen → winner → 第一个候选。

    override 是用户在导出对话框里填的模型名；该谱没有这个模型时返回 None，
    这条谱只导实测点，不硬凑一条别的线。
    """
    if override:
        if override in (rec.get('zfits') or {}) or any(
                q.get('model') == override for q in (rec.get('fits') or [])):
            return override
        return None
    ch = rec.get('chosen')
    if ch and ch != 'NONE' and not _unadoptable(rec):
        return ch
    if rec.get('winner'):
        return rec['winner']
    fits = rec.get('fits') or []
    return fits[0]['model'] if fits else None


def _fit_row(rec, model):
    return next((q for q in (rec.get('fits') or [])
                 if q.get('model') == model), None)


def _opt_status(q):
    """T02/T03：候选行的优化器/采样状态短标签 + 终止原因。

    LS 候选读 opt 字段；贝叶斯候选读 rhat_max/ess_min/divergences/bayes_notes
    （诊断缺失如实写「诊断未获得」，不能留空被读成「无问题」）。"""
    op = (q or {}).get('opt')
    if isinstance(op, dict):
        if op.get('converged'):
            return ('收敛', f"nfev={op.get('nfev')} 起点未收敛"
                            f"{op.get('n_unconv')}/{op.get('n_starts')}")
        return ('未收敛', f"status={op.get('status')} nfev={op.get('nfev')} "
                          f"{op.get('message') or ''}")
    if q and any(k in q for k in ('rhat_max', 'ess_min', 'divergences',
                                  'bayes_notes', 'elpd')):
        bits, bad = [], []
        rh, ess, dv = q.get('rhat_max'), q.get('ess_min'), q.get('divergences')
        if rh is not None:
            bits.append(f"R̂max={rh:.3f}")
            if rh > 1.05:
                bad.append('R̂>1.05')
        if ess is not None:
            bits.append(f"ESSmin={ess:.0f}")
            if ess < 100:
                bad.append('ESS<100')
        if dv:
            bad.append(f'发散{dv}')
        bn = [str(x) for x in (q.get('bayes_notes') or [])][:1]
        if not bits and not bad and not bn:
            return ('采样诊断未获得', '')
        return ('采样未收敛' if (bad or bn) else '采样可用',
                '；'.join(bits + bad + bn))
    p = (q or {}).get('params') or {}
    return ('未收敛' if p.get('unconverged') else '', '')


def _model_at(rec, model, f, models):
    """用已拟合参数在给定频点上正演；参数缺失返回 None。

    与残差图同口径（MODELS[m]['z'] 直接算在实测频点上），不是密网格插值。
    贝叶斯/旧模板的模型名可能不在 MODELS 里，这时退回 zfits——它本来就是
    模型在实测频点上的值，只有长度与全量点数一致时才能直接用。
    """
    if not model:
        return None
    if models and model in models and len(f):
        row = _fit_row(rec, model)
        if row and row.get('params'):
            try:
                pn = models[model].get('param_names') or []
                pv = np.array([row['params'][k] for k in pn], float)
                return np.asarray(models[model]['z'](
                    2 * np.pi * np.asarray(f, float), pv))
            except Exception:
                pass
    zf = (rec.get('zfits') or {}).get(model)
    if zf and len(zf[0]) == len(f):
        return np.asarray(zf[0], float) + 1j * np.asarray(zf[1], float)
    return None


def _fit_curve(rec, model, spec, models, n_grid=1200):
    """拟合曲线（频率, Zre, Zim）；与 _plot_data 同一套回落逻辑。"""
    zfr = zfi = None
    fp = rec.get('fplot') or []
    if model and (rec.get('zfits_plot') or {}).get(model):
        zfr, zfi = rec['zfits_plot'][model]
    if zfr is None and model and (rec.get('zfits') or {}).get(model):
        zfr, zfi = rec['zfits'][model]
        fp = rec.get('f') or []
    if zfr is None:
        return None
    # 旧结果只存 400 点：按已拟合参数在 1200 点重算，只影响线的顺滑度
    if len(zfr) < 800 and model in (models or {}):
        row = _fit_row(rec, model)
        if row and row.get('params'):
            try:
                pn = models[model].get('param_names') or []
                pv = np.array([row['params'][k] for k in pn], float)
                fa = np.asarray(spec.get('f') or rec.get('f') or [], float)
                if fa.size:
                    fd = np.logspace(np.log10(fa.min()),
                                     np.log10(fa.max()), n_grid)
                    zm = models[model]['z'](2 * np.pi * fd, pv)
                    return fd, zm.real, zm.imag
            except Exception:
                pass
    return np.asarray(fp, float), np.asarray(zfr, float), np.asarray(zfi, float)


def _spec_arrays(rec, spec):
    """实测点（全部，含坏点）+ 屏蔽集合。"""
    f = spec.get('f') or rec.get('f_all') or rec.get('f') or []
    zre = spec.get('zre') or rec.get('z_all') or rec.get('z') or []
    zim = spec.get('zim') or rec.get('zi_all') or rec.get('zi') or []
    mk = set(int(i) for i in (spec.get('mask') or []))
    return (np.asarray(f, float), np.asarray(zre, float),
            np.asarray(zim, float), mk)


def _real_drt(spec, kw):
    from drt_gaussian import drt_gaussian
    f = np.asarray(spec['f'], float)
    z = np.asarray(spec['zre'], float) + 1j * np.asarray(spec['zim'], float)
    return drt_gaussian(f, z, **kw)


def _peaks_of(spec, kw):
    from drt_gaussian import analyze_peaks
    f = np.asarray(spec['f'], float)
    z = np.asarray(spec['zre'], float) + 1j * np.asarray(spec['zim'], float)
    return analyze_peaks(f, z, **kw)


def _safe(text):
    """zip 里的文件名：去掉 Windows 非法字符。"""
    return re.sub(r'[\\/:*?"<>|]', '_', str(text)).strip() or 'x'


def _family(name):
    """模型名 → 族标签（V / NA / CUSTOM），与 fit_engine.name_family 同口径。

    这里复制一份而不是 import：export_data 只依赖 numpy，server 那边会把
    fit_engine 也拖进来（fit_engine 要 circuit_builder/na_family），导出
    单表不该为了一个标签背上整条拟合链。两边规则改动要同步。
    """
    s = str(name or '').upper()
    for pfx, fam in (('BMDRT_AUTO_', 'V'), ('BMDRT_', 'V'), ('BAYES_V_', 'V'),
                     ('V-K', 'V'), ('X-PALL-', 'X'), ('X-QSER-', 'X'),
                     ('X-RSER-', 'X'), ('T1', 'NA'), ('CUSTOM', 'CUSTOM')):
        if s.startswith(pfx):
            return fam
    return ''


META_FIELDS = ('canonical_model', 'circuit_spec', 'topology',
               'diffusion_type', 'K', 'source_commit', 'legacy')


def _meta_of(q, model=None):
    """统一从 result_meta 取元数据；旧 X 结果走显式 legacy 映射。"""
    q = q or {}
    meta = q.get('result_meta')
    if isinstance(meta, dict):
        return meta
    if str(model or q.get('model') or '').startswith('X-'):
        try:
            import fit_engine as fe
            _, legacy_meta = fe.legacy_result_meta(
                model or q.get('model'), q.get('params') or {})
            if legacy_meta:
                return legacy_meta
        except Exception:                      # pragma: no cover
            pass
    return {}


def _legacy_param_map(model):
    """旧 X 模型的显式旧→新参数映射；非 X 或无 legacy 返回 {}。

    只依赖 x_family 的注册元数据，不整包 import fit_engine，
    保持 export_data 的轻量依赖（与 _family 同口径）。
    """
    if not str(model or '').startswith('X-'):
        return {}
    # x_family 只负责注册，注册结果落在 fit_engine.MODELS；
    # 所以这里直接读 fit_engine，不指望 x_family 持有 MODELS。
    try:
        import fit_engine as fe
        md = fe.MODELS.get(str(model)) or {}
        return dict((md.get('legacy') or {}).get('param_map') or {})
    except Exception:
        return {}


def _canonical_params(q):
    """统一的参数读取/规范化：返回 (mapped_params, meta)。

    - 新结果（带 result_meta）：原样返回，不做任何重映射；
    - 旧 X 结果：按模型注册的 legacy.param_map 把参数值映射为规范参数名，
      扩散参数编号（sigma1/Rws1 等）不在映射表里、原样保留；
    - 旧 V / 非 X：原样返回，不套任何映射。
    只读不改：调用方的原始记录（recs）不会被原地修改。
    """
    q = q or {}
    params = dict(q.get('params') or {})
    # 'spec' 是电路串元数据（供绘图消费），不是元件参数，不进参数列。
    params.pop('spec', None)
    # 'source_commit' 是历史来源证据，不是元件参数，不进参数列。
    params.pop('source_commit', None)
    meta = q.get('result_meta')
    if isinstance(meta, dict):
        return params, meta
    mapping = _legacy_param_map(q.get('model'))
    if not mapping:
        return params, {}
    mapped = {mapping.get(k, k): v for k, v in params.items()}
    return mapped, {'legacy': True, 'legacy_param_map': mapping}


def _sheet(group, i, sample, suffix, used):
    base = f"{GROUP_SHORT.get(group, group)}{i:02d}_{sample[:12]}_{suffix}"
    base = re.sub(r'[\\/:*?\[\]]', '_', base)[:31]
    name, k = base, 2
    while name in used:
        tail = f'~{k}'
        name = base[:31 - len(tail)] + tail
        k += 1
    used.add(name)
    return name


def build_datasets(recs, specs, what, *, models=None, drt_kw=None,
                   kk_fn=None, rpol_fn=None, header=True, fit_all=False,
                   fit_model=''):
    """按图组装数据集。返回 [{'key','group','title','suffix','header',
    'rows','note','file','sheet'}]。"""
    what = ['nyquist' if w == 'data' else
            ('nyquist' if w == 'spec' else
             ('nyquist' if w == 'fit' else w)) for w in what]
    want = [k for k in KEYS if k in set(what)]
    out = []
    used_sheets = set()

    def add(key, title, suffix, hdr, rows, note=None, sample=None, sidx=0):
        grp = GROUP[key]
        out.append(dict(key=key, group=grp, title=title, suffix=suffix,
                        sample=sample or '', sidx=sidx,
                        header=hdr if header else [],
                        rows=rows, note=note or GROUP_DESC.get(grp, '')))

    # ---------------- 汇总 / 参数：本来就是多谱一张表 ----------------
    # 参数列收集与参数行取值必须用同一份规范化结果：统一走
    # _canonical_params（旧 X 按 legacy.param_map 转规范名），列名和行值
    # 才不会出现「列是旧名、值是规范名」的错位。
    pnames = []
    norm_cache = {}
    for r in recs:
        for q in (r.get('fits') or []):
            _pa, _ = _canonical_params(q)
            norm_cache[id(q)] = _pa
            for k in _pa:
                if k not in pnames:
                    pnames.append(k)

    if 'summary' in want:
        hdr = ['sample', 'condition', 'potential_V', 'chosen_model',
               'winner_model', 'adoptable', 'stale', 'metric_model', 'fit_model',
               'n_points', 'n_masked', 'opt_status', 'Rs_ohm', 'Rpol_ohm',
               'f_peak_Hz',
               'Rwp_pct', 'Rwp_w_pct', 'rmse', 'BIC', 'ACF',
               'n_candidates', 'reason'] + list(META_FIELDS)
        rows = []
        for r in recs:
            sp = specs.get(r.get('id')) or {}
            ch = r.get('chosen') or 'NONE'
            mm = ch if ch != 'NONE' else (r.get('winner') or
                                          (r.get('fits') or [{}])[0].get('model'))
            fm = _fit_model(r, fit_model) or ''
            q = _fit_row(r, fm or mm) or {}
            # adoptable=0：要么没有采纳（弧尾超窗），要么采纳的只是「唯一过了
            # 数值门的候选」、残差已超门槛（fit_engine.ADOPT_RATIO）——这种
            # 模型的 Rct/τ 不能引用，汇总表里必须能一眼筛掉。
            _ad = r.get('adopt') or {}
            _os = _opt_status(q)
            _meta = _meta_of(q, mm) or _meta_of({}, mm)
            rows.append([
                _sample(r), r.get('condition') or '', _pot(r),
                ch, r.get('winner') or '',
                0 if (ch == 'NONE' or _unadoptable(r)) else 1,
                str(r.get('stale') or ''), mm or '', fm,
                len(sp.get('f') or r.get('f') or []),
                int(r.get('nmask') or len(sp.get('mask') or [])),
                '｜'.join(x for x in _os if x),
                _f(r.get('Rs_hf')), _f(r.get('Rpol')), _f(r.get('f_peak')),
                _f(q.get('rwp')), _f(q.get('rwp_w')), _f(q.get('rmse')),
                _f(q.get('bic')), _f(q.get('acf')),
                len(r.get('fits') or []), r.get('reason') or '',
            ] + [str(_meta.get(k) or '') for k in META_FIELDS])
        add('summary', '结果汇总', '结果汇总', hdr, rows)

    if 'params' in want:
        hdr = ['sample', 'potential_V', 'model', 'family', 'is_chosen',
               'is_winner', 'is_fitline', 'gate', 'opt_status', 'opt_msg',
               'rmse', 'BIC', 'Rwp_pct',
               'Rwp_w_pct', 'ACF'] + list(META_FIELDS) + pnames
        rows = []
        for r in recs:
            ch = r.get('chosen')
            fm = _fit_model(r, fit_model)
            # 候选行的族级提示（fit_engine.gate_candidate_rows 写进 ranking
            # 的 alarm）：参数表原来只有 is_chosen/is_winner 两列，V 族 alt-K
            # 和 n/a 族候选长得一模一样，导出后没法一眼筛掉。
            gates = {x.get('model'): (x.get('alarm') or '')
                     for x in (r.get('ranking') or [])}
            for q in (r.get('fits') or []):
                # 与列收集同一规范化结果（norm_cache），保证旧 X 的导出
                # 参数列名与数值都按 legacy.param_map 对齐到规范名。
                pa = norm_cache.get(id(q))
                if pa is None:
                    pa = _canonical_params(q)[0]
                mname = q.get('model')
                _os = _opt_status(q)
                _meta = _meta_of(q, mname) or _canonical_params(q)[1]
                rows.append([
                    _sample(r), _pot(r), mname, _family(mname),
                    1 if mname == ch else 0,
                    1 if mname == r.get('winner') else 0,
                    1 if mname == fm else 0,
                    gates.get(mname, ''), _os[0], _os[1],
                    _f(q.get('rmse')), _f(q.get('bic')),
                    _f(q.get('rwp')), _f(q.get('rwp_w')), _f(q.get('acf')),
                ] + [str(_meta.get(k) or '') for k in META_FIELDS] \
                  + [_f(pa.get(k)) for k in pnames])
        add('params', '拟合参数', '拟合参数', hdr, rows)

    # ---------------- 按谱出图数据 ----------------
    for idx, r in enumerate(recs, 1):
        sp = specs.get(r.get('id')) or {}
        stem = _sample(r)
        if not sp and not r.get('f_all'):
            continue
        f, zre, zim, mk = _spec_arrays(r, sp)
        if not len(f):
            continue
        z = zre + 1j * zim
        model = _fit_model(r, fit_model)

        if 'nyquist' in want:
            # 有坏点才加 masked 列：没坏点时文件就是干净的 X/Y 两列
            add('nyquist', f'{stem} 实测', '数据',
                ['Zre_ohm', 'negZim_ohm'] + (['masked'] if mk else []),
                [[float(a), float(-b)] + ([1 if i in mk else 0] if mk else [])
                 for i, (a, b) in enumerate(zip(zre, zim))],
                sample=stem, sidx=idx)
            models_here = ([q.get('model') for q in (r.get('fits') or [])]
                           if fit_all else [model])
            for m in [x for x in models_here if x]:
                got = _fit_curve(r, m, sp, models)
                if got is None:
                    continue
                fp, fr, fi = got
                sfx = '拟合' if m == model else f'拟合_{m}'
                add('nyquist', f'{stem} {m}', sfx,
                    ['Zre_ohm', 'negZim_ohm'],
                    [[float(a), float(-b)] for a, b in zip(fr, fi)],
                    note=GROUP_DESC['Nyquist'] + f' 模型：{m}。', sample=stem, sidx=idx)

        if 'bode' in want:
            # |Z| 和相位各自成文件：Origin 里一条曲线一个表，直接出图；
            # 要画双 Y 轴时再把两张表放进同一图层，比事后拆列省事。
            add('bode', f'{stem} |Z| 实测', 'Zmag数据',
                ['f_Hz', 'Zmag_ohm'] + (['masked'] if mk else []),
                [[float(fi), float(abs(zz))] + ([1 if i in mk else 0] if mk else [])
                 for i, (fi, zz) in enumerate(zip(f, z))],
                sample=stem, sidx=idx)
            add('bode', f'{stem} 相位 实测', '相位数据',
                ['f_Hz', 'phase_deg'] + (['masked'] if mk else []),
                [[float(fi), math.degrees(math.atan2(zz.imag, zz.real))]
                 + ([1 if i in mk else 0] if mk else [])
                 for i, (fi, zz) in enumerate(zip(f, z))],
                sample=stem, sidx=idx)
            got = _fit_curve(r, model, sp, models) if model else None
            if got is not None:
                fp, fr, fi = got
                zf = fr + 1j * fi
                add('bode', f'{stem} |Z| {model}', 'Zmag拟合',
                    ['f_Hz', 'Zmag_ohm'],
                    [[float(a), float(abs(b))] for a, b in zip(fp, zf)],
                    note=GROUP_DESC['Bode'] + f' 模型：{model}。',
                    sample=stem, sidx=idx)
                add('bode', f'{stem} 相位 {model}', '相位拟合',
                    ['f_Hz', 'phase_deg'],
                    [[float(a), math.degrees(math.atan2(b.imag, b.real))]
                     for a, b in zip(fp, zf)],
                    note=GROUP_DESC['Bode'] + f' 模型：{model}。',
                    sample=stem, sidx=idx)

        if 'resid' in want and model:
            zm = _model_at(r, model, f, models)
            if zm is not None:
                rows = []
                for i, (fi, zz, zf) in enumerate(zip(f, z, zm)):
                    err = (zz - zf) / abs(zf) if abs(zf) else 0j
                    rows.append([float(fi), float(err.real * 100),
                                 float(err.imag * 100)]
                                + ([1 if i in mk else 0] if mk else []))
                add('resid', f'{stem} {model}', 'ReIm',
                    ['f_Hz', 'resid_re_pct', 'resid_im_pct']
                    + (['masked'] if mk else []), rows,
                    sample=stem, sidx=idx,
                    note=GROUP_DESC['残差'] + f' 模型：{model}。')

        if 'drt' in want:
            kw = dict(drt_kw or {})
            orders = kw.pop('orders', None) or [kw.get('derivative_order', 1)]
            for od in orders:
                k2 = dict(kw, derivative_order=int(od))
                try:
                    res = _real_drt(sp, k2)
                except Exception as e:
                    add('drt', f'{stem} {od}阶', f'{od}阶',
                        ['tau_s', 'gamma_ohm'],
                        [[None, f'#DRT 失败: {type(e).__name__}: {e}']],
                        sample=stem, sidx=idx)
                    continue
                tau = np.asarray(res['tau'], float)
                gam = np.asarray(res['gamma'], float)
                sfx = f'{od}阶' if len(orders) > 1 else 'gamma'
                add('drt', f'{stem} {od}阶γ', sfx,
                    ['tau_s', 'gamma_ohm'],
                    [[float(t), float(g)] for t, g in zip(tau, gam)],
                    sample=stem, sidx=idx)

        if 'kk' in want and kk_fn is not None:
            try:
                kk = kk_fn(sp)
            except Exception as e:
                add('kk', f'{stem} KK 失败', '失败',
                    ['f_Hz', 'res_re_pct'],
                    [[None, f'#KK 失败: {type(e).__name__}: {e}']], sample=stem, sidx=idx)
                continue
            sug = set(int(i) for i in (kk.get('suggested') or []))
            mkk = set(int(i) for i in (kk.get('mask') or []))
            add('kk', f'{stem} KK 残差', '残差',
                ['f_Hz', 'res_re_pct', 'res_im_pct', 'suggested_mask',
                 'masked'],
                [[float(fi), float(kk['res_re'][i] * 100),
                  float(kk['res_im'][i] * 100),
                  1 if i in sug else 0, 1 if i in mkk else 0]
                 for i, fi in enumerate(kk.get('f') or [])],
                note=GROUP_DESC['KK'], sample=stem, sidx=idx)
            zr = kk.get('zkk_re') or []
            zi = kk.get('zkk_im') or []
            if len(zr) == len(f):
                add('kk', f'{stem} KK 重建', '重建',
                    ['f_Hz', 'Zre_meas_ohm', 'negZim_meas_ohm',
                     'Zre_kk_ohm', 'negZim_kk_ohm'],
                    [[float(f[i]), float(zre[i]), float(-zim[i]),
                      float(zr[i]), float(-zi[i])] for i in range(len(f))],
                    note=GROUP_DESC['KK'], sample=stem, sidx=idx)

    # ---------------- 多谱一张的派生表 ----------------
    if 'rpol' in want and rpol_fn is not None:
        hdr = ['sample', 'condition', 'potential_V', 'Rpol_0p1Hz_ohm',
               'log10_1_over_Rpol', 'f_peak_Hz', 'Rs_ohm', 'chosen_model']
        rows = []
        for r in recs:
            try:
                rp = _f(rpol_fn(r))
            except Exception:
                rp = None
            rows.append([_sample(r), r.get('condition') or '', _pot(r), rp,
                         (_f(math.log10(1.0 / rp)) if rp and rp > 0 else None),
                         _f(r.get('f_peak')), _f(r.get('Rs_hf')),
                         _picked_model(r) or ''])
        add('rpol', 'Rpol / 伪Tafel', 'Rpol伪Tafel', hdr, rows)

    if 'peaks' in want:
        hdr = ['sample', 'potential_V', 'peak', 'tau_s', 'f_Hz', 'R_ohm',
               'frac_Rp', 'height_ohm', 'prominence_ohm',
               'lambda_sensitivity', 'sensitivity_detail', 'window_edge',
               'supported']
        rows = []
        kw = dict(drt_kw or {})
        kw.pop('orders', None)
        for r in recs:
            sp = specs.get(r.get('id'))
            if not sp:
                continue
            try:
                pk = _peaks_of(sp, kw)
            except Exception as e:
                rows.append([_sample(r), _pot(r),
                             f'#峰表失败: {type(e).__name__}: {e}'])
                continue
            for p in pk.get('peaks') or []:
                rows.append([
                    _sample(r), _pot(r), p.get('index'),
                    _f(p.get('tau')), _f(p.get('f')), _f(p.get('resistance')),
                    _f(p.get('frac_rp')), _f(p.get('height')),
                    _f(p.get('prominence')),
                    p.get('lambda_sensitivity') or '',
                    p.get('sensitivity_detail') or '',
                    1 if p.get('window_edge') else 0,
                    1 if p.get('supported') else 0])
        add('peaks', 'DRT 峰表', 'DRT峰表', hdr, rows)

    # 按「图」再按谱号排序：zip 里文件夹天然分组，xlsx 的 sheet 也整齐
    out.sort(key=lambda t: (KEYS.index(t['key']), t.get('sidx') or 0))

    # 文件名 / sheet 名：按谱编号（同一条谱的实测/拟合共用一个号）
    for t in out:
        grp = t['group']
        i = t.get('sidx') or 0
        if t['key'] in ('summary', 'params', 'rpol', 'peaks'):
            t['file'] = f'{grp}/{_safe(t["suffix"])}.csv'
            t['sheet'] = _sheet(grp, 0, '', t['suffix'], used_sheets)
            t['sheet'] = t['sheet'].replace('00_', '')
        else:
            sample = t.get('sample') or t['title']
            t['file'] = f'{grp}/{i:02d}_{_safe(sample)}_{_safe(t["suffix"])}.csv'
            t['sheet'] = _sheet(grp, i, sample, t['suffix'], used_sheets)
    return out


# --------------------------------------------------------------------------
# 写文件
# --------------------------------------------------------------------------
def _cell(v):
    if v is None:
        return ''
    if isinstance(v, float):
        return f'{v:.10g}'
    return v


def _csv_bytes(header, rows):
    out = io.StringIO()
    w = csv.writer(out, lineterminator='\r\n')
    if header:
        w.writerow(header)
    for row in rows:
        w.writerow([_cell(v) for v in row])
    return out.getvalue().encode('utf-8-sig')


def to_csv(datasets):
    t = datasets[0]
    return _csv_bytes(t['header'], t['rows'])


def to_zip(datasets, meta=None):
    """每个数据集一个 CSV，按图分文件夹 + README。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for t in datasets:
            z.writestr(t['file'], _csv_bytes(t['header'], t['rows']))
        lines = ['EIS 批量拟合面板 · 导出说明', '=' * 40, '']
        if meta:
            for k, v in meta.items():
                lines.append(f'{k}: {v}')
            lines.append('')
        lines.append('按图分文件夹，一个文件就是一张能直接进 Origin 的表：')
        lines.append('第一列 X、其余列 Y；拟合线是密网格，实测点是散点。')
        lines.append('')
        cur = None
        for t in datasets:
            if t['group'] != cur:
                cur = t['group']
                lines.append(f'[{cur}] {GROUP_DESC.get(cur, "")}')
            lines.append(f'  {t["file"]}  ({len(t["rows"])} 行)  '
                         f'列: {", ".join(t["header"] or ["(无表头)"])}')
        lines.append('')
        lines.append('对比图没有单独文件：它就是 Nyquist 的多谱叠加，')
        lines.append('把多个 Nyquist 数据文件拖进同一图层即可。')
        lines.append('CSV 为 UTF-8 with BOM（Excel 双击不乱码）。')
        z.writestr('README.txt', '\n'.join(lines).encode('utf-8-sig'))
    return buf.getvalue()


def to_xlsx(datasets, meta=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws0 = wb.active
    ws0.title = '说明'
    bold = Font(bold=True)
    fill = PatternFill('solid', fgColor='EEF4FB')

    ws0.append(['EIS 批量拟合面板 · 导出说明'])
    ws0['A1'].font = Font(bold=True, size=13)
    if meta:
        for k, v in meta.items():
            ws0.append([k, str(v)])
    ws0.append([])
    ws0.append(['表', '行数', '口径'])
    for c in ('A', 'B', 'C'):
        ws0[f'{c}{ws0.max_row}'].font = bold
        ws0[f'{c}{ws0.max_row}'].fill = fill
    for t in datasets:
        ws0.append([f"{t['sheet']}（{t['title']}）", len(t['rows']), t['note']])
    ws0.append([])
    ws0.append(['对比图不单独出：即 Nyquist 的多谱叠加。'])
    ws0.column_dimensions['A'].width = 30
    ws0.column_dimensions['B'].width = 10
    ws0.column_dimensions['C'].width = 96
    for row in ws0.iter_rows(min_row=1, max_row=ws0.max_row, max_col=3):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=(c.column == 3))

    for t in datasets:
        ws = wb.create_sheet(t['sheet'])
        if t['header']:
            ws.append(t['header'])
            for c in ws[1]:
                c.font = bold
                c.fill = fill
                c.alignment = Alignment(vertical='center')
            ws.freeze_panes = 'A2'
        for row in t['rows']:
            ws.append(row)
        for j, h in enumerate(t['header'] or [], 1):
            width = len(str(h))
            for row in t['rows'][:200]:
                if j - 1 < len(row) and row[j - 1] is not None:
                    width = max(width, len(str(_cell(row[j - 1]))))
            ws.column_dimensions[get_column_letter(j)].width = min(
                max(width + 2, 8), 38)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def stamp():
    return time.strftime('%Y%m%d_%H%M')
