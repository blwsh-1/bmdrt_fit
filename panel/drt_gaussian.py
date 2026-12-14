"""DRTtools-Lite / pyDRTtools 同款 Gaussian-RBF DRT（Python 移植）。

口径逐项对齐 `Mycroft2333/DRTtools-Lite` 的 drt-core-script（JS），
脚本副本在 `panel/workspace/drt_core_lite.js`，参照输出在同目录
`drt_ref_<sample>.json`。核心公式：

    Z(ω) = Rs + jωL + ∫ γ(lnτ)/(1+jωτ) dlnτ
    γ(x) = Σ c_j exp(-(ε (x - lnτ_j))²),  c_j ≥ 0
    min ||A x - b||² + λ xᵀ M x,   Rs/L 列不罚

其中 M 是 Gaussian 一阶/二阶导数的**精确 L2 内积**（不是有限差分），
ε = 2·shapeCoeff·√ln2 / spacing，默认 shapeCoeff=0.5 → FWHM = 2Δlnτ。

与项目 `drt.py` 的区别（不是"更好"，是口径不同）：
- 基函数：Gaussian RBF（中心 τ=1/f，峰宽由 FWHM 决定） vs 三角帽基
- 数据：Re+Im 复数联合 vs 复合同样联合但 σ 加权
- 惩罚：精确导数内积 M + λ 手动/GCV vs 二阶差分 + λ 自动
- RBF 中心放置：DRTtools 把基函数中心放在 τ=1/f，主流程 drt.py 放 τ=1/(2πf)；
  但这只是基函数网格的放置规则，不是 γ 的物理标度。两者核函数都用 ω=2πf，
  拟合出的 γ 峰位都落在真实时间常数 1/(2πf_peak) 上（实测同一数据 OER 1.0V：
  drt.py 1.86 ms、本实现 1.77 ms、-Im 极大 2.0 ms，三者一致）。

用法（面板内部）：
    from drt_gaussian import drt_gaussian
    res = drt_gaussian(f, Z, mode='pyDRTtools', lam=1e-3,
                       lambda_method='manual', derivative_order=1)
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import nnls, minimize_scalar
from scipy.signal import find_peaks

LOG2PI = np.log(2 * np.pi)


def _validate(f, Z):
    """与 DRTtools-Lite validateData 同口径：f 降序（HF 在前）。

    这样 logCenters=-ln(f) 才是升序，spacing>0、τ 中心从短到长排列，
    直接对应 DRTtools 导出的 centers/gamma 顺序。
    """
    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    o = np.argsort(f)[::-1]
    return f[o], Z[o]


def _grid(f, mode, shape_coeff, fast_dec, slow_dec):
    """RBF 中心：pyDRTtools 模式 τ=1/f 逐频点；padded 模式两端补中心。"""
    n = len(f)
    logs = -np.log(f)                     # ln(1/f)，与 DRTtools-Lite 同
    spacing = (logs[-1] - logs[0]) / (n - 1)
    epsilon = 2 * shape_coeff * np.sqrt(np.log(2)) / spacing
    if mode == 'pyDRTtools':
        return logs, epsilon
    if mode == 'padded':
        nf = int(np.ceil(fast_dec * np.log(10) / spacing))
        ns = int(np.ceil(slow_dec * np.log(10) / spacing))
        if nf + ns + n > 256:
            raise ValueError(f'padded 模式基函数超过 256（n={n}, fast={nf}, slow={ns}）')
        before = logs[0] - np.arange(nf, 0, -1) * spacing
        after = logs[-1] + np.arange(1, ns + 1) * spacing
        return np.concatenate([before, logs, after]), epsilon
    if mode == 'extended':
        count = 81
        lo = -LOG2PI - np.log(f[0]) - np.log(10)
        hi = -LOG2PI - np.log(f[-1]) + np.log(10)
        return np.linspace(lo, hi, count), epsilon
    raise ValueError(f'未知模式 {mode}')


def _quadrature(epsilon):
    """Simpson 权重：u=ε(x-center)，|u|≤7，步长 ≤ min(0.055, 0.09ε)。"""
    limit = 7.0
    intervals = int(np.ceil(2 * limit / min(0.055, 0.09 * epsilon)))
    intervals += intervals % 2
    if intervals > 200000:
        raise ValueError('频率跨度过大，积分网格过密')
    h = 2 * limit / intervals
    u = -limit + h * np.arange(intervals + 1)
    w = h / (3 * epsilon) * np.exp(-u * u)
    w[0] /= 1; w[-1] /= 1
    w[1:-1:2] *= 4
    w[2:-1:2] *= 2
    return u / epsilon, w                 # offset in lnτ, weight


def _kernel(log_alpha):
    """稳定 Debye 核 [Re 1/(1+x²), Im -x/(1+x²)]，x=exp(log_alpha)。"""
    pos = log_alpha >= 0
    out = np.empty(log_alpha.shape + (2,), float)
    t = np.where(pos, np.exp(-log_alpha), np.exp(log_alpha))
    d = 1 + t * t
    re = np.where(pos, t * t / d, 1 / d)
    im = -np.where(pos, t / d, t / d)
    out[..., 0] = re
    out[..., 1] = im
    return out


def _hat_basis(x, centers):
    """三角帽（PWL）基矩阵 (len(x), m)：中心取 1、相邻中心取 0。

    与 Gaussian 的 exp(-(εΔ)²) 不同，PWL 是 DRTtools
    `basis_type='piecewise_linear'` 的 nodal 口径：节点上取 1，相邻节点
    取 0，节点间线性插值。**支撑按相邻节点的实际间距**，不假设等距——
    真实 EIS 频率常不是严格 log 等距（实测 log f 间距可差 ±20%），
    用平均间距会让 hat 在疏处重叠不足、密处过度重叠。
    """
    x = np.asarray(x, float)
    c = np.asarray(centers, float)
    m = len(c)
    H = np.zeros((len(x), m), float)
    for j in range(m):
        lo = c[j - 1] if j > 0 else c[0] - (c[1] - c[0])
        hi = c[j + 1] if j < m - 1 else c[-1] + (c[-1] - c[-2])
        H[:, j] = np.clip(np.minimum((x - lo) / (c[j] - lo),
                                     (hi - x) / (hi - c[j])), 0.0, 1.0)
    return H


def build_system(f, Z, mode='pyDRTtools', shape_coeff=0.5,
                 derivative_order=1, include_L=False,
                 fast_dec=2, slow_dec=1, basis='gaussian'):
    """构造 DRT 线性系统。

    basis='gaussian'：Gaussian-RBF 基 + 精确导数内积惩罚（DRTtools 默认）。
    basis='pwl'：三角帽（piecewise-linear）基 + 差分矩阵惩罚，对应
    DRTtools 的 `basis_type='piecewise_linear'`；中心仍取 τ=1/f 的节点。
    """
    f, Z = _validate(f, Z)
    n = len(f)
    offset = 2 if include_L else 1

    if str(basis).lower() in ('pwl', 'piecewise', 'piecewise_linear'):
        basis = 'pwl'
        log_c = -np.log(f)                    # f 降序 → log_c 升序
        # padded：两端各补若干节点，吸收窗外的弛豫，减少端点堆积。
        # PWL 的端点只有半个 hat，不补点会把拟合不掉的尾巴堆成边缘伪峰。
        if str(mode).lower() == 'padded' and len(log_c) > 1:
            spacing = (log_c[-1] - log_c[0]) / (len(log_c) - 1)
            nf = int(np.ceil(fast_dec * np.log(10) / spacing))
            ns = int(np.ceil(slow_dec * np.log(10) / spacing))
            before = log_c[0] - np.arange(nf, 0, -1) * spacing
            after = log_c[-1] + np.arange(1, ns + 1) * spacing
            log_c = np.concatenate([before, log_c, after])
        m = len(log_c)
        epsilon = float('nan')                # PWL 无 FWHM 参数
        d = (log_c[-1] - log_c[0]) / (m - 1) if m > 1 else 1.0
        ln_fine = np.linspace(log_c[0] - d, log_c[-1] + d, 8 * m + 1)
        dx = ln_fine[1] - ln_fine[0]
        H = _hat_basis(ln_fine, log_c) * dx   # 细网格积分权重 = dx
        K = _kernel(LOG2PI + np.log(f)[:, None] + ln_fine[None, :])
        A_re = K[..., 0] @ H
        A_im = K[..., 1] @ H
    else:
        basis = 'gaussian'
        log_c, epsilon = _grid(f, mode, shape_coeff, fast_dec, slow_dec)
        m = len(log_c)
        offs, weights = _quadrature(epsilon)
        log_w = LOG2PI + np.log(f)
        A_re = np.zeros((n, m), float)
        A_im = np.zeros((n, m), float)
        for j in range(m):
            # (n, nq) → kernel → 按权重积分
            la = log_w[:, None] + log_c[j] + offs[None, :]
            K = _kernel(la)
            A_re[:, j] = K[..., 0] @ weights
            A_im[:, j] = K[..., 1] @ weights

    p = m + offset
    A = np.zeros((2 * n, p), float)
    A[:n, 0] = 1.0
    if include_L:
        A[n:2*n, 1] = 2 * np.pi * f
    A[:n, offset:] = A_re
    A[n:2*n, offset:] = A_im
    b = np.concatenate([Z.real, Z.imag])

    M = np.zeros((p, p), float)
    if basis == 'pwl':
        # DRTtools PWL：差分矩阵的 Tikhonov 惩罚（不是 Gaussian 导数内积）
        if derivative_order == 1:
            D = np.zeros((m - 1, m), float)
            for i in range(m - 1):
                D[i, i], D[i, i + 1] = -1.0, 1.0
        else:
            D = np.zeros((m - 2, m), float)
            for i in range(m - 2):
                D[i, i:i + 3] = [1.0, -2.0, 1.0]
        M[offset:, offset:] = D.T @ D
    else:
        # M：Gaussian 导数内积（精确），factor = ε^(2d-1) √(π/2)
        factor = epsilon ** (1 if derivative_order == 1 else 3) * np.sqrt(np.pi / 2)
        for j in range(m):
            for k in range(j + 1):
                a = epsilon * (log_c[j] - log_c[k])
                a2 = a * a
                poly = (1 - a2) if derivative_order == 1 else (3 - 6 * a2 + a2 * a2)
                value = factor * poly * np.exp(-a2 / 2)
                M[j + offset, k + offset] = M[k + offset, j + offset] = value
    return dict(A=A, b=b, M=M, f=f, Z=Z, log_c=log_c, epsilon=epsilon,
                offset=offset, m=m, p=p, n=n, mode=mode, basis=basis,
                derivative_order=derivative_order, include_L=include_L)


def _solve_nn(H, g):
    """与 JS solveNonnegative 同目标：min yᵀHy - 2gᵀy, y≥0。

    关键：nnls(C, q) 最小化 ‖Cx-q‖²，正规方程是 CᵀCx=Cᵀq。若直接把缩放后的
    H 当 C 传入，实际解的是 H²x=Hg，正则强度被平方，系数会严重偏移（实测
    Rs 差 0.002、Rp 差 0.21、主峰从 1.8ms 跑到 6.8s）。正确做法是把 H
    Cholesky 分解 H=L·Lᵀ，再 nnls(Lᵀ, z)，其中 L·z=g：此时正规方程
    L·Lᵀ·x = L·z = g，即 Hx=g，与 JS 的 active-set Cholesky 完全同目标。
    """
    try:
        L = np.linalg.cholesky(H)          # H = L Lᵀ
    except np.linalg.LinAlgError:
        # 数值秩不足时加极小对角扰动，再试一次
        scale = max(float(np.max(np.diag(H))), 1e-300)
        L = np.linalg.cholesky(H + np.eye(H.shape[0]) * scale * 1e-12)
    z = np.linalg.solve(L, g)              # L z = g
    x, _ = nnls(L.T, z, maxiter=5000)
    return x


def _hat_trace_resid(A, M, b, lam):
    """GCV 用无约束岭解的 hat matrix（pyDRTtools 口径）。"""
    p = M.shape[0]
    MM = M.copy()
    for i in range(A.shape[1]):
        if MM[i, i] == 0:
            MM[i, i] = 1e-12
    B = A.T @ A + lam * MM
    try:
        inv = np.linalg.inv(B)
    except np.linalg.LinAlgError:
        inv = np.linalg.pinv(B)
    K = A @ inv @ A.T
    I = np.eye(len(b))
    r = (I - K) @ b
    denom = np.trace(I - K) / len(b)
    if denom <= 1e-14:
        return np.inf
    return float(np.mean(r ** 2) / denom ** 2)


def _cv_folds(n, k=3):
    """交错三折：每折都覆盖整个频段，避免连续分块让某折只剩高频或低频。"""
    return [(np.where(np.arange(n) % k == j)[0],
             np.where(np.arange(n) % k != j)[0]) for j in range(k)]


def _cv1se_score(system, lam, folds, robust=False):
    """三折 CV 的均方预测误差与标准误；robust 用中位数/中位数绝对偏差。"""
    A, M, b = system['A'], system['M'], system['b']
    n = system['n']
    amp = max(float(np.max(np.abs(b))), 1e-300)
    bs = b / amp
    per = []
    for te, tr in folds:
        rows_tr = np.concatenate([tr, tr + n])
        rows_te = np.concatenate([te, te + n])
        At, bt = A[rows_tr], bs[rows_tr]
        H = At.T @ At + lam * M
        g = At.T @ bt
        x = _solve_nn(H, g)
        r = A[rows_te] @ x - bs[rows_te]
        per.append(float(np.mean(r ** 2)))
    per = np.asarray(per, float)
    if robust:
        med = float(np.median(per))
        mad = float(np.median(np.abs(per - med))) * 1.4826
        return med, mad / np.sqrt(len(per))
    return float(np.mean(per)), float(np.std(per, ddof=1) / np.sqrt(len(per)))


def select_lambda_cv1se(system, k=3, grid=None, robust=False):
    """复数谱点 k 折交叉验证 + 1-SE 规则（比 GCV 更抗过拟合）。

    1-SE：先找 CV 误差最小的 λ_min，再在误差 ≤ err(λ_min)+SE 的 λ 中
    取最大的一个（最简模型）。对 MoO3 OER 1.0V，CV-min/GCV 会选到
    ~1e-5 并让长 τ 边界伪峰成为主峰，1-SE 选到 1e-2、主峰回到 1.77 ms。
    """
    A, M, b = system['A'], system['M'], system['b']
    if grid is None:
        # 上限到 1e2：原 1e1 常让 1-SE 选到边界 λ=10（失去「在区间内选」的意义）。
        grid = np.logspace(-7, 2, 51)
    grid = np.asarray(grid, float)
    folds = _cv_folds(system['n'], k)
    means, ses = [], []
    for lm in grid:
        try:
            m, s = _cv1se_score(system, lm, folds, robust=robust)
        except Exception:
            m, s = np.inf, 0.0
        means.append(m); ses.append(s)
    means, ses = np.asarray(means, float), np.asarray(ses, float)
    ok = np.isfinite(means)
    if not ok.any():
        return 1e-2, dict(method='cv1se', status='all_failed')
    i = int(np.argmin(np.where(ok, means, np.inf)))
    thr = means[i] + ses[i]
    cand = np.where(ok & (means <= thr))[0]
    j = int(np.max(cand)) if len(cand) else i
    return float(grid[j]), dict(method='cv1se', status='ok',
                                lambda_min=float(grid[i]),
                                score_min=float(means[i]), se=float(ses[i]),
                                threshold=float(thr), n_candidates=int(len(cand)),
                                k=int(k), robust=bool(robust))


def select_lambda(system, lambda_method='gcv', lam=1e-3,
                  cv_k=3, cv_robust=False):
    A, M, b = system['A'], system['M'], system['b']
    if lambda_method == 'manual':
        return float(lam), dict(method='manual')
    if str(lambda_method).lower() in ('cv1se', 'cv-1se', 'cv_1se', '1se'):
        return select_lambda_cv1se(system, k=cv_k, robust=cv_robust)
    amp = max(float(np.max(np.abs(b))), 1e-300)
    b_scaled = b / amp
    grid = np.logspace(-7, 0, 57)
    scores = np.array([_hat_trace_resid(A, M, b_scaled, lm) for lm in grid])
    ok = np.isfinite(scores)
    if not ok.any():
        return 1e-7, dict(method='gcv', status='all_failed')
    i = int(np.argmin(np.where(ok, scores, np.inf)))
    if 0 < i < len(grid) - 1:
        a, c = np.log(grid[i-1]), np.log(grid[i+1])
        obj = lambda lx: _hat_trace_resid(A, M, b_scaled, np.exp(lx))
        try:
            r = minimize_scalar(obj, bounds=(a, c), method='bounded',
                                options=dict(xatol=1e-5))
            if r.success and np.isfinite(r.fun):
                return float(np.exp(r.x)), dict(method='gcv', status='refined',
                                                coarse=float(grid[i]), score=float(r.fun))
        except Exception:
            pass
    return float(grid[i]), dict(method='gcv', status='coarse',
                                score=float(scores[i]))


def _curve_from_solution(system, x, mode='pyDRTtools', curve_size=None):
    """系数向量 → γ(logτ) 曲线 + Rp。

    `drt_gaussian` 与 `drt_persistence` 共用这一处映射：MC 重采样要重解
    50 次系数，如果各自写一遍 exp(-(εΔ)²) 的映射，两处口径迟早漂移，
    峰位对不上就成了「持久性低」的假象。
    """
    offset, m = system['offset'], system['m']
    coefficients = np.asarray(x, float)[offset:]
    log_c, eps = system['log_c'], system['epsilon']
    if curve_size is None:
        curve_size = 10 * m if mode == 'pyDRTtools' else 4 * m + 1
    if mode == 'pyDRTtools':
        lo, hi = log_c[0] - 0.5 * np.log(10), log_c[-1] + 0.5 * np.log(10)
    else:
        lo, hi = log_c[0], log_c[-1]
    lg = np.linspace(lo, hi, curve_size)
    if system['basis'] == 'pwl':
        a = np.r_[log_c[0] - (log_c[1] - log_c[0]), log_c[:-1]]
        b = np.r_[log_c[1:], log_c[-1] + (log_c[-1] - log_c[-2])]
        gamma = _hat_basis(lg, log_c) @ coefficients
        rp = float(np.sum(coefficients * 0.5 * (b - a)))
    else:
        gamma = np.exp(-((eps * (lg[:, None] - log_c[None, :])) ** 2)) @ coefficients
        rp = float(np.sum(coefficients) * np.sqrt(np.pi) / eps)
    return lg, gamma, rp, coefficients


def _peak_positions(lg, gamma, rel_prom=0.03):
    """γ(logτ) 上的峰位（只给位置/高度/prominence，不算区间与 R）。

    阈值与 `analyze_peaks` 同口径：prominence ≥ rel_prom × max(γ)。
    """
    g = np.asarray(gamma, float)
    if not len(g) or not np.isfinite(g).any():
        return []
    gmax = float(np.max(g))
    if not (gmax > 0):
        return []
    idx, props = find_peaks(g, prominence=rel_prom * gmax)
    dlg = float(lg[1] - lg[0]) if len(lg) > 1 else 0.0
    out = []
    for k, i in enumerate(idx):
        i = int(i)
        # 亚网格细化：γ 网格是离散的（pyDRTtools 模式约 0.1 dec 一格），
        # 不做抛物线插值的话同一峰在所有重采样里都落在同一格，τ 的
        # 2.5–97.5% 区间会退化成零宽度——看起来像「极稳」，实际是分辨率。
        delta = 0.0
        if 0 < i < len(g) - 1:
            y0, y1, y2 = float(g[i-1]), float(g[i]), float(g[i+1])
            den = y0 - 2.0*y1 + y2
            if den < 0:                       # 凹峰才插值
                delta = float(np.clip(0.5*(y0 - y2)/den, -0.5, 0.5))
        lgt = float(lg[i]) + delta*dlg
        out.append(dict(i=i, delta=delta, log10_tau=float(lgt/np.log(10)),
                        tau=float(np.exp(lgt)), height=float(g[i]),
                        prominence=float(props['prominences'][k])))
    return out


def _match_peaks(nominal, replica_peaks, delta_dex):
    """名义峰 ↔ 重采样峰的一对一匹配（按距离全局贪心，避免顺序偏差）。

    原来只在最后用 `used` 数「多出来的峰」，内层找最近峰时并没有排除已用
    的重采样峰：两个相邻名义峰会同时命中同一个重采样峰，持久性被高估。
    这里先把所有 |Δlog10 τ|≤delta_dex 的候选对按距离排序，再逐一分配，
    保证一个重采样峰最多命中一个名义峰。
    """
    pairs = []
    for j, nom in enumerate(nominal):
        for m, p in enumerate(replica_peaks):
            d = abs(float(p['log10_tau']) - float(nom['log10_tau']))
            if d <= delta_dex:
                pairs.append((d, j, m))
    pairs.sort()
    hits = [None] * len(nominal)
    used = set()
    for _, j, m in pairs:
        if hits[j] is not None or m in used:
            continue
        hits[j] = replica_peaks[m]
        used.add(m)
    return hits, used


def _relative_noise(f, Z, res, noise='auto', noise_rel=None):
    """标定重采样用的相对模量噪声 k（σ_i = k·|Z_i|）。

    三种来源，返回值里必须带 source，否则「92% 重现率」以后没人能复现：
      · 数值      —— 调用方直接给 k（noise='manual' 或 noise_rel 非空）
      · 'kk'      —— Lin-KK 残差（模型无关，首选）
      · 'auto'    —— KK 可用就用 KK；不可用退回本次 DRT 的残差
                     （模型相关，会把噪声估小，须在结果里标明）
    """
    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    if noise_rel is not None:
        return float(noise_rel), 'manual', ''
    if str(noise).lower() in ('kk', 'auto'):
        try:
            import bm_kk
            g = bm_kk.lin_kk(f, Z)
            err = np.asarray(g['res_re'], float) + 1j*np.asarray(g['res_im'], float)
            # lin_kk() 内部已按 zabs=max(|Z|,EPS) 归一：res_re/res_im 是
            # (Z-Z_fit)/|Z|，无量纲。这里得到的 RMS 就是相对噪声 k，
            # 不能再除一次 |Z|，否则会把 1% 噪声压成欧姆量级的极小值。
            k = float(np.sqrt(np.mean(np.abs(err) ** 2)))
            if np.isfinite(k) and k > 0:
                return k, 'kk', f"Lin-KK M={g.get('M')} 相对残差 RMS"
        except Exception as e:                      # noqa: BLE001
            if str(noise).lower() == 'kk':
                raise
            note = f'KK 不可用（{type(e).__name__}），退回 DRT 残差'
    else:
        note = ''
    k = float(res.get('relative_rmse') or 0.0)
    if not (np.isfinite(k) and k > 0):
        k = 1e-3
    return k, 'drt_residual', (note + '；模型相关，噪声被低估' if note else
                               '模型相关，噪声被低估')


def drt_persistence(f, Z, n_mc=50, noise='auto', noise_rel=None,
                    delta_dex=0.15, seed=0, lam=1e-3,
                    mode='pyDRTtools', lambda_method='manual',
                    derivative_order=1, shape_coeff=0.5, include_L=False,
                    fast_dec=2, slow_dec=1, basis='gaussian',
                    rel_prom=0.03, curve_size=None, return_replicas=False):
    """MC 峰持久性：给定噪声模型下，每个 DRT 峰在重采样中的重现率。

    做法（与 ADAPT-ECM 的 `monte_carlo_persistence` 同思路，口径自定）：
      1. 名义解：按 `lambda_method` 选一次 λ，之后**所有重采样固定这个 λ**。
         不固定就会变成「λ 选择 + 噪声」两件事混在一起，重现率没有意义。
      2. 噪声：默认取 Lin-KK 相对残差（模型无关），不可用才退回 DRT 残差。
         逐点 σ_i = k·|Z_i|/√2 加在实部与虚部上，使模量扰动的量级为 k·|Z_i|。
      3. 每个重采样重解一次（A、M、λ 都不变，只换 b，所以是一次 NNLS）。
      4. 匹配：重采样峰与名义峰的 |Δlog10 τ| ≤ delta_dex 记一次命中；
         未命中任何名义峰的重采样峰计为「多出来的峰」。

    返回的 `persistence` 是**条件概率**：只在上述噪声假设下成立，不能当
    「该峰物理存在」的证据。`noise_model` 与 `noise_rel` 必须随结果落盘。

    复杂度：一次 NNLS 约几毫秒（n≈60），50 次重采样约 0.2–1 s/谱。
    """
    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    n_mc = int(max(1, min(int(n_mc), 2000)))
    delta_dex = float(max(1e-3, delta_dex))

    system = build_system(f, Z, mode=mode, shape_coeff=shape_coeff,
                          derivative_order=derivative_order,
                          include_L=include_L, fast_dec=fast_dec,
                          slow_dec=slow_dec, basis=basis)
    A, M, b = system['A'], system['M'], system['b']
    chosen, sel = select_lambda(system, lambda_method, lam)
    amp = max(float(np.max(np.abs(b))), 1e-300)
    H = A.T @ A + chosen * M
    x0 = _solve_nn(H, A.T @ (b / amp)) * amp
    lg, g0, rp, _ = _curve_from_solution(system, x0, mode, curve_size)
    nominal = _peak_positions(lg, g0, rel_prom)
    rel_rmse = float(np.linalg.norm(A @ x0 - b) / np.linalg.norm(b))

    k, noise_src, noise_note = _relative_noise(system['f'], system['Z'],
                                               dict(relative_rmse=rel_rmse),
                                               noise=noise, noise_rel=noise_rel)
    zs = system['Z']
    sigma = k * np.abs(zs) / np.sqrt(2.0)
    rng = np.random.default_rng(int(seed))

    n_hit = np.zeros(len(nominal), int)
    tau_hits = [[] for _ in nominal]
    counts = []
    spurious = []
    n_ok = n_fail = 0
    replicas = []
    for _ in range(n_mc):
        zk = zs + sigma * (rng.standard_normal(zs.size)
                           + 1j*rng.standard_normal(zs.size))
        bk = np.concatenate([zk.real, zk.imag])
        try:
            xk = _solve_nn(H, A.T @ (bk / amp)) * amp
            _, gk, _, _ = _curve_from_solution(system, xk, mode, curve_size)
        except Exception:                           # noqa: BLE001
            n_fail += 1
            continue
        pk = _peak_positions(lg, gk, rel_prom)
        n_ok += 1
        counts.append(len(pk))
        hits, used = _match_peaks(nominal, pk, delta_dex)
        for j, p_ in enumerate(hits):
            if p_ is not None:
                n_hit[j] += 1
                tau_hits[j].append(p_['log10_tau'])
        spurious.append(len(pk) - len(used))
        if return_replicas:
            replicas.append([p_['log10_tau'] for p_ in pk])

    peaks = []
    for j, nom in enumerate(nominal):
        frac = float(n_hit[j] / n_ok) if n_ok else float('nan')
        if tau_hits[j]:
            lo, hi = np.percentile(np.asarray(tau_hits[j], float), [2.5, 97.5])
            tau_lo, tau_hi = float(10.0**lo), float(10.0**hi)
        else:
            tau_lo = tau_hi = float('nan')
        # 分档只是描述重现性，不是物理判据；阈值固定写在文档里，避免各处自造
        label = ('高' if frac >= 0.90 else '中' if frac >= 0.60 else '低')
        peaks.append(dict(index=len(peaks) + 1, tau=nom['tau'],
                          f=1.0 / (2*np.pi*nom['tau']),
                          log10_tau=nom['log10_tau'],
                          height=nom['height'], prominence=nom['prominence'],
                          persistence=frac, label=label,
                          n_hit=int(n_hit[j]),
                          tau_lo=tau_lo, tau_hi=tau_hi))

    cnt = np.asarray(counts, int) if counts else np.array([0])
    return dict(peaks=peaks, n_nominal=len(nominal),
                n_mc=n_mc, n_ok=int(n_ok), n_fail=int(n_fail),
                noise_model=noise_src, noise_rel=float(k),
                noise_note=noise_note, delta_dex=delta_dex,
                lambda_=float(chosen), lambda_method=str(lambda_method),
                lambda_selection=sel, rel_rmse=rel_rmse, rp=rp,
                peak_count_median=float(np.median(cnt)),
                peak_count_p05=float(np.percentile(cnt, 5)),
                peak_count_p95=float(np.percentile(cnt, 95)),
                spurious_mean=(float(np.mean(spurious)) if spurious else 0.0),
                replicas=replicas if return_replicas else None,
                mode=str(mode), basis=str(system['basis']),
                derivative_order=int(derivative_order),
                include_L=bool(include_L), rel_prom=float(rel_prom))


def drt_gaussian(f, Z, mode='pyDRTtools', lam=1e-3,
                 lambda_method='manual', derivative_order=1,
                 shape_coeff=0.5, include_L=False,
                 fast_dec=2, slow_dec=1,
                 curve_size=None, cv_k=3, cv_robust=False,
                 basis='gaussian'):
    """返回与 DRTtools-Lite.fit() 同字段的车曲线结果。

    basis='gaussian'（默认）/ 'pwl'：对应 DRTtools 的两个 basis_type。
    """
    system = build_system(f, Z, mode=mode, shape_coeff=shape_coeff,
                          derivative_order=derivative_order,
                          include_L=include_L, fast_dec=fast_dec,
                          slow_dec=slow_dec, basis=basis)
    A, M, b = system['A'], system['M'], system['b']
    chosen, sel = select_lambda(system, lambda_method, lam,
                                cv_k=cv_k, cv_robust=cv_robust)
    amp = max(float(np.max(np.abs(b))), 1e-300)
    H = A.T @ A + chosen * M
    g = A.T @ (b / amp)
    y = _solve_nn(H, g)
    x = y * amp
    offset, m = system['offset'], system['m']
    rs = float(x[0])
    L = float(x[1]) if include_L else 0.0
    fitted = A @ x
    resid = fitted - b
    rmse = float(np.sqrt(np.mean(resid ** 2)))
    relative = float(np.linalg.norm(resid) / np.linalg.norm(b))

    lg, gamma, rp, coefficients = _curve_from_solution(system, x, mode, curve_size)
    tau = np.exp(lg)
    return dict(tau=tau, gamma=gamma, coefficients=coefficients,
                solution=x, rs=rs, inductance=L, rp=rp, rmse=rmse,
                relative_rmse=relative, lambda_=chosen,
                lambda_selection=sel, epsilon=system['epsilon'],
                centers=np.exp(system['log_c']),
                log_centers=system['log_c'], mode=mode, basis=system['basis'],
                derivative_order=derivative_order,
                f=system['f'], Z=system['Z'], fitted=fitted,
                warnings=[])


def analyze_peaks(f, Z, lam=1e-3, mode='pyDRTtools',
                  lambda_method='manual', derivative_order=1,
                  shape_coeff=0.5, include_L=False,
                  fast_dec=2, slow_dec=1,
                  rel_prom=0.03, edge_dex=0.35,
                  sens_factors=(0.5, 2.0), cv_k=3, cv_robust=False,
                  basis='gaussian'):
    """DRT 逐峰分析：峰位 / 积分电阻 / λ 敏感性 / 窗口边缘 / 是否为内部峰。

    判据口径（对齐截图软件的峰表）：
    - 检峰：γ(logτ) 上找局部极大，prominence ≥ rel_prom × max(γ)，默认 3%。
    - 积分电阻：峰左右谷底之间对 lnτ 梯形积分（≈该峰对 Rp 的贡献）。
    - λ 敏感性：用 λ/2 与 2λ 重算，取最近峰；位置漂移 > 0.1 dec 或
      峰高变化 > 20% 记"敏感"，重算后无峰记"未分辨"，否则"较稳定"。
    - 窗口边缘：峰位距 RBF 中心网格端点 < edge_dex（默认 0.35 dec），
      或超出数据物理频窗 [1/(2πfmax), 1/(2πfmin)]。
    - 支持的内部峰：非边缘 + λ 较稳定 + 积分电阻 ≥ 10% Rp
      + prominence ≥ 10% 最大 prominence。

    f 列按物理频率 1/(2πτ) 给出（与 τ=1/(2πf) 网格的软件一致）。
    """
    common = dict(mode=mode, lambda_method=lambda_method,
                  derivative_order=derivative_order,
                  shape_coeff=shape_coeff, include_L=include_L,
                  fast_dec=fast_dec, slow_dec=slow_dec,
                  cv_k=cv_k, cv_robust=cv_robust, basis=basis)
    res = drt_gaussian(f, Z, lam=lam, **common)
    lam_used = float(res['lambda_'])
    lg = np.log(res['tau'])
    g = np.asarray(res['gamma'], float)
    prom_thr = rel_prom * float(np.max(g))
    idx, props = find_peaks(g, prominence=prom_thr)

    # λ 扰动下的解（只算两次，供所有峰共用）
    variants = []
    # 扰动必须固定 manual λ：若沿用 cv1se/gcv 会重新选 λ，扰动就失去意义
    vcommon = dict(common, lambda_method='manual')
    for fac in sens_factors:
        try:
            rv = drt_gaussian(f, Z, lam=lam_used * fac, **vcommon)
            variants.append((fac, np.log(rv['tau']),
                             np.asarray(rv['gamma'], float)))
        except Exception:
            continue

    centers = np.asarray(res['centers'], float)
    c_lo, c_hi = float(np.min(centers)), float(np.max(centers))
    fv = np.asarray(res['f'], float)
    p_lo = 1.0 / (2 * np.pi * float(np.max(fv)))
    p_hi = 1.0 / (2 * np.pi * float(np.min(fv)))
    rp = float(res['rp'])
    max_prom = (float(np.max(props['prominences'])) if len(idx) else 0.0)

    peaks = []
    for k, i in enumerate(idx):
        i = int(i)
        # 谷底区间：向两侧走到局部最小，但不越过与相邻峰的中点
        a_floor = 0 if k == 0 else (int(idx[k - 1]) + i) // 2
        b_floor = len(g) - 1 if k == len(idx) - 1 else (i + int(idx[k + 1])) // 2
        a, b = i, i
        while a > a_floor and g[a - 1] <= g[a]:
            a -= 1
        while b < b_floor and g[b + 1] <= g[b]:
            b += 1
        r_pk = float(np.trapezoid(g[a:b + 1], lg[a:b + 1]))
        tau = float(res['tau'][i])
        height = float(g[i])

        # λ 敏感性
        worst_dex, worst_dh, missing = 0.0, 0.0, False
        for _fac, lgv, gv in variants:
            if len(gv) == 0:
                missing = True
                continue
            j = int(np.argmin(np.abs(lgv - lg[i])))
            worst_dex = max(worst_dex, abs(float(lgv[j]) - lg[i]) / np.log(10))
            worst_dh = max(worst_dh, abs(float(gv[j]) - height) / max(height, 1e-12))
        if missing or worst_dex > 0.1 or worst_dh > 0.20:
            sens = '敏感'
        else:
            sens = '较稳定'

        edge = bool(
            np.log10(tau / c_lo) < edge_dex or
            np.log10(c_hi / tau) < edge_dex or
            tau < p_lo or tau > p_hi
        )
        prom = float(props['prominences'][k])
        supported = bool(not edge and sens == '较稳定' and
                         rp > 0 and r_pk >= 0.10 * rp and
                         max_prom > 0 and prom >= 0.10 * max_prom)
        peaks.append(dict(
            index=len(peaks) + 1, tau=tau,
            f=1.0 / (2 * np.pi * tau),
            resistance=r_pk, frac_rp=(r_pk / rp if rp > 0 else 0.0),
            height=height, prominence=prom,
            lambda_sensitivity=sens,
            sensitivity_detail=f'{worst_dex:.2f}dex/{worst_dh:.0%}',
            window_edge=edge, supported=supported,
            basin_lo=float(np.exp(lg[a])), basin_hi=float(np.exp(lg[b])),
        ))

    return dict(
        peaks=peaks, n_supported=sum(p['supported'] for p in peaks),
        rp=rp, rs=float(res['rs']),
        inductance=float(res['inductance']),
        rmse=float(res['rmse']), relative_rmse=float(res['relative_rmse']),
        lambda_=lam_used, lambda_method=str(lambda_method),
        lambda_selection=res.get('lambda_selection', {}),
        mode=str(mode), derivative_order=int(derivative_order),
        window_tau=[p_lo, p_hi], center_tau=[c_lo, c_hi],
    )


def _selftest():
    rng = np.random.default_rng(0)
    f = np.logspace(-1, 4, 61)
    w = 2 * np.pi * f
    Rs, R, tau = 10.0, 25.0, 0.01
    Z = Rs + R / (1 + 1j * w * tau) * (1 + 1e-3 * rng.standard_normal(len(f)))
    r = drt_gaussian(f, Z, mode='pyDRTtools', lam=1e-3)
    print(f'selftest: Rs={r["rs"]:.2f} (true {Rs}), Rp={r["rp"]:.2f} (true {R}), '
          f'γmax τ={r["tau"][np.argmax(r["gamma"])]:.4g} (true {tau:.4g}), '
          f'rel_rmse={r["relative_rmse"]:.3%}')


if __name__ == '__main__':
    _selftest()
