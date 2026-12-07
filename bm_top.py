# -*- coding: utf-8 -*-
"""嵌套并联电路拓扑（M1 正演 + `fit_top()` 独立采样路径）。

**本模块不改 `bm_core.py` / `bm_ad.py` 的任何生产逻辑**，也不经
`bm_families/` 注册表——架构冻结未解除期间，`fit_top()` 是一条**并行的
独立采样路径**，只服务 M3 合成标定。M2「接注册表」因此记为**绕过**，
不是完成；`topology=voigt` 的生产行为逐位不变。

拓扑（两层，Shahri et al. 2024 Table 1 circuit 1/4 的推广）
-----------------------------------------------------------
    Z = Rs + [ Y1 + 1/(R1 + [ Y2 + 1/(R2 + Z_branch) ]^-1)^-1 ]^-1
    其中 Y_i = 1/Z_CPE(Q_i, n_i) 是 CPE 导纳

展开就是：

    Z_inner = R2 + Z_branch
    Z_par2  = 1 / (1/Z_CPE2 + 1/Z_inner)
    Z_mid   = R1 + Z_par2
    Z       = Rs + 1 / (1/Z_CPE1 + 1/Z_mid)

感抗支路有两种接法（**两者不等价，必须分开建模**）
-------------------------------------------------
    branch="parallel"：R_ad ∥ L_ad，Z = R·jωτ/(1+jωτ)，τ = L/R
        ω→0 → 0（短路）；ω→∞ → R_ad
        = Shahri 2024 circuit 2/3，也是 `bm_ad.z_ad`
    branch="series"  ：R_L + L 串联，Z = R_L + jωL
        ω→0 → R_L（有限电阻）；ω→∞ → ∞（开路）
        = Triviño-Peláez et al. 2026（Electrochim. Acta）的感抗支路

**这是本项目与立项书 v1.2 §2.2 的一处修正**：立项书只写了 R∥L；文献 #3 用的是
R+L 串联。两者低频极限不同，合成标定与可辨识性必须分别验证。

容性支路（``branch="capacitive"``，2026-11-12 新增，**仅研究接口**）
----------------------------------------------------------------------
    Z_branch = Z_CPE(Q_b, n_b)     （纯 CPE，不是 R∥CPE）

串联电阻由网络已有的 ``R2``（L=2）或 ``R1``（L=1）承担，所以支路本身只多
**2 个参数**。用途：`测试数据/` 的涂层 ``R1-[P2,R3-[P4,R5-P6]]``（L=2）与
钝化 ``[P1,P2-R3]-R4``（L=1）最内层都是 ``R + CPE``（**容性**），两条感性
支路都表示不了；骨架本身已对到 1e-15，缺的只是元件类型。

**默认仍是 `parallel`**；`bm_select.py` 的 `BRANCHES` 不含这一档，跨族选择、
门禁、§13/§14 验收线一律不变。本档全标 `exploratory`，不接 `bmdrt.py`。

物理校准（文献 #3）
-------------------
低频感抗环来自**吸附中间体表面覆盖度的有限时间弛豫与活性位再生**，
中频容性来自吸附中间体的形成/积累；二者都是界面动力学，**不需要扩散/传质**。
所以本拓扑里的感抗支路只该用 R、L（或 τ）两个参数，不引入 Warburg。

渐近极限（推导见 `_selftest`，数值核对见 `NESTED_TOPOLOGY_PROJECT.md` §2.3）
--------------------------------------------------------------------------
    branch="parallel"   ：ω→∞ → Rs；  ω→0 → Rs + R1 + R2
    branch="series"     ：ω→∞ → Rs；  ω→0 → Rs + R1 + R2 + R_L
    branch="capacitive"：ω→∞ → Rs；  ω→0 → ∞（最内层 CPE 阻断直流）

高频端三者都趋于 Rs（CPE 短路）；低频端的差别全部来自支路本身。
容性支路的低频发散不是数值问题：涂层/钝化真值谱的低频端本来就由最内层
电容堵住，把 `R + CPE` 写成 `R∥L` 会在低频符号与极限上同时错。

CPE 参数化（避免直接采 Y）
--------------------------
`Y` 的量级跨 8 个数量级且量纲依赖 `n`。本模块改用**窗口内幅值**：

    Q ≡ |Z_CPE(ω_ref)| = 1/(Y·ω_ref^n)     ⇒  Z_CPE(ω) = Q·(ω_ref/ω)^n·e^(-j·nπ/2)

`ω_ref = 2π√(f_min·f_max)`（与扩散项同一参考频率）。这样 `Q` 与 `zmax` 同尺度，
先验可以直接写 `LogNormal(log(zmax), 2)`。

噪声接口（M3.5）
----------------
`fit_top(..., sigma=...)` 三种形态，校验在建模**之前**完成（`_check_sigma`）：

| 输入 | 含义 |
|---|---|
| `None` | 自由估计噪声（采 `s_re`/`s_im`，受 `sigma_floor` 约束） |
| `(σ_re, σ_im)` 标量对 | 实虚各自固定标量噪声（A/B 组口径） |
| `(2, n_freq)` 数组 | 实虚各自**逐频点**噪声（`rel-perpoint-2pct` 条件） |

`(n_freq,)` 单数组**不接受**（与标量对混淆，见 `_check_sigma`）；`sigma` 与
`sigma_floor` 互斥。标量与逐点共用同一段代码，标量路径的数值逐位未变
（自检 [12]、`evidence/nested_topology/m3_regress_scalar.py`）。

自检：`python bm_top.py`
"""

from __future__ import annotations

import warnings

import numpy as np

# 采样构造点钩子：与 bm_core 同一中立层，默认 no-op；捕获实现由调用方显式 install。
import sampling_hook as HOOK

try:                                   # 扩散元件是可选层，缺了不影响基础模型
    import bm_diff as DF
except Exception:                      # pragma: no cover
    DF = None

# 拓扑描述 → 正向模型（numpy/jax 双后端）。nested / adr 现在都是它的两个实例，
# 不再各写一份正演：以前加一个拓扑要在 sampled_keys / z_* / j_z_* / 先验表 /
# 似然 / fit_* 六处同步改，已经出现过「图画成 R+L、模型其实是 R∥L」的不同步。
import bm_topo as TOPO

try:                                   # jax 只在前向计算时需要
    import jax
    import jax.numpy as jnp

    jax.config.update("jax_enable_x64", True)
except Exception:                      # pragma: no cover
    jax, jnp = None, None


# --------------------------------------------------------------------------
# 元件
# --------------------------------------------------------------------------

def omega_ref(f) -> float:
    """窗口几何中心角频率 `2π√(f_min·f_max)`。"""
    f = np.asarray(f, float)
    return float(2.0 * np.pi * np.sqrt(f.min() * f.max()))


def z_cpe(f, Q, n, f_ref=None):
    """CPE，用**窗口内幅值** Q = |Z(ω_ref)| 参数化。

    `Z = 1/(Y (jω)^n)`，令 `Q = 1/(Y ω_ref^n)` 得
    `Z = Q·(ω_ref/ω)^n·exp(-j nπ/2)`。
    """
    f = np.asarray(f, float)
    w_ref = 2.0 * np.pi * (f_ref if f_ref is not None else np.sqrt(f.min() * f.max()))
    w = 2.0 * np.pi * f
    return Q * (w_ref / w) ** n * np.exp(-1j * n * np.pi / 2.0)


def j_z_cpe(omega, Q, n, w_ref):
    """jax 版 CPE（omega、w_ref 都是角频率）。"""
    return Q * (w_ref / omega) ** n * jnp.exp(-1j * n * jnp.pi / 2.0)


def z_rl_parallel(f, R, tau):
    """R∥L：`Z = R·jωτ/(1+jωτ)`。ω→0 → 0；ω→∞ → R。"""
    x = 2.0 * np.pi * np.asarray(f, float) * tau
    return R * (1j * x) / (1.0 + 1j * x)


def j_z_rl_parallel(omega, R, tau):
    x = omega * tau
    return R * (1j * x) / (1.0 + 1j * x)


def z_rl_series(f, R, L):
    """R+L 串联：`Z = R + jωL`。ω→0 → R；ω→∞ → ∞。"""
    return R + 1j * 2.0 * np.pi * np.asarray(f, float) * L


def j_z_rl_series(omega, R, L):
    return R + 1j * omega * L


def z_resistor(f, R):
    """纯电阻：`Z = R`（与频率无关）。用于 adr 拓扑的电荷转移并联支路 Rct。"""
    return np.full(np.asarray(f, float).shape, float(R), dtype=float)


# --------------------------------------------------------------------------
# 扩散项（Warburg）——2026-11-20 三族接入，默认 None 逐位不变
# --------------------------------------------------------------------------
# 参数键与 `bm_core.model_z` 对齐，便于同一套 median 重建：
#   Ws  → `Aw`（半无限，Ω·s^-1/2）
#   Wo  → `Rwo` + `tauD`（开路 coth）
#   Wshort → `Rws` + `tauD`（短路 tanh）
def _diffusion_np(f, p: dict, diffusion: str | None, f_ref: float | None = None):
    """numpy 版扩散阻抗；`diffusion=None` 返回 0.0（默认路径逐位不变）。"""
    if diffusion is None:
        return 0.0
    if DF is None:                       # pragma: no cover
        raise ImportError("需要扩散项但 bm_diff 不可用")
    if diffusion in ("Winf", "Ws"):
        return DF.z_winf(f, float(p["Aw"]))
    if diffusion == "Wo":
        return DF.z_wopen(f, float(p["Rwo"]), float(p["tauD"]))
    if diffusion == "Wshort":
        return DF.z_wshort(f, float(p["Rws"]), float(p["tauD"]))
    raise ValueError(f"未知 diffusion={diffusion!r}（可用 Winf/Wo/Wshort）")


def _diffusion_jax(omega, p: dict, diffusion: str | None):
    """jax 版扩散阻抗；`diffusion=None` 返回 0.0（默认路径逐位不变）。"""
    if diffusion is None:
        return 0.0
    if DF is None:                       # pragma: no cover
        raise ImportError("需要扩散项但 bm_diff 不可用")
    if diffusion in ("Winf", "Ws"):
        return DF.j_z_winf(omega, p["Aw"])
    if diffusion == "Wo":
        return DF.j_z_wopen(omega, p["Rwo"], p["tauD"])
    if diffusion == "Wshort":
        return DF.j_z_wshort(omega, p["Rws"], p["tauD"])
    raise ValueError(f"未知 diffusion={diffusion!r}（可用 Winf/Wo/Wshort）")


#: 三种扩散接法各自要采样的键（与 `bm_core.model_z` 的键名一致）。
#: "Ws" 是 "Winf" 的旧名别名（历史上内核用 Ws 指半无限，与拓扑层
#: impedance 的 Ws=透射冲突，2026-12 起统一叫 Winf）。
DIFFUSION_KEYS = {"Winf": ("Aw",), "Wo": ("Rwo", "tauD"),
                  "Wshort": ("Rws", "tauD"), "Ws": ("Aw",)}


# --------------------------------------------------------------------------
# 拓扑
# --------------------------------------------------------------------------

# 完整元数据表（含派生量与两种支路），**不是**采样清单；
# 采样参数请用 sampled_keys(branch, layers)。
ALL_PARAM_KEYS = ("Rs", "R1", "R2", "Q1", "n1", "Q2", "n2",
                  "R_ad", "tau_ad", "R_L", "tau_L", "L_ad", "Q_b", "n_b")

#: 正演允许的支路。`bm_select.py` / `bm_top_gen.py` 各有自己的两支路常量，
#: 加入容性档**不会**改变跨族候选池或合成标定矩阵（回归红线）。
VALID_BRANCHES = ("parallel", "series", "capacitive")
PARAM_KEYS = ALL_PARAM_KEYS          # 向后兼容别名


def sampled_keys(branch: str = "parallel", layers: int = 2,
                 diffusion: str | None = None,
                 include_L: bool = False) -> tuple:
    """当前拓扑**真正需要采样**的参数。

    - `layers=1` 没有第二个并联节点 → 不采 `R2` / `Q2` / `n2`；
    - `branch="parallel"` 不采 `R_L` / `tau_L`，反之不采 `R_ad` / `tau_ad`；
    - `L_ad` 永远是派生量（`R_L·tau_L`），不采样。
    - `diffusion`（2026-11-20）：`Winf`→`Aw`；`Wo`→`Rwo,tauD`；`Wshort`→`Rws,tauD`。
      `Ws` 是 `Winf` 的旧名别名。None（默认）不采任何扩散键，与改动前逐位一致。
    - `include_L`（2026-11-20）：True 时追加顶层串联 `L`；False（默认）不采，
      与改动前逐位一致。

    给未使用的参数也建先验，会引入纯由先验决定的无效维度，NUTS 会在那里空转。
    """
    if branch not in VALID_BRANCHES:
        raise ValueError(f"branch 只能是 {VALID_BRANCHES}，收到 {branch!r}")
    if layers not in (1, 2):
        raise ValueError(f"layers 只能是 1/2，收到 {layers!r}")
    if diffusion is not None and diffusion not in DIFFUSION_KEYS:
        raise ValueError(f"diffusion 只能是 {sorted(DIFFUSION_KEYS)} 或 None，"
                         f"收到 {diffusion!r}")
    keys = ["Rs", "R1", "Q1", "n1"]
    if layers >= 2:
        keys += ["R2", "Q2", "n2"]
    if branch == "parallel":
        keys += ["R_ad", "tau_ad"]
    elif branch == "series":
        keys += ["R_L", "tau_L"]
    else:
        keys += ["Q_b", "n_b"]
    if diffusion is not None:
        keys += list(DIFFUSION_KEYS[diffusion])
    if include_L:
        keys += ["L"]
    return tuple(keys)


# --------------------------------------------------------------------------
# 拓扑 → spec（nested / adr 共用一套正演）
# --------------------------------------------------------------------------
# 语法见 bm_topo：'R + (Qw|(R + RL))' 即 `Rs + [CPE ∥ (R1 + R∥L)]`。
# 参数名按**文档顺序**显式给出，把 spec 的参数映射回本模块的键名
# （Rs/R1/Q1/n1…），所以先验表、似然表、上层门判据一行都不用改。
#
# 扩散命名有两套口径，这里是对接缝：
#   本模块  "Winf"   = 半无限（Aw）      bm_topo 元件 "W"   （旧名 "Ws"，别名保留）
#   本模块  "Wshort" = tanh 透射（Rws）  bm_topo 元件 "Ws"
#   本模块  "Wo"     = coth 阻挡         bm_topo 元件 "Wo"
_BRANCH_ELEM = {"parallel": " + RL", "series": " + R + L", "capacitive": " + Qw"}
_DIFF_ELEM = {None: "", "Winf": " + W", "Wo": " + Wo", "Wshort": " + Ws",
              "Ws": " + W"}
_BRANCH_KEYS = {"parallel": ("R_ad", "tau_ad"),
                "series": ("R_L", "L_ad"),
                "capacitive": ("Q_b", "n_b")}

_NESTED_SPEC: dict = {}
_ADR_SPEC: dict = {}


def _nested_model(branch, layers, diffusion, include_L):
    """nested 的编译模型（按拓扑缓存；校验与旧实现同口径）。"""
    if branch not in VALID_BRANCHES:
        raise ValueError(f"branch 只能是 {VALID_BRANCHES}，收到 {branch!r}")
    if layers not in (1, 2):
        raise ValueError(f"layers 只能是 1/2，收到 {layers!r}")
    if diffusion is not None and diffusion not in DIFFUSION_KEYS:
        raise ValueError(f"diffusion 只能是 {sorted(DIFFUSION_KEYS)} 或 None，"
                         f"收到 {diffusion!r}")
    key = (branch, layers, diffusion, include_L)
    m = _NESTED_SPEC.get(key)
    if m is None:
        zb, zw = _BRANCH_ELEM[branch], _DIFF_ELEM[diffusion]
        if layers >= 2:
            spec = "R + (Qw|(R + (Qw|(R" + zb + zw + "))))"
            names = ["Rs", "Q1", "n1", "R1", "Q2", "n2", "R2"]
        else:
            spec = "R + (Qw|(R" + zb + zw + "))"
            names = ["Rs", "Q1", "n1", "R1"]
        names += list(_BRANCH_KEYS[branch])
        if diffusion is not None:
            names += list(DIFFUSION_KEYS[diffusion])
        if include_L:
            spec += " + L"
            names.append("L")
        m = TOPO.compile_spec(spec, names=tuple(names))
        _NESTED_SPEC[key] = m
    return m


def _adr_model(diffusion, include_L):
    """adr（单节点三支路 CPE ∥ Rct ∥ R∥L）的编译模型。"""
    if diffusion is not None and diffusion not in DIFFUSION_KEYS:
        raise ValueError(f"diffusion 只能是 {sorted(DIFFUSION_KEYS)} 或 None，"
                         f"收到 {diffusion!r}")
    key = (diffusion, include_L)
    m = _ADR_SPEC.get(key)
    if m is None:
        spec = "R + (Qw|(R" + _DIFF_ELEM[diffusion] + ")|RL)"
        names = ["Rs", "Q", "n", "Rct"]
        if diffusion is not None:
            names += list(DIFFUSION_KEYS[diffusion])
        names += ["R_ad", "tau_ad"]
        if include_L:
            spec += " + L"
            names.append("L")
        m = TOPO.compile_spec(spec, names=tuple(names))
        _ADR_SPEC[key] = m
    return m


def _omega_of(f, f_ref=None):
    """f(Hz) → (ω, ω_ref)，与 z_cpe 的 w_ref 口径一致。"""
    f = np.asarray(f, float)
    w = 2.0 * np.pi * f
    w_ref = 2.0 * np.pi * (f_ref if f_ref is not None
                           else np.sqrt(f.min() * f.max()))
    return w, w_ref


def _pval(p, k):
    """取一个参数；`L_ad` 是**派生量**，缺了就用 `R_L·τ_L` 现算。

    `_make_model` / `_loglik_chained` 各自手写过这一句派生，但正演本身不认
    `tau_L`；外部按 `sampled_keys` 造 p（series 支路给的是 `tau_L`）直接调
    `z_nested` 就会 KeyError。派生约定只该有一个落点，就是这里。
    """
    if k in p:
        return p[k]
    if k == "L_ad" and "tau_L" in p and "R_L" in p:
        return p["R_L"] * p["tau_L"]
    raise KeyError(k)


def z_nested(f, p: dict, f_ref: float | None = None,
             branch: str = "parallel", layers: int = 2,
             diffusion: str | None = None,
             include_L: bool = False):
    """嵌套并联阻抗。

    参数（dict）
    -----------
    Rs, R1, R2 : 串联电阻（Ω）
    Q1, n1     : 外层 CPE 的窗口幅值与指数
    Q2, n2     : 内层 CPE
    branch="parallel"：`R_ad`、`tau_ad`（τ = L_ad/R_ad）
    branch="series"  ：`R_L`、`L_ad`

    `diffusion`（2026-11-20，research 候选，**默认 None 逐位不变**）
        `'Winf'`（旧名 `'Ws'`）/`'Wo'`/`'Wshort'` 时在最内层并联节点内、与 `R2+Z_b`（layers=2）
        或 `R1+Z_b`（layers=1）**串联**——即 Randles 的 A 型接法
        `Cdl ∥ (Rct + Z_W)`，扩散阻抗与电荷转移电阻串在同一条支路上，
        电容跨接在串联组合外。参数键 `Aw` / `Rwo+tauD` / `Rws+tauD`。

    `include_L`（2026-11-20，**默认 False 逐位不变**）
        顶层串联 `jωL`（`p["L"]`），与 `bm_core.model_z` 的 voigt L **同一位置、
        同一先验**（`LogNormal(log 1e-6, 2)`）。放在 `Rs` 之后、并联网络之外：
        仪器/引线电感是串联伪影，不属于任何电化学支路。

    layers=1 时退化为 `Rs + 1/(1/CPE1 + 1/(R1 + Z_branch))`，用于 M3 的
    拓扑退化检查。
    """
    if branch not in VALID_BRANCHES:
        raise ValueError(f"branch 只能是 {VALID_BRANCHES}，收到 {branch!r}")
    if layers not in (1, 2):
        raise ValueError(f"layers 只能是 1/2，收到 {layers!r}")
    f = np.asarray(f, float)
    # 2026-12-02：正演交给 bm_topo 的拓扑编译器（nested / adr 共用一套）。
    # 旧显式实现在父提交里，数值等价由 workspace/_topo_check.py 逐点核过。
    m = _nested_model(branch, layers, diffusion, include_L)
    if include_L and "L" not in p:
        raise KeyError("include_L=True 但没有 L 参数（结构错配）")
    w, w_ref = _omega_of(f, f_ref)
    return m.z_np(w, {k: float(_pval(p, k)) for k in m.names}, w_ref=w_ref)


def j_z_nested(omega, p: dict, w_ref, branch: str = "parallel", layers: int = 2,
               diffusion: str | None = None, include_L: bool = False):
    """jax 版（omega、w_ref 为角频率）。"""
    if branch not in VALID_BRANCHES:
        raise ValueError(f"branch 只能是 {VALID_BRANCHES}，收到 {branch!r}")
    if layers not in (1, 2):
        raise ValueError(f"layers 只能是 1/2，收到 {layers!r}")
    m = _nested_model(branch, layers, diffusion, include_L)
    if include_L and "L" not in p:
        raise KeyError("include_L=True 但没有 L 参数（结构错配）")
    return m.z_jax(omega, {k: _pval(p, k) for k in m.names}, w_ref=w_ref)


# ---------------------------------------------------------------------------
# 吸附三支路并联拓扑（adr）：对标外部 adsorption_RQ 模型
# ---------------------------------------------------------------------------

ADR_KEYS = ("Rs", "Q", "n", "Rct", "R_ad", "tau_ad")


def adr_sampled_keys(diffusion: str | None = None,
                     include_L: bool = False) -> tuple:
    """adr 真正需要采样的参数；`diffusion`/`include_L` 追加对应键（默认不变）。"""
    if diffusion is not None and diffusion not in DIFFUSION_KEYS:
        raise ValueError(f"diffusion 只能是 {sorted(DIFFUSION_KEYS)} 或 None，"
                         f"收到 {diffusion!r}")
    keys = ADR_KEYS
    if diffusion is not None:
        keys = keys + DIFFUSION_KEYS[diffusion]
    if include_L:
        keys = keys + ("L",)
    return keys


def z_adr(f, p: dict, f_ref: float | None = None, diffusion: str | None = None,
          include_L: bool = False):
    """吸附弛豫三支路并联阻抗（**单节点三支路并联**）。

        Z = Rs + [ CPE ∥ Rct ∥ Z_ad ]
          CPE : Z = Q·(ω_ref/ω)^n·exp(-j nπ/2)    窗口幅值参数化（Ω）
          Rct : 电荷转移电阻（纯电阻并联支路）
          Z_ad: R_ad·jωτ_ad/(1+jωτ_ad)            R∥L 吸附电感

    对标外部 `Rs + [CPEdl∥Rct] ∥ (Rads+Lads)`（AZ31-12Li_5 上 Rwp≈8.5%）。
    差异：吸附支路用 R∥L（`z_rl_parallel` / `bm_ad.z_ad`），不是 R+L 串联——
    低频感抗回路在物理上对应 R∥L（§9.4.42：两者低频极限方向相反）。
    参数 6 个：`Rs, Q, n, Rct, R_ad, tau_ad`。

    `diffusion`（2026-11-20，research 候选，**默认 None 逐位不变**）
        Randles 的 A 型接法：Warburg 与 Rct **串联**成法拉第支路，再与 CPE、
        Z_ad 并联 —— `Z = Rs + [CPE ∥ (Rct + Z_W) ∥ Z_ad]`。

    `include_L`（2026-11-20，**默认 False 逐位不变**）
        顶层串联 `jωL`（`p["L"]`），位置与先验同 `z_nested` / `bm_core.model_z`。
    """
    f = np.asarray(f, float)
    m = _adr_model(diffusion, include_L)
    if include_L and "L" not in p:
        raise KeyError("include_L=True 但没有 L 参数（结构错配）")
    w, w_ref = _omega_of(f, f_ref)
    return m.z_np(w, {k: float(_pval(p, k)) for k in m.names}, w_ref=w_ref)


def j_z_adr(omega, p: dict, w_ref, diffusion: str | None = None,
            include_L: bool = False):
    """jax 版 z_adr（omega、w_ref 为角频率）。"""
    m = _adr_model(diffusion, include_L)
    if include_L and "L" not in p:
        raise KeyError("include_L=True 但没有 L 参数（结构错配）")
    return m.z_jax(omega, {k: _pval(p, k) for k in m.names}, w_ref=w_ref)


def param_spec():
    """参数名 → (含义, 单位, 先验建议)。M2/M3 直接用这张表，不在代码里散落。"""
    return {
        "Rs":   ("溶液/引线串联电阻", "Ω", "LogNormal(log(0.2·zmax), 1.0)"),
        "R1":   ("外层并联支路电阻", "Ω", "LogNormal(log(0.1·zmax), 2.0)"),
        "R2":   ("内层并联支路电阻", "Ω", "LogNormal(log(0.1·zmax), 2.0)"),
        "Q1":   ("外层 CPE 窗口幅值 |Z(ω_ref)|", "Ω", "LogNormal(log(zmax), 2.0)"),
        "n1":   ("外层 CPE 指数", "—", "Uniform(0.5, 1.0)"),
        "Q2":   ("内层 CPE 窗口幅值", "Ω", "LogNormal(log(zmax), 2.0)"),
        "n2":   ("内层 CPE 指数", "—", "Uniform(0.5, 1.0)"),
        "R_ad": ("吸附支路电阻（branch=parallel）", "Ω", "LogNormal(log(0.1·zmax), 2.0)"),
        "tau_ad": ("吸附支路弛豫时间", "s", "LogNormal(log(1/ω_ref), 2.0)"),
        "R_L":  ("感抗支路串联电阻（branch=series）", "Ω", "LogNormal(log(0.1·zmax), 2.0)"),
        "tau_L": ("感抗支路特征时间 L/R_L（branch=series）", "s", "LogNormal(log(1/ω_ref), 2.0)"),
        "L_ad": ("感抗支路电感 = R_L·tau_L（**派生量，不采样**）", "H", "—"),
        "L":    ("顶层串联电感（include_L=True 才采样；与 voigt 同一条先验）",
                 "H", "LogNormal(log(1e-6), 2.0)"),
        "Q_b":  ("容性最内层支路 CPE 的窗口幅值 |Z(ω_ref)|", "Ω", "LogNormal(log(zmax), 2.0)"),
        "n_b":  ("容性最内层支路 CPE 指数", "—", "Uniform(0.5, 1.0)"),
    }


# --------------------------------------------------------------------------
# 自检（M2：数值正确性）
# --------------------------------------------------------------------------

def _selftest():
    print("=" * 72)
    print("bm_top 自检（M1 元件 + M2 数值正确性）")
    print("=" * 72)
    ok = True
    f = np.logspace(-2, 5, 61)
    w_ref = omega_ref(f)

    base = dict(Rs=10.0, R1=55.0, R2=600.0, Q1=200.0, n1=0.75,
                Q2=900.0, n2=0.85, R_ad=3000.0, tau_ad=1.6,
                R_L=800.0, tau_L=1.625, L_ad=1300.0)

    # 1) CPE 窗口参数化：|Z(ω_ref)| 必须等于 Q
    for Q, n in ((200.0, 0.75), (5.0, 0.95), (1e4, 0.55)):
        zr = z_cpe(np.array([np.sqrt(f.min() * f.max())]), Q, n)
        e = abs(abs(zr[0]) - Q) / Q
        print(f"[1] |Z_CPE(ω_ref)| vs Q：Q={Q:g}, n={n} → rel err {e:.2e}")
        ok &= e < 1e-12

    # 2) 逐节点展开与 z_nested 一致（两种支路）
    for branch in ("parallel", "series"):
        p = dict(base)
        zc1 = z_cpe(f, p["Q1"], p["n1"])
        zc2 = z_cpe(f, p["Q2"], p["n2"])
        zb = (z_rl_parallel(f, p["R_ad"], p["tau_ad"]) if branch == "parallel"
              else z_rl_series(f, p["R_L"], p["L_ad"]))
        z_manual = (p["Rs"] + 1.0 / (1.0 / zc1
                    + 1.0 / (p["R1"] + 1.0 / (1.0 / zc2 + 1.0 / (p["R2"] + zb)))))
        z_mod = z_nested(f, p, branch=branch)
        e = float(np.max(np.abs(z_mod - z_manual)) / np.max(np.abs(z_manual)))
        print(f"[2] {branch:<8} 逐节点 vs z_nested：rel err {e:.2e}")
        ok &= e < 1e-12

    # 3) 渐近极限（超宽频率，避免窗口截断误判）
    for branch, lim0, lim_inf in (("parallel", base["Rs"] + base["R1"] + base["R2"],
                                   base["Rs"]),
                                  ("series", base["Rs"] + base["R1"] + base["R2"]
                                   + base["R_L"], base["Rs"])):
        fw = np.array([1e-12, 1e12])
        z = z_nested(fw, base, branch=branch)
        e0 = abs(z[0].real - lim0) / abs(lim0)
        einf = abs(z[1].real - lim_inf) / abs(lim_inf)
        print(f"[3] {branch:<8} ω→0 → {z[0].real:.3f}（理论 {lim0:g}，err {e0:.1e}）"
              f"；ω→∞ → {z[1].real:.4f}（理论 {lim_inf:g}，err {einf:.1e}）")
        ok &= e0 < 1e-6 and einf < 1e-6
        ok &= abs(z[0].imag) < 1e-6 * abs(lim0) and abs(z[1].imag) < 1e-3 * abs(lim_inf)

    # 4) 无源性：全域 min Re ≥ 0
    for branch in ("parallel", "series"):
        z = z_nested(f, base, branch=branch)
        r = float(np.min(z.real))
        print(f"[4] {branch:<8} 无源性 min Re = {r:.3f} Ω（须 ≥ 0）")
        ok &= r >= 0.0

    # 5) 退化：n=1 的 CPE 等价于纯电容（|Z| ∝ 1/f）
    p = dict(base); p["n1"] = 1.0; p["n2"] = 1.0
    z = z_nested(f, p, branch="parallel")
    zc = z_cpe(f, p["Q1"], 1.0)
    e = float(np.max(np.abs(zc / z_cpe(np.array([np.sqrt(f.min() * f.max())]),
                                       p["Q1"], 1.0) - (f.min() * f.max()) ** 0.5 / f)))
    print(f"[5] n=1 时 CPE ∝ 1/f：rel err {e:.2e}")
    ok &= e < 1e-12

    # 6) 退化：layers=1 与手写单层一致
    p = dict(base)
    zc1 = z_cpe(f, p["Q1"], p["n1"])
    zb = z_rl_parallel(f, p["R_ad"], p["tau_ad"])
    z1 = p["Rs"] + 1.0 / (1.0 / zc1 + 1.0 / (p["R1"] + zb))
    e = float(np.max(np.abs(z_nested(f, p, layers=1) - z1)) / np.max(np.abs(z1)))
    print(f"[6] layers=1 与手写单层一致：rel err {e:.2e}")
    ok &= e < 1e-12

    # 7) 边界稳定性：参数跨量级、频率跨 18 dec，不得出现 nan/inf
    bad = 0
    for Q in (1e-3, 1e6):
        for n in (0.5, 1.0):
            for R2 in (1e-3, 1e6):
                for tau in (1e-6, 1e4):
                    pp = dict(base); pp.update(Q1=Q, Q2=Q, n1=n, n2=n,
                                               R2=R2, tau_ad=tau)
                    z = z_nested(np.logspace(-9, 9, 41), pp, branch="parallel")
                    if not np.all(np.isfinite(z)):
                        bad += 1
    print(f"[7] 边界扫描（Q/n/R2/tau 极端值 × 18 dec）：非有限结果 {bad} 个")
    ok &= bad == 0

    # 8) jax 与 numpy 一致
    if jnp is not None:
        for branch in ("parallel", "series"):
            zj = np.asarray(j_z_nested(jnp.asarray(2 * np.pi * f), base,
                                       jnp.asarray(w_ref), branch=branch))
            zn = z_nested(f, base, branch=branch)
            e = float(np.max(np.abs(zj - zn)) / np.max(np.abs(zn)))
            print(f"[8] {branch:<8} jax vs numpy：rel err {e:.2e}")
            ok &= e < 1e-12
        z0 = complex(np.asarray(j_z_nested(jnp.asarray(0.0), base,
                                           jnp.asarray(w_ref))))
        print(f"     ω=0 → {z0}（应为 Rs+R1+R2，有限）")
        ok &= np.isfinite(z0)
    else:
        print("[8] jax 不可用，跳过")

    # 9) sampled_keys：四种组合与预期 tuple 完整相等（新增参数时不会漏断言）
    print("[9] sampled_keys 分支/层数矩阵（完整 tuple 比较）：")
    expect = {
        ("parallel", 1): ("Rs", "R1", "Q1", "n1", "R_ad", "tau_ad"),
        ("parallel", 2): ("Rs", "R1", "Q1", "n1", "R2", "Q2", "n2",
                          "R_ad", "tau_ad"),
        ("series", 1): ("Rs", "R1", "Q1", "n1", "R_L", "tau_L"),
        ("series", 2): ("Rs", "R1", "Q1", "n1", "R2", "Q2", "n2",
                        "R_L", "tau_L"),
    }
    for (br, ly), exp in expect.items():
        ks = sampled_keys(br, ly)
        good = (ks == exp)
        print(f"    {br:<8} layers={ly} → {ks}" + ("" if good else f"  ≠ {exp}"))
        ok &= good

    # 10) init_values 口径：物理 → 无约束 → 反变换必须可往返
    #     传错量级不会报错（见 fit_top docstring），所以这条要机器守
    try:
        from numpyro.distributions.transforms import biject_to

        e_max = 0.0
        zmax_t, wref_t = 1000.0, 1.0
        for branch in ("parallel", "series"):
            for layers in (1, 2):
                tab = _prior_table(zmax_t, wref_t, branch, layers)
                init = physical_to_unconstrained(base, zmax=zmax_t, w_ref=wref_t,
                                                 branch=branch, layers=layers,
                                                 sigma=(1.0, 1.0))
                for k, u in init.items():
                    back = float(np.asarray(biject_to(tab[k].support)(u)))
                    e_max = max(e_max, abs(back - base[k]) / max(abs(base[k]), 1e-30))
        print(f"[10] init_values 无约束往返（4 种拓扑）：max rel err {e_max:.2e}")
        ok &= e_max < 1e-12
    except ImportError as ex:          # 缺 numpyro 只跳过，不算失败
        print(f"[10] 无约束往返检查跳过（{type(ex).__name__}: {ex}）")
    except Exception as ex:            # 自己的转换写错了 → 必须失败，不能静默跳过
        print(f"[10] 无约束往返检查**失败**（{type(ex).__name__}: {ex}）")
        ok = False

    # 11) init_values 接真实采样器：位点齐全 + 多链首维（静态审查提的两处边界）
    #     结构检查覆盖不到这两条——它们分别以 AssertionError / IndexError 出现，
    #     所以必须真跑一次 fit_top，而不是只看字典的键。
    try:
        import numpyro  # noqa: F401
        f11 = np.logspace(-2.0, 5.0, 21)
        Z11 = z_nested(f11, base, branch="parallel", layers=2)
        zmax11 = float(np.max(np.abs(Z11)))
        wref11 = float(2 * np.pi * np.sqrt(f11[0] * f11[-1]))
        sig11 = (0.02 * zmax11, 0.02 * zmax11)
        need_circuit = set(sampled_keys("parallel", 2))
        for nc, sg, tag in ((1, sig11, "固定 σ"), (4, sig11, "固定 σ"),
                            (1, None, "自由 σ"), (4, None, "自由 σ")):
            init11 = physical_to_unconstrained(base, zmax=zmax11, w_ref=wref11,
                                               sigma=sg, num_chains=nc)
            r11 = fit_top(f11, Z11, n_warmup=8, n_samples=8, seed=0,
                          num_chains=nc, sigma=sg, init_values=init11,
                          progress=False)
            need = need_circuit | (set() if sg is not None else {"s_re", "s_im"})
            miss = need - set(r11["s"])
            print(f"[11] {nc} 链 {tag}：初值 {len(init11)} 位点 → 后验 "
                  f"{len(r11['s'])} 位点，缺 {sorted(miss) if miss else '无'}")
            ok &= not miss
        # 负例：自由 σ 却只给电路初值，必须**报错**（不能静默给个错起点）
        stray = physical_to_unconstrained(base, zmax=zmax11, w_ref=wref11,
                                          sigma=sig11, num_chains=1)
        try:
            fit_top(f11, Z11, n_warmup=4, n_samples=4, seed=0, num_chains=1,
                    sigma=None, init_values=stray, progress=False)
            print("[11] 负例未触发（自由 σ + 缺噪声初值竟能跑）→ 记为失败")
            ok = False
        except Exception as ex:
            print(f"[11] 负例按预期失败：{type(ex).__name__}（自由 σ 缺噪声位点）")
    except ImportError as ex:          # 缺 numpyro 只跳过
        print(f"[11] 初值采样检查跳过（{type(ex).__name__}: {ex}）")
    except Exception as ex:            # 自己的换算写错 → 必须失败
        print(f"[11] 初值采样检查**失败**（{type(ex).__name__}: {ex}）")
        ok = False

    # 12) 逐点噪声接口（M3.5）：校验矩阵 / 手算 loglik / 模型真吃数组 / 标量路径不变
    #     四条都必须**在没有 MCMC 的情况下**可判：跑一次 NUTS 只能证明"没崩"，
    #     证明不了似然用的是数组而不是被拍平的标量。
    try:
        from numpyro.infer.util import log_density

        f12 = np.logspace(-2.0, 5.0, 31)
        n12 = f12.size
        Z12 = z_nested(f12, base, branch="parallel")
        sg12 = 0.02 * np.abs(Z12)                    # 逐点 σ，实虚同值（§20.1）
        Zp12 = Z12 + (0.5 - 0.25j)                   # 非零残差，免得起因掩盖公式错

        # 12a 接受 / 拒绝矩阵：一维非长度 2 必须显式拒绝，不能靠广播猜
        #     后四例是 sigma_floor 的边界：负数 / NaN 在 sigma=None 与固定 σ 两种
        #     情形下都必须报错（旧写法在 sigma=None 时直接 return，全被吞掉）
        cases = [("None", None, 0.0, True),
                 ("None + floor 正数", None, 0.01, True),
                 ("标量对 tuple", (61.0, 61.0), 0.0, True),
                 ("标量对 1-D", np.array([61.0, 61.0]), 0.0, True),
                 ("(2,n) 数组", np.vstack([sg12, sg12]), 0.0, True),
                 ("(n,) 单数组", sg12, 0.0, False),
                 ("(2,n-1) 列数不符", np.vstack([sg12, sg12])[:, :-1], 0.0, False),
                 ("(3,n) 行数不符", np.ones((3, n12)), 0.0, False),
                 ("sigma+floor 同给", (61.0, 61.0), 0.01, False),
                 ("None + floor 负数", None, -0.01, False),
                 ("None + floor NaN", None, float("nan"), False),
                 ("固定 σ + floor 负数", (61.0, 61.0), -0.01, False),
                 ("固定 σ + floor NaN", (61.0, 61.0), float("nan"), False),
                 ("含 0 分量", (0.0, 61.0), 0.0, False)]
        bad = []
        for tag, sg, fl, want in cases:
            try:
                _check_sigma(f12, sg, fl)
                got = True
            except ValueError:
                got = False
            if got != want:
                bad.append(tag)
        print(f"[12a] sigma 校验矩阵 {len(cases)} 例："
              + ("全部符合预期" if not bad else f"不符合预期 {bad}"))
        ok &= not bad

        # 12b 逐点 loglik 手算对照（`_loglik_chained` 是 LOO/ELPD 的那条路径）
        s12 = {k: np.asarray([[[float(base[k])]]]) for k in sampled_keys("parallel", 2)}

        def _hand_ll(sig):
            return (-0.5 * ((Zp12.real - Z12.real) / sig) ** 2 - np.log(sig) - 0.5 * LOG2PI
                    - 0.5 * ((Zp12.imag - Z12.imag) / sig) ** 2 - np.log(sig) - 0.5 * LOG2PI)

        ll12 = _loglik_chained(s12, f12, Zp12, "parallel", 2, sg12, sg12)[0, 0]
        hand12 = _hand_ll(sg12)
        e12b = float(np.max(np.abs(ll12 - hand12)) / np.max(np.abs(hand12)))
        print(f"[12b] 逐点 loglik vs 手算（{n12} 点）：max rel err {e12b:.2e}")
        ok &= e12b < 1e-12

        # 12c 模型真的吃了数组：obs 位点的 scale 是 (n_freq,)，且 logp 之差等于手算之差
        #     `log_density` 的 `params` 走**约束空间**（不施加 transform），
        #     所以这里直接给物理值；两个模型的先验相同 → logp 之差只剩似然
        par12 = {k: float(base[k]) for k in sampled_keys("parallel", 2)}
        args12 = (f12, Zp12.real, Zp12.imag)
        lp_s, _ = log_density(_make_model("parallel", 2, "scalar", 61.0, 61.0),
                              args12, {}, par12)
        lp_v, tr_v = log_density(_make_model("parallel", 2, "perpoint", sg12, sg12),
                                 args12, {}, par12)
        scale_v = np.asarray(tr_v["obs_re"]["fn"].scale)
        loc_ok = np.allclose(np.asarray(tr_v["obs_re"]["fn"].loc), Z12.real,
                             rtol=0, atol=1e-9)
        scale_ok = scale_v.shape == (n12,) and np.array_equal(scale_v, sg12)
        d_model = float(lp_v - lp_s)
        d_hand = float(np.sum(_hand_ll(sg12) - _hand_ll(61.0)))
        e12c = abs(d_model - d_hand) / max(abs(d_hand), 1.0)
        print(f"[12c] 模型 obs scale shape={scale_v.shape}（须 ({n12},)）、"
              f"逐位相等={scale_ok}；logp 差 vs 手算差 rel err {e12c:.2e}")
        ok &= bool(scale_ok) and bool(loc_ok) and e12c < 1e-10

        # 12d 标量路径不变：常数数组必须与标量给出**逐位相同**的 loglik 与 logp
        ll_c = _loglik_chained(s12, f12, Zp12, "parallel", 2,
                               np.full(n12, 61.0), np.full(n12, 61.0))[0, 0]
        ll_s = _loglik_chained(s12, f12, Zp12, "parallel", 2, 61.0, 61.0)[0, 0]
        lp_c, _ = log_density(_make_model("parallel", 2, "perpoint",
                                          np.full(n12, 61.0), np.full(n12, 61.0)),
                              args12, {}, par12)
        same_ll = np.array_equal(ll_c, ll_s)
        same_lp = float(lp_c) == float(lp_s)
        print(f"[12d] 标量 vs 常数数组：loglik 逐位相等={same_ll}、"
              f"logp 逐位相等={same_lp}")
        ok &= bool(same_ll) and bool(same_lp)
    except ImportError as ex:          # 缺 numpyro 只跳过
        print(f"[12] 逐点噪声检查跳过（{type(ex).__name__}: {ex}）")
    except Exception as ex:            # 接口或似然写错 → 必须失败
        print(f"[12] 逐点噪声检查**失败**（{type(ex).__name__}: {ex}）")
        ok = False

    # [13] `zmax_override` 只改先验、不动似然（R21 的操作性守卫）
    #      数据自带 max|Z| = zmax_d；用 σ 固定，令两个模型的**似然完全相同**，
    #      于是 logp 之差必须精确等于手算的「先验差」。这同时证明：
    #      (a) 默认路径仍按 max|Z| 定尺度（逐位不变）；(b) override 真的进到了先验。
    try:
        import numpyro.distributions as _dist      # noqa: F401  仅校验依赖
        from numpyro.infer.util import log_density as _ld
        f13 = np.logspace(-2.0, 5.0, 21)
        Z13 = z_nested(f13, base, branch="parallel", layers=2)
        zmax_d = float(np.max(np.abs(Z13)))
        wref13 = float(2 * np.pi * np.sqrt(f13[0] * f13[-1]))
        par13 = {k: float(base[k]) for k in sampled_keys("parallel", 2)}
        args13 = (f13, Z13.real, Z13.imag)
        lp_def, _ = _ld(_make_model("parallel", 2, "scalar", 1.0, 1.0),
                        args13, {}, par13)
        lp_ovr, _ = _ld(_make_model("parallel", 2, "scalar", 1.0, 1.0,
                                    zmax_override=1.7 * zmax_d),
                        args13, {}, par13)
        tab_d = _prior_table(zmax_d, wref13, "parallel", 2)
        tab_o = _prior_table(1.7 * zmax_d, wref13, "parallel", 2)
        dlp_hand = float(sum(tab_o[k].log_prob(par13[k]) - tab_d[k].log_prob(par13[k])
                             for k in tab_d))
        e13 = abs(float(lp_ovr - lp_def) - dlp_hand) / max(abs(dlp_hand), 1.0)
        print(f"[13] zmax 默认={zmax_d:.4g}、override×1.7 → 先验差 Δlp={dlp_hand:+.6f}，"
              f"logp 实测差 {float(lp_ovr - lp_def):+.6f}，rel err {e13:.2e}")
        ok &= bool(e13 < 1e-10) and bool(dlp_hand != 0.0)
        # 默认路径必须真的等于 max|Z|：直接读返回值标记（小预算，只为取字段）
        r13 = fit_top(f13, Z13, n_warmup=4, n_samples=4, seed=0, num_chains=1,
                      sigma=(1.0, 1.0), progress=False)
        tag_ok = (r13["prior_scale_data_dependent"] is True
                  and abs(r13["zmax"] - zmax_d) < 1e-9
                  and r13["zmax_override"] is None)
        print(f"[13] 默认路径标记：zmax={r13['zmax']:.4g}（应={zmax_d:.4g}）"
              f"、prior_scale_data_dependent={r13['prior_scale_data_dependent']}、"
              f"override={r13['zmax_override']}")
        ok &= bool(tag_ok)
    except ImportError as ex:
        print(f"[13] zmax 尺度检查跳过（{type(ex).__name__}: {ex}）")
    except Exception as ex:
        print(f"[13] zmax 尺度检查**失败**（{type(ex).__name__}: {ex}）")
        ok = False

    # 14) 容性支路：逐节点展开 / jax / 采样键 / 先验覆盖 / 渐近极限
    pcap = dict(base, Q_b=450.0, n_b=0.62)
    for ly in (1, 2):
        zc1 = z_cpe(f, pcap["Q1"], pcap["n1"])
        zcb = z_cpe(f, pcap["Q_b"], pcap["n_b"])
        if ly == 2:
            zc2 = z_cpe(f, pcap["Q2"], pcap["n2"])
            z_manual = (pcap["Rs"] + 1.0 / (1.0 / zc1 + 1.0 /
                        (pcap["R1"] + 1.0 / (1.0 / zc2 + 1.0 / (pcap["R2"] + zcb)))))
            z_low = pcap["Rs"] + pcap["R1"] + pcap["R2"]
        else:
            z_manual = pcap["Rs"] + 1.0 / (1.0 / zc1 + 1.0 / (pcap["R1"] + zcb))
            z_low = pcap["Rs"] + pcap["R1"]
        z_mod = z_nested(f, pcap, branch="capacitive", layers=ly)
        e = float(np.max(np.abs(z_mod - z_manual)) / np.max(np.abs(z_manual)))
        ok &= e < 1e-12
        fw = np.array([1e-12, 1e12])
        zlim = z_nested(fw, pcap, branch="capacitive", layers=ly)
        # 纯 CPE 支路：ω→0 直流被阻断 → |Z|→∞ 且虚部为负（容性）；ω→∞ → Rs
        blocked = (abs(zlim[0]) > 1e6 * z_low) and (zlim[0].imag < 0)
        einf = abs(zlim[1].real - pcap["Rs"]) / abs(pcap["Rs"])
        ok &= blocked and (einf < 1e-6)
        exp = ("Rs", "R1", "Q1", "n1") + (("R2", "Q2", "n2") if ly == 2 else ()) \
              + ("Q_b", "n_b")
        ok &= sampled_keys("capacitive", ly) == exp
        print(f"[14] capacitive L={ly}：逐节点 rel err {e:.2e}、"
              f"ω→0 |Z|={abs(zlim[0]):.3g}（阻断={blocked}，Im<0={zlim[0].imag < 0}）、"
              f"ω→∞ → {zlim[1].real:.3f}（err {einf:.1e}）")
    if jnp is not None:
        zj = np.asarray(j_z_nested(jnp.asarray(2.0 * np.pi * f), pcap,
                                    jnp.asarray(w_ref), branch="capacitive", layers=2))
        e = float(np.max(np.abs(zj - z_nested(f, pcap, branch="capacitive", layers=2)))
                  / np.max(np.abs(zj)))
        print(f"[14] jax vs numpy：rel err {e:.2e}")
        ok &= e < 1e-12
    for br in VALID_BRANCHES:
        for ly in (1, 2):
            ok &= set(sampled_keys(br, ly)) <= set(ALL_PARAM_KEYS)

    print("=" * 72)
    print("全部通过" if ok else "有失败项")
    return ok


# --------------------------------------------------------------------------
# 采样（M3 原型：单次固定 branch×layers，不做拓扑自动选择）
# --------------------------------------------------------------------------

LOG2PI = float(np.log(2.0 * np.pi))


def _check_sigma(f, sigma, sigma_floor: float = 0.0):
    """校验并归一化噪声输入。**必须在进入 NumPyro 模型之前调用**。

    返回 `(mode, s_re, s_im)`：

    | 输入 | mode | s_re / s_im |
    |---|---|---|
    | `None` | `"free"` | `None`（噪声是被采样的位点） |
    | 标量对 `(σ_re, σ_im)` | `"scalar"` | 两个 `float` |
    | `(2, n_freq)` 数组 | `"perpoint"` | 两个 `(n_freq,)` 数组 |

    四条硬约束（都是**显式报错**，不靠广播猜）：

    · `(n_freq,)` **不接受**。单数组会与"标量对"混淆（`n_freq == 2` 时更会静默
      通过），所以要求逐点噪声必须写成 `(2, n_freq)`；一维且长度不为 2 的输入
      直接拒绝并提示 reshape。
    · `sigma` 与 `sigma_floor` **互斥**：固定 σ 时 floor 无意义，静默忽略会让
      "我加了 floor"的调用方以为噪声下界生效。
    · `sigma_floor` 必须**有限且非负**：负数会让 `if sigma_floor > 0` 悄悄退化成
      "没有 floor"，NaN 同理，两种都是"写了等于没写"。
    · 全部分量必须有限且严格为正（`Normal` 的 `scale` 不接受 0）。

    `f` 可以是 `None`（`physical_to_unconstrained` 没有频率），此时跳过长度校验。

    校验**顺序**很关键：先查 `sigma_floor` 本身合法（有限、非负），再判互斥，最后
    才按 `sigma` 形状分支。反过来写会漏掉四类输入——`sigma=None` 时直接 `return`，
    负数/NaN 的 floor 被静默吞掉；固定 σ 时 `sigma_floor > 0` 为假，互斥检查也不触发。
    自检 [12a] 里有这四条负例。
    """
    fl = float(sigma_floor)
    if not np.isfinite(fl) or fl < 0.0:
        raise ValueError(
            f"sigma_floor 必须是有限的非负数（是 zmax 的比例，不是绝对噪声），"
            f"收到 {sigma_floor!r}")
    if isinstance(sigma, str):
        if sigma == "modulus":
            # 逐点 |Z| 加权：σ_i = k·|Z_i|，只采一个相对噪声 k（先验中位 1%）。
            # 与自由 σ 的差别：权重形状固定为 1/|Z|（与最小二乘目标同构），
            # 噪声只剩一个整体尺度位点，elpd 的退化谷比自由 σ 窄得多。
            if fl != 0.0:
                raise ValueError("sigma='modulus' 与 sigma_floor 互斥")
            return ("modulus", None, None)
        raise ValueError(f"sigma 不认识字符串 {sigma!r}；逐点 |Z| 加权请传 'modulus'")
    if sigma is None:
        return ("free", None, None)
    if fl != 0.0:
        raise ValueError(
            "sigma 与 sigma_floor 同时给出：固定噪声（含逐点）时 sigma_floor 无意义。"
            "固定噪声请只传 sigma；要噪声下界请用 sigma=None + sigma_floor")

    arr = np.asarray(sigma, dtype=float)
    if arr.ndim == 1:
        if arr.size != 2:
            raise ValueError(
                f"sigma 长度 {arr.size} 的一维输入有歧义：逐点噪声必须写成 "
                f"(2, n_freq) 的二维数组（第 0 行实部、第 1 行虚部），"
                f"标量对才是长度 2 的一维输入。收到 shape={arr.shape}")
        arr = arr.reshape(2, 1)          # 标量对，下面按标量返回
        kind = "scalar"
    elif arr.ndim == 2 and arr.shape[0] == 2:
        kind = "perpoint"
    else:
        raise ValueError(
            f"sigma 只接受 (σ_re, σ_im) 标量对或 (2, n_freq) 数组，"
            f"收到 shape={arr.shape}")

    if kind == "perpoint":
        n = arr.shape[1]
        if f is not None and n != np.asarray(f).size:
            raise ValueError(
                f"逐点 sigma 的列数 {n} 与频点数 {np.asarray(f).size} 不一致")
    if not np.all(np.isfinite(arr)) or np.any(arr <= 0.0):
        bad = int(np.sum(~np.isfinite(arr)) + np.sum(arr <= 0.0))
        raise ValueError(f"sigma 必须全为有限正数，检测到 {bad} 个非法分量")

    if kind == "scalar":
        return ("scalar", float(arr[0, 0]), float(arr[1, 0]))
    return ("perpoint", arr[0], arr[1])


def _loglik_chained(s, f, Z, branch, layers, sig_re, sig_im,
                    diffusion: str | None = None,
                    include_L: bool = False):
    """`(chain, draw, n_freq)` 的同频联合对数似然。

    `ll[c,d,j] = log p(Z'_j) + log p(Z''_j)` —— 同一频率的实虚部是**一个**
    留出单元，不能摊成 2N 个独立观测（与 `bm_real.loglik_matrix` 同一口径）。

    `sig_re`/`sig_im` 是 `_check_sigma` 归一化后的结果：`None` 表示自由噪声
    （逐 draw 从 `s["s_re"]`/`s["s_im"]` 取），否则是**常数或 `(n_freq,)` 数组**
    —— 后者走 numpy 广播，不需要另写一份似然。

    `diffusion` / `include_L`（2026-11-20 修）：**必须与拟合时的结构一致**。
    这里是 LOO/ELPD 的似然路径，早先没转发这两项 ⇒ 扩散/L 候选的 `elpd`
    是用**无扩散、无 L** 的模型算的，与 `rms`/图用的结构不是同一个模型。
    """
    keys = sampled_keys(branch, layers, diffusion, include_L)
    ch, dr = s["Rs"].shape[:2]
    ll = np.empty((ch, dr, f.size))
    for c in range(ch):
        for d in range(dr):
            p = {k: float(s[k][c, d]) for k in keys}
            if branch == "series":
                p["L_ad"] = p["R_L"] * p["tau_L"]
            z = z_nested(f, p, branch=branch, layers=layers,
                         diffusion=diffusion, include_L=include_L)
            if sig_re is None:
                sr, si = float(s["s_re"][c, d]), float(s["s_im"][c, d])
            else:
                sr, si = sig_re, sig_im
            lr = -0.5 * ((Z.real - z.real) / sr) ** 2 - np.log(sr) - 0.5 * LOG2PI
            li = -0.5 * ((Z.imag - z.imag) / si) ** 2 - np.log(si) - 0.5 * LOG2PI
            ll[c, d] = lr + li
    return ll


def _prior_table(zmax, w_ref, branch: str, layers: int,
                 diffusion: str | None = None,
                 include_L: bool = False) -> dict:
    """参数 → 先验分布（**单一来源**）。

    `fit_top` 的采样与 `physical_to_unconstrained` 的换算都读这张表，
    避免"文档里的先验"与"代码里的先验"各写一遍——v3 就吃过这个亏
    （`param_spec()` 曾把派生量 `L_ad` 写成独立先验）。

    顺序即 `sampled_keys` 的顺序，不含派生量。`diffusion` 的先验尺度与
    `bm_core.make_model` 的扩散段对齐（宽 σ=2，不替数据做主）。
    """
    import numpyro.distributions as dist

    t = {
        "Rs": dist.LogNormal(jnp.log(0.2 * zmax), 1.0),
        "R1": dist.LogNormal(jnp.log(0.1 * zmax), 2.0),
        "Q1": dist.LogNormal(jnp.log(zmax), 2.0),
        "n1": dist.Uniform(0.5, 1.0),
    }
    if layers >= 2:
        t["R2"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        t["Q2"] = dist.LogNormal(jnp.log(zmax), 2.0)
        t["n2"] = dist.Uniform(0.5, 1.0)
    if branch == "parallel":
        t["R_ad"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        t["tau_ad"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
    elif branch == "series":
        t["R_L"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        t["tau_L"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
    else:
        t["Q_b"] = dist.LogNormal(jnp.log(zmax), 2.0)
        t["n_b"] = dist.Uniform(0.5, 1.0)
    if diffusion is not None:
        # 与 bm_core.make_model 扩散段同尺度：Rw/Rwo/Rws ~ LogNormal(0.1·zmax, 2)，
        # tauD 中心放窗口几何中心、σ=2（不放到窗口外很远）。
        if diffusion in ("Winf", "Ws"):
            t["Aw"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        elif diffusion == "Wo":
            t["Rwo"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
            t["tauD"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
        elif diffusion == "Wshort":
            t["Rws"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
            t["tauD"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
    if include_L:
        # 与 `bm_core.make_model` 的顶层 L 完全同一条先验：中心 1 μH、σ=2（宽）。
        # 不用 zmax 定标 —— 电感量级与阻抗量级无关，用 zmax 会把先验做成数据依赖。
        t["L"] = dist.LogNormal(jnp.log(1e-6), 2.0)
    return t


def physical_to_unconstrained(p_phys: dict, *, zmax: float, w_ref: float,
                              branch: str = "parallel", layers: int = 2,
                              sigma=None, sigma_floor: float = 0.0,
                              num_chains: int = 1,
                              diffusion: str | None = None,
                              include_L: bool = False) -> dict:
    """物理参数 → **无约束**空间，供 `fit_top(init_values=...)` 使用。

    NumPyro 的 `init_params` 期望的是无约束（unconstrained）初值：正参数是
    `log`，区间参数是 `logit` 型的伸缩变换。直接把手写的物理值（如
    `R_ad=3000`）传进去**不会报错**，但等价于给了一个极度偏心的起点
    （`exp(3000)`），warmup 会白白拉长，还可能直接把采样器卡死。

    `zmax` 与 `w_ref` 必须与 `fit_top` 内部用的一致：
    `zmax = max|Z|`、`w_ref = 2π√(f_min·f_max)`。

    **返回的字典必须覆盖全部潜在采样位点**，否则 NumPyro 不会替你补：
    缺 `s_re` 时 `potential_fn` 直接断言失败。因此：

    · `sigma=(s_re, s_im)` 固定噪声 → 只有电路参数（噪声是常数、不采）；
    · `sigma=None` 自由噪声 → 另加 `s_re`/`s_im`（`sigma_floor>0` 时是
      `s_re_base`/`s_im_base`，因为模型采样的是 `base`，`s = base + floor`）。
      初值取 `p_phys["s_re"]`/`["s_im"]`，缺省 `0.01·zmax`（先验中位）。

    **`num_chains>1` 时必须给每个位点形状 `(num_chains,)`**：NumPyro 只做
    "首维等于链数"的检查（`mcmc.run` 里那句 raise），标量会先在
    `jnp.shape(x)[0]` 上抛 `IndexError`。本函数按 `num_chains` 广播。

    例：
        >>> p = dict(Rs=10, R1=55, R2=600, Q1=200, n1=0.75,
        ...          Q2=900, n2=0.85, R_ad=3000, tau_ad=1.6)
        >>> init = physical_to_unconstrained(p, zmax=1000.0, w_ref=1.0,
        ...                                  sigma=(20.0, 20.0), num_chains=4)
    """
    from numpyro.distributions.transforms import biject_to

    _check_sigma(None, sigma, sigma_floor)      # 提前报错（与 fit_top 同一套校验）
    tab = _prior_table(float(zmax), float(w_ref), branch, layers, diffusion,
                       include_L)
    out = {}
    for k in sampled_keys(branch, layers, diffusion, include_L):
        if k not in p_phys:
            continue
        u = biject_to(tab[k].support).inv(np.asarray(float(p_phys[k])))
        out[k] = np.asarray(u, dtype=float).reshape(())
    missing = set(sampled_keys(branch, layers, diffusion, include_L)) - set(out)
    if missing:
        raise ValueError(f"init_values 缺少参数：{sorted(missing)}")

    if sigma is None:
        import numpyro.distributions as dist

        floor = float(sigma_floor) * float(zmax)
        s0 = 0.01 * float(zmax)          # 与先验 LogNormal(log 0.01·zmax, 1) 的中位一致
        s_re = float(p_phys.get("s_re", s0))
        s_im = float(p_phys.get("s_im", s0))
        sup = dist.LogNormal(0.0, 1.0).support      # 与先验同支撑：正数
        if sigma_floor > 0:
            for name, s in (("s_re_base", s_re), ("s_im_base", s_im)):
                if s - floor <= 0.0:
                    raise ValueError(
                        f"{name} 的物理初值 {s:.4g} 不大于 floor "
                        f"{floor:.4g}（= sigma_floor·zmax），无法换算到无约束空间")
                out[name] = np.asarray(biject_to(sup).inv(
                    np.asarray(s - floor)), dtype=float).reshape(())
        else:
            for name, s in (("s_re", s_re), ("s_im", s_im)):
                if s <= 0.0:
                    raise ValueError(f"{name} 的物理初值必须为正，收到 {s:.4g}")
                out[name] = np.asarray(biject_to(sup).inv(np.asarray(s)),
                                       dtype=float).reshape(())
    elif isinstance(sigma, str) and sigma == "modulus":
        # 逐点 |Z| 加权：唯一噪声位点是相对量 s_rel（k·|Z| 的 k）
        import numpyro.distributions as dist

        sup = dist.LogNormal(0.0, 1.0).support
        s_rel = float(p_phys.get("s_rel", 0.01))
        if s_rel <= 0.0:
            raise ValueError(f"s_rel 的物理初值必须为正，收到 {s_rel:.4g}")
        out["s_rel"] = np.asarray(biject_to(sup).inv(np.asarray(s_rel)),
                                  dtype=float).reshape(())

    if int(num_chains) > 1:
        out = {k: np.repeat(np.asarray(v, dtype=float).reshape(1), int(num_chains))
               for k, v in out.items()}
    return out


def _make_model(branch: str, layers: int, sig_mode: str,
                sig_re=None, sig_im=None, sigma_floor: float = 0.0,
                zmax_override: float | None = None,
                diffusion: str | None = None,
                include_L: bool = False):
    """构造 NumPyro 模型。噪声用 `_check_sigma` **归一化后**的输入。

    逐点 σ 与标量 σ 走**同一段代码**：`jnp.asarray` 对标量给 0 维、对
    `(n_freq,)` 给向量，`dist.Normal(loc, scale)` 与标准化残差都自然广播。
    所以标量路径的数值与引入逐点 σ 之前**逐位相同**（自检 [12] 守这条）。

    独立成函数只为一件事：自检能在**不跑 MCMC** 的情况下拿到 `obs` 位点的
    `scale`，验证模型真的吃了数组（而不是在追踪时被 `float()` 拍平）。

    `zmax_override`
    ---------------
    先验尺度 `zmax` 默认取 `max|Z|`，**由本批观测算出**（数据依赖，见 R21）。
    诊断时可用本参数指定一个**不依赖观测**的尺度，量化「先验尺度数据依赖」
    对后验/`elpd` 的影响；`None`（默认）走原路径，数值**逐位不变**
    （自检 [13] 守这条）。**不用于生产拟合**。
    """
    import numpyro                        # 局部导入：numpyro 仍是可选依赖
    import numpyro.distributions as dist

    def model(f_arr, Zr, Zi):
        # 默认：先验尺度跟本批观测走（数据依赖）；override 时用外部给定尺度
        if zmax_override is None:
            zmax = jnp.max(jnp.sqrt(Zr ** 2 + Zi ** 2))
        else:
            zmax = jnp.asarray(float(zmax_override))
        w_ref = 2.0 * jnp.pi * jnp.sqrt(jnp.min(f_arr) * jnp.max(f_arr))
        omega = 2.0 * jnp.pi * f_arr
        p = {}
        for k, d in _prior_table(zmax, w_ref, branch, layers, diffusion,
                                 include_L).items():
            p[k] = numpyro.sample(k, d)
        if branch == "series":
            p["L_ad"] = numpyro.deterministic("L_ad", p["R_L"] * p["tau_L"])

        Zt = j_z_nested(omega, p, w_ref, branch=branch, layers=layers,
                        diffusion=diffusion, include_L=include_L)

        if sig_mode == "free":
            if sigma_floor > 0:
                floor = sigma_floor * zmax
                b_re = numpyro.sample("s_re_base",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                b_im = numpyro.sample("s_im_base",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                s_re = numpyro.deterministic("s_re", b_re + floor)
                s_im = numpyro.deterministic("s_im", b_im + floor)
            else:
                s_re = numpyro.sample("s_re", dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                s_im = numpyro.sample("s_im", dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
        else:
            # 标量 → 0 维；逐点 → (n_freq,)。两种情况都不采噪声位点。
            s_re = jnp.asarray(sig_re)
            s_im = jnp.asarray(sig_im)
        numpyro.sample("obs_re", dist.Normal(Zt.real, s_re), obs=Zr)
        numpyro.sample("obs_im", dist.Normal(Zt.imag, s_im), obs=Zi)

    return model


def _loglik_generic(s, f, Z, keys, znp, sig_re, sig_im, sig_mode="free"):
    """`(chain, draw, n_freq)` 同频联合对数似然（拓扑无关版）。

    与 `_loglik_chained` / `_loglik_adr` 同一口径：同一频率的实虚部是**一个**
    留出单元，不摊成 2N 个独立观测。

    sig_mode='modulus' 时 s['s_re'] 是 (chain, draw, n_freq) 的逐点数组
    （= k·|Z|），直接按行取。
    """
    first = next(iter(s.values()))
    ch, dr = first.shape[:2]
    ll = np.empty((ch, dr, np.asarray(f).size))
    for c in range(ch):
        for d in range(dr):
            p = {k: float(s[k][c, d]) for k in keys}
            z = znp(f, p)
            if sig_mode == "modulus":
                sr, si = s["s_re"][c, d], s["s_im"][c, d]
            elif sig_re is None:
                sr, si = float(s["s_re"][c, d]), float(s["s_im"][c, d])
            else:
                sr, si = sig_re, sig_im
            lr = -0.5 * ((Z.real - z.real) / sr) ** 2 - np.log(sr) - 0.5 * LOG2PI
            li = -0.5 * ((Z.imag - z.imag) / si) ** 2 - np.log(si) - 0.5 * LOG2PI
            ll[c, d] = lr + li
    return ll


def _fit_nuts(f, Z, *, prior_fn, keys, zjax_fn, znp_fn, derived=None,
              site=None, n_warmup=600, n_samples=1200, seed=0, num_chains=4,
              target_accept=0.9, max_tree_depth=10, sigma=None,
              sigma_floor=0.0, sigma_from_data=False, zmax_override=None,
              init_values=None, progress=True, extra=None):
    """所有拓扑共用的 NUTS 采样 + LOO + 收敛诊断。

    拓扑通过四个闭包注入，噪声段、loo、summary、返回结构只有这一份：
      prior_fn(zmax, w_ref) → {参数名: 分布}，**顺序即采样顺序**
      zjax_fn(omega, p, w_ref) → Z（jax，允许 tracer）
      znp_fn(f, p) → Z（numpy，逐点似然；必须与 zjax_fn 同式）
      derived(p) → {位点名: 值}（内部可调 numpyro.deterministic）

    `site` 只在生产构造点传（`bm_top.fit_top`）。研究拓扑（adr、任意 spec）
    传 None：`sampler_capture` 只认 `bm_core.fit` / `bm_top.fit_top`，身份链
    已冻结，不该往上挂新构造点。
    """
    import numpyro
    import numpyro.distributions as dist
    from numpyro.infer import MCMC, NUTS

    f = np.asarray(f, float)
    Z = np.asarray(Z, complex)
    if f.size != Z.size or f.size < 8:
        raise ValueError("f 与 Z 长度需一致且不少于 8 点")
    if not np.all(np.isfinite(f)) or f.min() <= 0:
        raise ValueError("频率必须是有限正数")
    sig_mode, sig_re, sig_im = _check_sigma(f, sigma, sigma_floor)

    def model(f_arr, Zr, Zi):
        zmax = (jnp.max(jnp.sqrt(Zr ** 2 + Zi ** 2)) if zmax_override is None
                else jnp.asarray(float(zmax_override)))
        w_ref = 2.0 * jnp.pi * jnp.sqrt(jnp.min(f_arr) * jnp.max(f_arr))
        omega = 2.0 * jnp.pi * f_arr
        p = {k: numpyro.sample(k, d) for k, d in prior_fn(zmax, w_ref).items()}
        if derived is not None:
            p.update(derived(p))
        Zt = zjax_fn(omega, p, w_ref)

        if sig_mode == "free":
            if sigma_floor > 0:
                floor = sigma_floor * zmax
                b_re = numpyro.sample("s_re_base",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                b_im = numpyro.sample("s_im_base",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                s_re = numpyro.deterministic("s_re", b_re + floor)
                s_im = numpyro.deterministic("s_im", b_im + floor)
            else:
                s_re = numpyro.sample("s_re",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
                s_im = numpyro.sample("s_im",
                                      dist.LogNormal(jnp.log(0.01 * zmax), 1.0))
        elif sig_mode == "modulus":
            # 逐点 |Z| 加权：σ_i = k·|Z_i|，k 是唯一的噪声位点（相对量）。
            krel = numpyro.sample("s_rel",
                                  dist.LogNormal(jnp.log(0.01), 1.0))
            az_ = jnp.sqrt(Zr ** 2 + Zi ** 2)
            s_re = numpyro.deterministic("s_re", krel * az_)
            s_im = numpyro.deterministic("s_im", krel * az_)
        else:
            s_re = jnp.asarray(sig_re)
            s_im = jnp.asarray(sig_im)
        numpyro.sample("obs_re", dist.Normal(Zt.real, s_re), obs=Zr)
        numpyro.sample("obs_im", dist.Normal(Zt.imag, s_im), obs=Zi)

    mcmc = MCMC(NUTS(model, target_accept_prob=target_accept,
                     max_tree_depth=max_tree_depth),
                num_warmup=n_warmup, num_samples=n_samples,
                num_chains=num_chains, progress_bar=progress)
    mcmc.run(jax.random.PRNGKey(seed), f, Z.real, Z.imag,
             extra_fields=("diverging",), init_params=init_values)
    # `extra_fields` 在 run 里硬编码 ("diverging",) ⇒ 这一项只有观测值、没有
    # 声明值，记录会落 derived/resolved_missing。这是如实记账（F-6），不是漏接。
    mcmc.provenance = HOOK.emit(
        mcmc, site=site,
        passed=dict(n_warmup=n_warmup, n_samples=n_samples,
                    num_chains=num_chains, target_accept=target_accept,
                    max_tree_depth=max_tree_depth, progress_bar=progress),
        run_call=dict(extra_fields=("diverging",))) if site else None

    s_ch = {k: np.asarray(v) for k, v in mcmc.get_samples(group_by_chain=True).items()}
    s = {k: v.reshape((-1,) + v.shape[2:]) for k, v in s_ch.items()}

    ll = _loglik_generic(s_ch, f, Z, keys, znp_fn, sig_re, sig_im,
                         sig_mode=sig_mode)
    # LOO 走 `bm_real.loo_pointwise` 这一份实现（同样 arviz，但带：
    #   ① 导出链轴/样本轴的自检 —— 见该函数 docstring，arviz 从 xarray Dataset
    #      取 shape 时若碰上链轴被当成样本轴，会误报 "convert_to_dataset"；
    #   ② 失败时给出可读原因而不是整条谱报废。
    # 之前这里直接 `az.from_dict(posterior=s_ch, ...)`：s_ch 里还有
    # determinant（s_re/s_im 等带 obs 维的确定性量），维度不一致时
    # arviz 的 Dataset 构造会失败，表现为面板上每条谱都报
    # ImportError/convert_to_dataset（用户实测截图）。
    from bm_real import loo_pointwise
    try:
        idata, _elpd, _se, _badk, pw_arr, _pk = loo_pointwise(ll)
        pw = np.asarray(pw_arr)
        # 汇总量与逐点量同源：直接用 loo_pointwise 的实现，避免两处口径漂移。
        from arviz import loo as _az_loo
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            loo = _az_loo(idata, pointwise=True)
    except Exception as _e:                       # noqa: BLE001
        # LOO 不可用时宁可如实降级，也不让整条谱失败：
        # 记 None，下游 select_k 走"LOO 不可用"分支。
        print(f"    （LOO 失败：{type(_e).__name__}: {_e}）")
        pw, loo, idata = None, None, None

    from numpyro.diagnostics import summary
    st = summary(s_ch, prob=0.9, group_by_chain=True)
    rhat_map = {k: float(np.nanmax(np.asarray(v["r_hat"]))) for k, v in st.items()}
    ess_map = {k: float(np.nanmin(np.asarray(v["n_eff"]))) for k, v in st.items()}
    rhat, ess = list(rhat_map.values()), list(ess_map.values())
    div = mcmc.get_extra_fields().get("diverging")

    out = {
        "s": s,
        # LOO 不可用时如实记 None（下游 select_k 有"LOO 不可用"分支），
        # 不写成 0 或 -inf 冒充真值。
        "elpd": None if loo is None else float(loo["elpd_loo"]),
        "elpd_se": None if loo is None else float(loo["se"]),
        "pointwise_elpd": None if pw is None else np.asarray(pw, float),
        "pareto_k": None if loo is None else np.asarray(loo["pareto_k"], float),
        "idata": idata,
        "sigma_mode": sig_mode,
        "sigma_re": (float(np.median(s["s_re"])) if "s_re" in s
                     and sig_mode in ("free", "scalar", "modulus")
                     and np.asarray(s["s_re"]).ndim == 2
                     else (sig_re if sig_mode == "scalar" else None)),
        "sigma_im": (float(np.median(s["s_im"])) if "s_im" in s
                     and sig_mode in ("free", "scalar", "modulus")
                     and np.asarray(s["s_im"]).ndim == 2
                     else (sig_im if sig_mode == "scalar" else None)),
        "sigma_re_perpoint": (np.median(np.asarray(s["s_re"], float), axis=0)
                              if sig_mode == "modulus" and "s_re" in s
                              else (np.asarray(sig_re, float)
                                    if sig_mode == "perpoint" else None)),
        "sigma_im_perpoint": (np.median(np.asarray(s["s_im"], float), axis=0)
                              if sig_mode == "modulus" and "s_im" in s
                              else (np.asarray(sig_im, float)
                                    if sig_mode == "perpoint" else None)),
        "sigma_rel": (float(np.median(s["s_rel"])) if "s_rel" in s else None),
        "elpd_valid_for_predictive_comparison": not sigma_from_data,
        "elpd_note": (None if not sigma_from_data else
                      "σ_j 由同一批观测的 |Z_j| 算出：留出 j 后尺度会变，"
                      "elpd_loo 不是 p(Z_j|Z_{-j}) 的估计；"
                      "pareto_k 同源，均不作预测诊断或验收判据"),
        "divergences": int(np.sum(div)) if div is not None else None,
        "rhat_max": max(rhat) if rhat else None,
        "ess_min": min(ess) if ess else None,
        "rhat_by_param": rhat_map,
        "ess_by_param": ess_map,
        "f_ref": float(np.sqrt(f.min() * f.max())),
        "zmax": (float(np.max(np.abs(Z))) if zmax_override is None
                 else float(zmax_override)),
        "zmax_override": (None if zmax_override is None else float(zmax_override)),
        "prior_scale_data_dependent": zmax_override is None,
        "provenance": mcmc.provenance,
    }
    out.update(extra or {})

    # 收敛门禁：只标注不抛错——研究路径需要看到"跑完了但不可用"，
    # 生产路径由调用方决定要不要采信（fit_top 的历史契约是照常返回）。
    notes = []
    if out["rhat_max"] is not None and out["rhat_max"] > 1.05:
        notes.append(f"rhat_max={out['rhat_max']:.3f}>1.05：链未混匀，后验不可用")
    if out["divergences"]:
        notes.append(f"{out['divergences']} 个 divergent transition")
    _pk = out["pareto_k"]
    if _pk is not None and np.any(np.asarray(_pk) > 0.7):
        notes.append("pareto_k>0.7：elpd / pareto_k 不作判据")
    out["notes"] = notes
    return out


def fit_top(f, Z, *, branch: str = "parallel", layers: int = 2,
            n_warmup: int = 600, n_samples: int = 1200, seed: int = 0,
            num_chains: int = 4, target_accept: float = 0.9,
            max_tree_depth: int = 10, sigma=None, sigma_floor: float = 0.0,
            sigma_from_data: bool = False, zmax_override: float | None = None,
            init_values: dict | None = None, diffusion: str | None = None,
            include_L: bool = False, progress: bool = True) -> dict:
    """单次固定 `branch × layers` 的 NUTS 拟合（M3 研究性原型）。

    边界（审查批准的范围）
    ----------------------
    · 采样参数由 `sampled_keys(branch, layers)` 决定：**不采**派生量 `L_ad`，
      也不为未使用的分支/层数建先验（否则引入纯先验决定的无效维度）；
    · `series` 支路的 `L_ad = R_L·tau_L` 用 `numpyro.deterministic` 派生；
    · 噪声：`sigma=None` 时沿用 `bm_core` 的 `LogNormal(log 0.01·zmax, 1)` 与
      `sigma_floor` 语义；显式传 `(s_re, s_im)` 时固定不采（**绝对标准差**,
      见 `BM_TOP_M3_PLAN.md` §4.1）；传 `(2, n_freq)` 数组时为**逐点**固定
      噪声（M3.5 的 `rel-perpoint-2pct` 条件，口径见 §20.1）；
    · **不做**拓扑自动选择、跨族比较——等 M3 结论。

    `sigma` 的三种形态见 `_check_sigma`：`None` / 标量对 / `(2, n_freq)`。
    一维输入只当标量对解释，`(n_freq,)` **会被拒绝**（否则与标量对混淆）。
    `sigma` 与 `sigma_floor` 互斥，校验在构造模型**之前**完成。

    `sigma_from_data`
    ----------------
    `sigma` 是用**同一批观测**算出来的（典型：`σ_j = 0.02·|Z_j^obs|`）。此时
    `elpd_loo`/`pareto_k` **没有**标准的留一预测解释：

        第 j 点的似然尺度 σ_j 含 Z_j^obs 自身 → 留出 j 后 σ_j 会变，
        算出来的不是 p(Z_j | Z_{-j})。

    所以 `fit_top` 只负责**如实标注**（返回 `elpd_valid_for_predictive_comparison=False`），
    不替调用方决定是否使用。σ 来自仪器规格、外部估计或常数时保持默认 `False`。

    `zmax_override`
    ---------------
    先验尺度 `zmax = max|Z|` 默认**由本批观测算出**，于是 `Rs`/`R1`/`Q1`… 的先验
    中位都随本谱的幅值走。逐点 LOO 留出第 j 点时，`zmax` 严格说应重算——
    现有实现没有（见 R21）。三种处置里本参数只支持**第三条**：

    1. 逐折重算先验尺度 → 要改 `fit_top` 的 LOO 路径，成本高，尚未做；
    2. 改成完全不依赖观测的尺度 → 会改变全部历史数值（§13/§14/§18/§19 全部作废），
       **不做**；
    3. 保持现状 + **显式标注 + 量化敏感性**（本条）：
       `zmax_override` 只在**诊断脚本**里用（如
       `docs/round_2026-11-11/m4_zmax_scale_probe.py`），拿同一个 `seed`
       在 `zmax × {0.5, 1, 2}` 三个尺度上各拟一次，看 `Δelpd` 是否翻转结论。
       生产与验收路径**一律传 `None`**，数值与引入本参数之前逐位相同（自检 [13]）。

    返回值里的 `prior_scale_data_dependent` 就是「本次 elpd 是否带先验尺度数据
    依赖」的机器可读标记：`True` 时 `Δelpd` 只能作族内/跨族的**相对**参考，
    不得写成标准留一预测性能。

    `init_values`
    -------------
    直接进 NumPyro 的 `init_params`，因此必须是**无约束空间**的值（正参数取
    `log`、`n1/n2` 取 logit 型伸缩）。物理参数请先过
    `physical_to_unconstrained(...)`。语义写清楚是因为传错的代价是静默的：
    数值不会报错，只会让 warmup 无意义地变长。

    两点硬约束（NumPyro 0.19 的实际行为，自检 [11] 守着）：

    · **位点必须齐全**——`sigma=None` 时还有 `s_re`/`s_im`（`sigma_floor>0`
      时是 `s_re_base`/`s_im_base`）；漏了会以 `AssertionError` 失败，不是静默；
    · **`num_chains>1` 时每位点首维须等于链数**——标量会抛 `IndexError`。
      `physical_to_unconstrained(..., num_chains=n, sigma=...)` 会一并处理。

    返回 `dict`，`s` 与 `fit_one` 同名；`pointwise_elpd` 是逐频率点的 LOO。
    `sigma_mode` 记录噪声口径；逐点模式下 `sigma_re`/`sigma_im` 为 `None`
    （没有单一标量可报），数组另存 `sigma_re_perpoint`/`sigma_im_perpoint`。
    `elpd_valid_for_predictive_comparison` 见上文 `sigma_from_data`：**先看这个
    标志再用 `elpd`/`pareto_k`**，否则会把泄漏的分数当样本外预测。
    """

    sampled_keys(branch, layers, diffusion, include_L)   # 提前校验 branch/layers/diffusion
    m = _nested_model(branch, layers, diffusion, include_L)
    keys = sampled_keys(branch, layers, diffusion, include_L)
    extra_keys = ("L_ad",) if branch == "series" else ()

    def prior_fn(zmax, w_ref):
        return _prior_table(zmax, w_ref, branch, layers, diffusion, include_L)

    def znp(f_, p):
        w, w_ref = _omega_of(f_)
        return m.z_np(w, {k: float(_pval(p, k)) for k in m.names}, w_ref=w_ref)

    def zjax(omega, p, w_ref):
        return m.z_jax(omega, {k: _pval(p, k) for k in m.names}, w_ref=w_ref)

    derived = None
    if branch == "series":
        # L_ad 是派生量，不是采样量；写成 deterministic 位点才能进后验表。
        def derived(p):
            import numpyro
            return {"L_ad": numpyro.deterministic("L_ad", p["R_L"] * p["tau_L"])}

    return _fit_nuts(
        f, Z, prior_fn=prior_fn, keys=tuple(keys) + extra_keys,
        zjax_fn=zjax, znp_fn=znp, derived=derived, site="bm_top.fit_top",
        n_warmup=n_warmup, n_samples=n_samples, seed=seed, num_chains=num_chains,
        target_accept=target_accept, max_tree_depth=max_tree_depth, sigma=sigma,
        sigma_floor=sigma_floor, sigma_from_data=sigma_from_data,
        zmax_override=zmax_override, init_values=init_values, progress=progress,
        extra=dict(branch=branch, layers=layers))


# ---------------------------------------------------------------------------
# 吸附三支路并联（adr）采样
# ---------------------------------------------------------------------------

def adr_prior_table(zmax, w_ref, diffusion: str | None = None,
                    include_L: bool = False):
    """adr 六参数先验（单一来源）。尺度与 nested 对齐；`diffusion`/`L` 追加先验。"""
    import numpyro.distributions as dist

    t = {
        "Rs": dist.LogNormal(jnp.log(0.2 * zmax), 1.0),
        "Q": dist.LogNormal(jnp.log(zmax), 2.0),
        "n": dist.Uniform(0.5, 1.0),
        "Rct": dist.LogNormal(jnp.log(0.1 * zmax), 2.0),
        "R_ad": dist.LogNormal(jnp.log(0.1 * zmax), 2.0),
        "tau_ad": dist.LogNormal(jnp.log(1.0 / w_ref), 2.0),
    }
    if diffusion is not None:
        if diffusion in ("Winf", "Ws"):
            t["Aw"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        elif diffusion == "Wo":
            t["Rwo"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
            t["tauD"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
        elif diffusion == "Wshort":
            t["Rws"] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
            t["tauD"] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
    if include_L:
        t["L"] = dist.LogNormal(jnp.log(1e-6), 2.0)
    return t


def _loglik_adr(s, f, Z, sig_re, sig_im, diffusion: str | None = None,
                include_L: bool = False):
    """`(chain, draw, n_freq)` 同频联合对数似然（与 `_loglik_chained` 同口径）。"""
    ch, dr = s["Rs"].shape[:2]
    keys = adr_sampled_keys(diffusion, include_L)
    ll = np.empty((ch, dr, f.size))
    for c in range(ch):
        for d in range(dr):
            p = {k: float(s[k][c, d]) for k in keys}
            z = z_adr(f, p, diffusion=diffusion, include_L=include_L)
            if sig_re is None:
                sr, si = float(s["s_re"][c, d]), float(s["s_im"][c, d])
            else:
                sr, si = sig_re, sig_im
            lr = -0.5 * ((Z.real - z.real) / sr) ** 2 - np.log(sr) - 0.5 * LOG2PI
            li = -0.5 * ((Z.imag - z.imag) / si) ** 2 - np.log(si) - 0.5 * LOG2PI
            ll[c, d] = lr + li
    return ll


def fit_adr(f, Z, *, n_warmup: int = 600, n_samples: int = 1200, seed: int = 0,
            num_chains: int = 4, target_accept: float = 0.9,
            max_tree_depth: int = 10, sigma=None, sigma_floor: float = 0.0,
            sigma_from_data: bool = False, zmax_override: float | None = None,
            init_values: dict | None = None, diffusion: str | None = None,
            include_L: bool = False, progress: bool = True) -> dict:
    """吸附三支路并联拓扑的 NUTS 拟合。返回结构与 `fit_top` **同构**。

    拓扑：`Z = Rs + [CPE ∥ Rct ∥ Z_ad]`，`Z_ad = R∥L` 吸附电感（6 参数）。
    `sigma`/`sigma_from_data`/`zmax_override` 的语义与 `fit_top` 完全一致
    （逐点 σ 含被留出点自身 → elpd 不作样本外证据；R21 先验尺度数据依赖）。
    `diffusion`（2026-11-20）：Randles A 型，Warpurg 与 Rct 串联；None 逐位不变。
    `include_L`（2026-11-20）：顶层串联 `jωL`；False（默认）逐位不变。
    """

    keys = adr_sampled_keys(diffusion, include_L)    # 提前校验 diffusion / include_L
    m = _adr_model(diffusion, include_L)

    def prior_fn(zmax, w_ref):
        return adr_prior_table(zmax, w_ref, diffusion, include_L)

    def znp(f_, p):
        w, w_ref = _omega_of(f_)
        return m.z_np(w, {k: float(_pval(p, k)) for k in m.names}, w_ref=w_ref)

    def zjax(omega, p, w_ref):
        return m.z_jax(omega, {k: _pval(p, k) for k in m.names}, w_ref=w_ref)

    # adr 是研究路径：不登记 CALL_SITES、不写 provenance（site=None）。
    return _fit_nuts(
        f, Z, prior_fn=prior_fn, keys=keys, zjax_fn=zjax, znp_fn=znp,
        site=None, n_warmup=n_warmup, n_samples=n_samples, seed=seed,
        num_chains=num_chains, target_accept=target_accept,
        max_tree_depth=max_tree_depth, sigma=sigma, sigma_floor=sigma_floor,
        sigma_from_data=sigma_from_data, zmax_override=zmax_override,
        init_values=init_values, progress=progress,
        extra=dict(branch="adr", layers=None))




# ---------------------------------------------------------------------------
# 任意拓扑（spec）采样：fit_top / fit_adr 之外的第三条路
# ---------------------------------------------------------------------------
# 元件 → 参数角色。角色决定先验，不决定正演（正演由 bm_topo 的树决定）。
_ELEM_ROLES = {
    "R":  ("R",),
    "C":  ("C",),            # 尺度依赖窗口，未标定 → 默认拒绝
    "Q":  ("Qa", "n"),       # 导纳系数，尺度依赖 n → 默认拒绝
    "Qw": ("Qw", "n"),       # 窗口幅值，尺度 = zmax
    "RL": ("R", "tau"),
    "W":  ("W",),
    "Wo": ("W", "tau"),
    "Ws": ("W", "tau"),
    "L":  ("L",),
}


def _walk_spec(node):
    if node.kind == "elem":
        yield node
        return
    for c in node.children:
        yield from _walk_spec(c)


def _param_roles(model):
    """spec 参数 → 语义角色；第一个串联 R 记为 'Rs'（先验尺度更窄）。"""
    first = model.root
    while first.kind == "series":
        first = first.children[0]
    rs_name = (first.params[0][0] if first.kind == "elem" and first.elem == "R"
               else None)
    roles = {}
    for node in _walk_spec(model.root):
        for i, item in enumerate(node.params):
            roles[item[0]] = _ELEM_ROLES[node.elem][i]
    if rs_name is not None:
        roles[rs_name] = "Rs"
    return roles


def topo_prior_table(model, zmax, w_ref, overrides=None):
    """按**角色**给先验，逐条对齐 `_prior_table` / `adr_prior_table`。

    对齐是刻意的：同一个电路无论走 fit_top、fit_adr 还是 fit_topo，先验都
    应该一样，否则三条路径的 elpd 不可比。

    `overrides`（可选）：{参数名: 分布 或 (zmax, w_ref)->分布}。
    """
    import numpyro.distributions as dist

    overrides = overrides or {}
    roles = _param_roles(model)
    t = {}
    for name in model.names:
        if name in overrides:
            v = overrides[name]
            t[name] = v(zmax, w_ref) if callable(v) else v
            continue
        r = roles[name]
        if r == "Rs":
            t[name] = dist.LogNormal(jnp.log(0.2 * zmax), 1.0)
        elif r in ("R", "W"):
            t[name] = dist.LogNormal(jnp.log(0.1 * zmax), 2.0)
        elif r == "Qw":
            t[name] = dist.LogNormal(jnp.log(zmax), 2.0)
        elif r == "n":
            t[name] = dist.Uniform(0.5, 1.0)
        elif r == "tau":
            t[name] = dist.LogNormal(jnp.log(1.0 / w_ref), 2.0)
        elif r == "L":
            t[name] = dist.LogNormal(jnp.log(1e-6), 2.0)
        else:
            raise NotImplementedError(
                f"参数 {name} 的角色 {r!r} 没有标定过的先验：C 的尺度依赖频率窗口、"
                f"Q 的尺度依赖 n，两者都不该拍脑袋给。要跑贝叶斯请显式传 "
                f"priors={{{name!r}: lambda zmax, w_ref: ...}}，"
                f"或者用 Qw（窗口幅值）/ 令 n=1 表达。")
    return t


def fit_topo(f, Z, spec, *, model=None, priors=None,
             n_warmup: int = 600, n_samples: int = 1200, seed: int = 0,
             num_chains: int = 4, target_accept: float = 0.9,
             max_tree_depth: int = 10, sigma=None, sigma_floor: float = 0.0,
             sigma_from_data: bool = False, zmax_override: float | None = None,
             init_values: dict | None = None, progress: bool = True) -> dict:
    """任意电路串的 NUTS 拟合（与 `fit_top` / `fit_adr` 同一引擎、同构返回）。

    例：
        fit_topo(f, Z, 'R + (Qw|(R + RL)) + W')

    白名单是**元件**而不是**拓扑**：R / Qw / RL / W / Wo / Ws / L 可以任意串并
    联组合；C / Q 因先验尺度没标定默认拒绝（见 `topo_prior_table`）。

    研究路径：不登记 `CALL_SITES`、不写 provenance（`site=None`），身份链只认
    `bm_core.fit` 与 `bm_top.fit_top`。
    """
    m = model if model is not None else TOPO.compile_spec(spec)
    keys = tuple(m.names)

    def prior_fn(zmax, w_ref):
        return topo_prior_table(m, zmax, w_ref, priors)

    def znp(f_, p):
        w, w_ref = _omega_of(f_)
        return m.z_np(w, {k: float(p[k]) for k in keys}, w_ref=w_ref)

    def zjax(omega, p, w_ref):
        return m.z_jax(omega, {k: p[k] for k in keys}, w_ref=w_ref)

    return _fit_nuts(
        f, Z, prior_fn=prior_fn, keys=keys, zjax_fn=zjax, znp_fn=znp,
        site=None, n_warmup=n_warmup, n_samples=n_samples, seed=seed,
        num_chains=num_chains, target_accept=target_accept,
        max_tree_depth=max_tree_depth, sigma=sigma, sigma_floor=sigma_floor,
        sigma_from_data=sigma_from_data, zmax_override=zmax_override,
        init_values=init_values, progress=progress,
        extra=dict(branch="spec", layers=None, spec=m.spec,
                   param_names=keys, roles=_param_roles(m)))


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
