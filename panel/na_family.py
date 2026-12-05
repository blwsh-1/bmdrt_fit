# -*- coding: utf-8 -*-
"""bmdrt n/a 族的统一递归实现（不改 bmdrt 任何文件）。

原来 T15/T16/T17 是三条硬编码描述串，nested_recursive.py 又有一份独立递归。
这里把两者合并为**一个递归求原语 + 一个模型生成器**：

    parallel(*zs) = 1 / Σ(1/z)
    nested 节点 node(i) = parallel(Qw_i, R_i + node(i+1))
    最内层 node(layers) = parallel(Qw_i, R_i + Z_branch + Z_diff)
    adr   节点        = parallel(Qw, Rct + Z_diff, RL)      ← 同一并联原语

因此 adr（三支路并联）与 nested（任意层梯形并联）只差节点展开方式，
不再需要各自维护一份正演代码。T15–T17 现在由本文件生成，参数名与
fit_models.decide_topology 的门判据保持一致（R{i}/Q{i}/n{i}）。

参数命名沿用 bm_top：
  nested: Rs, R1..RL, Q1..QL, n1..nL, 支路分支参数, 可选扩散参数, 可选 L
  adr   : Rs, Q, n, Rct, R_ad, tau_ad, 可选扩散参数, 可选 L
  branch=parallel → R_ad/tau_ad；series → R_L/L_ad；capacitive → Q_b/n_b
  diffusion: None / Winf(Aw) / Wo(Rwo,tauD) / Wshort(Rws,tauD)
             （"Ws" 是 Winf 的旧名别名，与 impedance 层的 Ws=透射无关）

所有阻抗用**角频率 ω**，与 fit_models.MODELS 一致；调用 bm_top 时除以 2π。
"""
import numpy as np

BRANCHES = ('parallel', 'series', 'capacitive')
DIFFUSION_KEYS = {'Winf': ('Aw',), 'Wo': ('Rwo', 'tauD'),
                  'Wshort': ('Rws', 'tauD'), 'Ws': ('Aw',)}


# ---------- 统一原语（递归、任意支路数） ----------
def parallel(*zs):
    """导纳相加：1 / Σ(1/z)。任意条支路，避免 1/(1/a+1/b) 的硬编码。"""
    inv = np.zeros_like(np.asarray(zs[0], dtype=complex))
    for z in zs:
        inv = inv + 1.0 / np.asarray(z)
    return 1.0 / inv


def z_qw(w, Q, n, w_ref=None):
    """bmdrt 窗口幅值参数化 CPE，与 bm_top.z_cpe 同式。"""
    w = np.asarray(w, float)
    wr = w_ref if w_ref is not None else float(np.sqrt(np.min(w) * np.max(w)))
    return Q * (wr / w) ** n * np.exp(-1j * n * np.pi / 2.0)


def z_rl_parallel(w, R, tau):
    """R∥L，与 bm_top.z_rl_parallel 同式。"""
    x = np.asarray(w, float) * tau
    return R * (1j * x) / (1.0 + 1j * x)


def z_diffusion(w, pm, diffusion):
    """Warburg 三项，与 bm_top._diffusion_np 同式；None → 标量 0。"""
    if diffusion is None:
        return 0.0
    if diffusion in ('Winf', 'Ws'):
        return pm['Aw'] / np.sqrt(1j * np.asarray(w, float))
    if diffusion in ('Wo', 'Wshort'):
        rkey = 'Rwo' if diffusion == 'Wo' else 'Rws'
        s = np.sqrt(1j * np.asarray(w, float) * pm['tauD'])
        f = np.tanh(s) if diffusion == 'Wshort' else 1.0 / np.tanh(s)
        return pm[rkey] * f / s
    raise ValueError(f'unknown diffusion={diffusion!r}')


def _branch_z(w, pm, branch, w_ref):
    if branch == 'parallel':
        return z_rl_parallel(w, pm['R_ad'], pm['tau_ad'])
    if branch == 'series':
        return pm['R_L'] + 1j * np.asarray(w, float) * pm['L_ad']
    if branch == 'capacitive':
        return z_qw(w, pm['Q_b'], pm['n_b'], w_ref)
    raise ValueError(f'branch must be one of {BRANCHES}, got {branch!r}')


def _check(diffusion, branch, layers=None):
    if branch not in BRANCHES:
        raise ValueError(f'branch must be one of {BRANCHES}, got {branch!r}')
    if diffusion is not None and diffusion not in DIFFUSION_KEYS:
        raise ValueError(f'diffusion must be None or {tuple(DIFFUSION_KEYS)}, got {diffusion!r}')
    if layers is not None and (not isinstance(layers, int) or layers < 1):
        raise ValueError(f'layers must be a positive int, got {layers!r}')


def z_nested_any(w, pm, layers=2, branch='parallel', diffusion=None,
                 include_L=False, w_ref=None):
    """递归嵌套并联正演（层数任意，逐位等价 bm_top.z_nested 的 1/2 层）。"""
    _check(diffusion, branch, layers)
    w = np.asarray(w, float)
    wr = w_ref if w_ref is not None else float(np.sqrt(np.min(w) * np.max(w)))
    zb = _branch_z(w, pm, branch, wr)
    zw = z_diffusion(w, pm, diffusion)   # 只在最内层节点出现一次

    def node(i):
        inner = pm[f'R{i}'] + zb + zw if i == layers else pm[f'R{i}'] + node(i + 1)
        return parallel(z_qw(w, pm[f'Q{i}'], pm[f'n{i}'], wr), inner)

    z = pm['Rs'] + node(1)
    if include_L:
        z = z + 1j * w * pm['L']
    return z


def z_adr_any(w, pm, diffusion=None, include_L=False, w_ref=None):
    """adr 三支路并联正演：Rs + [Qw ∥ (Rct+Z_W) ∥ RL]，与 bm_top.z_adr 同式。"""
    _check(diffusion, 'parallel')
    w = np.asarray(w, float)
    wr = w_ref if w_ref is not None else float(np.sqrt(np.min(w) * np.max(w)))
    zc = z_qw(w, pm['Q'], pm['n'], wr)
    za = z_rl_parallel(w, pm['R_ad'], pm['tau_ad'])
    zf = pm['Rct'] + z_diffusion(w, pm, diffusion)
    z = pm['Rs'] + parallel(zc, zf, za)
    if include_L:
        z = z + 1j * w * pm['L']
    return z


# ---------- 统一模型生成器（产出与 MODELS 同构的 dict） ----------
def build_na_model(kind='nested', layers=2, branch='parallel', diffusion=None,
                   include_L=False, description=''):
    """生成可直接注册进 fit_models.MODELS 的 n/a 族模型。"""
    _check(diffusion, branch, layers if kind == 'nested' else None)
    if kind not in ('nested', 'adr'):
        raise ValueError(f"kind must be 'nested' or 'adr', got {kind!r}")

    names, los, his, inits = [], [], [], []

    def add(name, lo, hi, fn):
        names.append(name); los.append(lo); his.append(hi); inits.append(fn)

    add('Rs', 0.0, 1e3, lambda w, z: float(np.min(z.real)))

    if kind == 'adr':
        add('Q', 1e-12, 1e7, lambda w, z: float(np.max(np.abs(z))))
        add('n', 0.3, 1.0, lambda w, z: 0.85)
        add('Rct', 1e-3, 1e7, lambda w, z: max(float(np.ptp(z.real)) * 0.6, 1e-3))
        add('R_ad', 1e-3, 1e7, lambda w, z: max(float(np.ptp(z.real)) * 2.0, 1e-2))
        add('tau_ad', 1e-6, 1e6, lambda w, z: 1.0 / max(float(np.min(w)), 1e-12))
    else:
        span = lambda z: max(float(np.ptp(z.real)), 1e-3)
        for i in range(1, layers + 1):
            decay = 0.6 ** (i - 1)
            add(f'R{i}', 1e-3, 1e7,
                lambda w, z, d=decay: max(span(z) * d, 1e-3))
            add(f'Q{i}', 1e-12, 1e7,
                lambda w, z: float(np.max(np.abs(z))))
            add(f'n{i}', 0.3, 1.0, lambda w, z: 0.85)
        if branch == 'parallel':
            add('R_ad', 1e-3, 1e7, lambda w, z: max(span(z) * 2.0, 1e-2))
            add('tau_ad', 1e-6, 1e6, lambda w, z: 1.0 / max(float(np.min(w)), 1e-12))
        elif branch == 'series':
            add('R_L', 1e-3, 1e7, lambda w, z: max(span(z), 1e-3))
            add('L_ad', 0.0, 1e6, lambda w, z: 1.0 / max(float(np.max(w)), 1e-12))
        else:
            add('Q_b', 1e-12, 1e7, lambda w, z: float(np.max(np.abs(z))) * 0.1)
            add('n_b', 0.3, 1.0, lambda w, z: 0.85)

    for key in DIFFUSION_KEYS.get(diffusion, ()):
        if key in ('Rwo', 'Rws'):
            add(key, 0.0, 1e7, lambda w, z: max(float(np.ptp(z.real)), 1e-3))
        elif key == 'Aw':
            add(key, 0.0, 1e6, lambda w, z: 100.0)
        else:  # tauD
            add(key, 1e-6, 1e6, lambda w, z: 1.0 / max(float(np.min(w)), 1e-12))
    if include_L:
        add('L', 0.0, 1e3, lambda w, z: 1e-4)

    def zfun(w, p):
        pm = dict(zip(names, p))
        if kind == 'adr':
            return z_adr_any(w, pm, diffusion=diffusion, include_L=include_L)
        return z_nested_any(w, pm, layers=layers, branch=branch,
                            diffusion=diffusion, include_L=include_L)

    def initfun(w, z):
        return np.array([fn(w, z) for fn in inits], dtype=float)

    def unpack(p):
        d = dict(zip(names, p))
        d['Rs'] = d['Rs']
        if kind == 'adr':
            # 并联族的结构性不变量：只有 G / L_ad 可报，单值不可当独立测量量
            d['G'] = 1.0 / d['Rct'] + 1.0 / d['R_ad']
            d['L_ad'] = d['R_ad'] * d['tau_ad']
        return d

    btag = {'parallel': 'RL', 'series': 'RS', 'capacitive': 'Qw'}[branch]
    dtags = {'Winf': '+W', 'Ws': '+W', 'Wo': '+Wo', 'Wshort': '+Wshort'}.get(diffusion, '')
    ltag = '+L' if include_L else ''
    if kind == 'adr':
        spec = f'R + (Qw | Rct{dtags} | RL{ltag})'
    else:
        # layers=2 → R + (Qw|(R+(Qw|(R+RL))))：每层开两个括号，共 2·layers 个
        spec = ('R + ' + '(Qw|(R+' * layers + btag + dtags
                + ')' * (2 * layers) + ltag)
    return dict(nparam=len(names), z=zfun, unpack=unpack, init=initfun,
                bounds=(los, his), spec=spec, circuit=spec,
                description=description,
                param_names=names, family='NA', kind=kind, layers=layers if kind == 'nested' else 1,
                branch=branch, diffusion=diffusion, include_L=include_L)


# 只注册默认核心配置；任意 layers/branch/diffusion 可用 build_na_model 现场扩展
NA_CONFIGS = [
    ('T15_bmdrt_adr', dict(kind='adr'), 'bmdrt adr：Rs + [Qw ∥ Rct ∥ RL]（递归并联单节点）'),
    ('T16_bmdrt_nested2', dict(kind='nested', layers=2), 'bmdrt nested 两层梯形并联（递归）'),
    ('T17_bmdrt_nested1', dict(kind='nested', layers=1), 'bmdrt nested 单层梯形并联（递归）'),
    ('T18_bmdrt_nested3', dict(kind='nested', layers=3), '递归三层梯形并联（bmdrt 原版不支持）'),
]
NA_ALL = tuple(name for name, _, _ in NA_CONFIGS)
NA_CORE = ('T15_bmdrt_adr', 'T16_bmdrt_nested2')


def register_na_family(models, configs=NA_CONFIGS):
    made = []
    for name, kw, desc in configs:
        models[name] = build_na_model(description=desc, **kw)
        made.append(name)
    return made


def na_catalog(configs=NA_CONFIGS):
    """[(name, spec, description)]，供 --list 展示。"""
    out = []
    for name, kw, desc in configs:
        m = build_na_model(**kw)
        out.append((name, m['spec'], desc))
    return out
