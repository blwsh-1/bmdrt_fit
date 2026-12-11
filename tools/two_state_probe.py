"""两状态变量一般式（书 p.59 式4.3.2）离线探针。

目的：验证「一个被压扁/展宽的弧，背后是两个耦合状态变量」能否在
**与 K2 相同的自由度（7 参数）** 下同时匹配 MoO3-1V 的弧顶与两翼。

公式（曹楚南、张鉴清《电化学阻抗谱导论》p.59 式4.3.2）：

    Y_F = 1/R_t + (A + jωB)/(D − ω² + jωT)

稳定性要求（书 p.41）：D>0、T>0、T² ≥ 4D。

总阻抗（法拉第导纳与双电层电容并联，再串 Rs）：

    Z = Rs + 1/(Y_F + jωC_dl)

无量纲化（ω0 = 2π·f_geo，x = ω/ω0）：
    D  = D'·ω0²,  T = T'·ω0,  A = A'·ω0²/Rt,  B = B'·ω0/Rt,
    C_dl = C'/(Rt·ω0)
→  Z = Rs + Rt / [1 + (A'+jxB')/(D'−x²+jxT') + jxC']

参数化（7 个，与 K2 相同）：
    Rs, Rt, C', A', B', D', T'
    D' = exp(d)；T' = 2√D'·exp(u)，u≥0 ⇒ 恒满足 T²≥4D；
    A' = −exp(a)，B' = −exp(b)（本谱纯容抗，取 B<0）

用法：
    python tools/two_state_probe.py                 # MoO3-1V 单条
    python tools/two_state_probe.py --bench 1 42    # 基准批量
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

warnings.filterwarnings("ignore")

PANEL = Path(r"D:/bmdrt_fit/panel")
if str(PANEL) not in sys.path:
    sys.path.insert(0, str(PANEL))


# --------------------------------------------------------------------------
# 模型
# --------------------------------------------------------------------------
def z_two_state(f, p, rt_scale=1.0):
    """两状态变量一般式的总阻抗。

    p = [Rs, Rt, C', a, b, d, u]（原始参数，未经 exp 变换的为 Rs/Rt/C'）
    """
    Rs, Rt, Cp, a, b, d, u = p
    w = 2 * np.pi * np.asarray(f, float)
    x = w / (2 * np.pi)  # 因为 ω0 取的是角频率参考，x = f/f_ref
    # 上面的归一化在下面用统一 ω0 重做，这里只保留接口占位
    raise NotImplementedError


class TwoState:
    """两状态变量元件（含 Rs、C_dl），全部无量纲化。"""

    nparam = 7
    names = ("Rs", "Rt", "Cdl", "A", "B", "D", "T")

    def __init__(self, f, z):
        f = np.asarray(f, float)
        self.f_ref = float(np.exp(np.mean(np.log(f))))  # 几何平均
        self.w0 = 2 * np.pi * self.f_ref
        zre = np.asarray(z, float).real
        zabs = np.abs(z)
        self.rs_lo = max(0.0, float(np.min(zre)) * 0.2)
        self.rs_hi = max(1e-6, float(np.min(zre)) * 3.0)
        self.rt_lo = max(1e-6, float(np.ptp(zre)) * 0.05)
        self.rt_hi = max(self.rt_lo * 10, float(np.ptp(zre)) * 20.0)
        self.z_lo = max(1e-6, float(np.min(zabs)))
        self.z_hi = float(np.max(zabs))

    # ---- 参数打包/解包 ---------------------------------------------------
    def unpack(self, q):
        Rs, Rt, Cp, a, b, d, u = q
        Dp = np.exp(d)
        Tp = 2.0 * np.sqrt(Dp) * np.exp(u)
        Ap = -np.exp(a)
        Bp = -np.exp(b)
        return Rs, Rt, Cp, Ap, Bp, Dp, Tp

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, -20.0, -20.0, -25.0, -12.0, 0.0]
        hi = [self.rs_hi, self.rt_hi, 20.0, 10.0, 10.0, 18.0, 8.0]
        return np.array(lo, float), np.array(hi, float)

    def init(self, z):
        zre = np.asarray(z, float).real
        Rs0 = max(self.rs_lo * 1.01, float(np.min(zre)))
        Rp0 = max(self.rt_lo * 1.01, float(zre.max() - Rs0))
        Rt0 = Rp0 / 2.0
        # 让高频弧峰落在最高频量级附近
        C0 = 1.0
        return np.array([Rs0, Rt0, C0, -1.0, -1.0, 0.0, 0.5], float)

    # ---- 阻抗 ------------------------------------------------------------
    def z(self, f, q):
        Rs, Rt, Cp, Ap, Bp, Dp, Tp = self.unpack(q)
        w = 2 * np.pi * np.asarray(f, float)
        x = w / self.w0
        den = (Dp - x**2) + 1j * x * Tp
        # 防止极端情况下分母过小
        den = np.where(np.abs(den) < 1e-30, 1e-30 + 0j, den)
        y = 1.0 + (Ap + 1j * x * Bp) / den + 1j * x * Cp
        return Rs + Rt / y

    # ---- 物理派生量 ------------------------------------------------------
    def derived(self, q):
        Rs, Rt, Cp, Ap, Bp, Dp, Tp = self.unpack(q)
        Rp = Rt / (1.0 + Ap / Dp)          # 式(4.3.3) 低频极化电阻
        disc = Tp**2 - 4 * Dp
        if disc >= 0:
            r1 = (-Tp + np.sqrt(disc)) / 2.0
            r2 = (-Tp - np.sqrt(disc)) / 2.0
            tau1 = -1.0 / r1 if r1 != 0 else np.inf
            tau2 = -1.0 / r2 if r2 != 0 else np.inf
        else:
            tau1 = tau2 = np.nan
        return dict(Rs=Rs, Rt=Rt, Cdl=Cp / (Rt * self.w0), Rp=Rp,
                    A=Ap, B=Bp, D=Dp, T=Tp,
                    tau1=tau1 * 1.0 / self.w0, tau2=tau2 * 1.0 / self.w0,
                    disc=disc, T2_over_4D=Tp**2 / (4 * Dp))


def fit_two_state(f, z, n_starts=16, seed=7, w=None, model_cls=None):
    model_cls = model_cls or TwoState
    m = model_cls(f, z)
    z = np.asarray(z, complex)
    if w is None:
        w = 1.0 / np.maximum(np.abs(z), 1e-3)

    def resid(q):
        r = (m.z(f, q) - z) * w
        return np.concatenate([r.real, r.imag])

    lo, hi = m.bounds()
    base = m.init(z)
    rng = np.random.default_rng(seed)
    best = None
    for k in range(n_starts):
        if k == 0:
            q0 = base.copy()
        else:
            # 对数正态扰动：对"尺度类"参数（Rt, C, |A|, |B|, D, T）更合理
            off = len(base) - 7  # TwoStateCPE 在前面多插了 n_cpe
            pert = np.exp(rng.normal(0, 0.8, size=len(base)))
            q0 = base * pert
            q0[0] = base[0] * np.exp(rng.normal(0, 0.15))       # Rs 扰动小些
            q0[5 + off] = base[5 + off] + rng.normal(0, 3.0)    # d
            q0[6 + off] = abs(base[6 + off] + rng.normal(0, 1.0))  # u≥0
        q0 = np.clip(q0, lo + 1e-9, hi - 1e-9)
        try:
            sol = least_squares(resid, q0, bounds=(lo, hi), max_nfev=4000,
                                xtol=1e-10, ftol=1e-10, gtol=1e-10)
        except Exception:
            continue
        if best is None or sol.cost < best.cost:
            best = sol
    if best is None:
        return None
    q = best.x
    zm = m.z(f, q)
    rwp = float(np.sqrt(np.mean((np.abs(zm - z) * w) ** 2)) * 100)
    # 标准误
    n = 2 * len(z)
    k = len(q)
    se = {}
    try:
        J = best.jac
        C = np.linalg.inv(J.T @ J)
        s2 = 2.0 * float(best.cost) / max(n - k, 1)
        for i, nm in enumerate(m.names):
            se[nm] = float(np.sqrt(abs(C[i, i]) * s2) / max(abs(q[i]), 1e-30))
    except Exception:
        pass
    return dict(q=q, zmodel=zm, rwp_w=rwp, cost=float(best.cost),
                rel_se=se, derived=m.derived(q), nfev=int(best.nfev),
                n_starts=n_starts)


# --------------------------------------------------------------------------
# 变体：把 C_dl 换成 CPE（多一个指数 n，8 参数）
# --------------------------------------------------------------------------
class TwoStateCPE(TwoState):
    """书 p.75：高频第一条容抗弧一般是 R_p·C_dl 复合元件；
    实际电极常呈 CPE 行为。这里把 C_dl 换成 Q，检验两个离散 τ 是否
    因为缺"分布宽度"才输给 K2 的贴界 n1。"""
    nparam = 8
    names = ("Rs", "Rt", "Cdl", "n_cpe", "A", "B", "D", "T")

    def unpack(self, q):
        Rs, Rt, Cp, nc, a, b, d, u = q
        Dp = np.exp(d)
        Tp = 2.0 * np.sqrt(Dp) * np.exp(u)
        Ap = -np.exp(a)
        Bp = -np.exp(b)
        return Rs, Rt, Cp, nc, Ap, Bp, Dp, Tp

    def bounds(self):
        lo = [self.rs_lo, self.rt_lo, -20.0, 0.30, -20.0, -25.0, -12.0, 0.0]
        hi = [self.rs_hi, self.rt_hi, 20.0, 1.00, 10.0, 10.0, 18.0, 8.0]
        return np.array(lo, float), np.array(hi, float)

    def init(self, z):
        return np.insert(super().init(z), 3, 0.85)

    def z(self, f, q):
        Rs, Rt, Cp, nc, Ap, Bp, Dp, Tp = self.unpack(q)
        w = 2 * np.pi * np.asarray(f, float)
        x = w / self.w0
        den = (Dp - x**2) + 1j * x * Tp
        den = np.where(np.abs(den) < 1e-30, 1e-30 + 0j, den)
        y = 1.0 + (Ap + 1j * x * Bp) / den + Cp * (1j * x)**nc
        return Rs + Rt / y

    def derived(self, q):
        Rs, Rt, Cp, nc, Ap, Bp, Dp, Tp = self.unpack(q)
        Rp = Rt / (1.0 + Ap / Dp)
        disc = Tp**2 - 4 * Dp
        if disc >= 0:
            r1 = (-Tp + np.sqrt(disc)) / 2.0
            r2 = (-Tp - np.sqrt(disc)) / 2.0
            tau1 = (-1.0 / r1) / self.w0 if r1 != 0 else np.inf
            tau2 = (-1.0 / r2) / self.w0 if r2 != 0 else np.inf
        else:
            tau1 = tau2 = np.nan
        return dict(Rs=Rs, Rt=Rt, Cdl=Cp, Rp=Rp, A=Ap, B=Bp, D=Dp, T=Tp,
                    tau1=tau1, tau2=tau2, disc=disc,
                    T2_over_4D=Tp**2 / (4 * Dp), n_cpe=nc)


# --------------------------------------------------------------------------
# 对比
# --------------------------------------------------------------------------
def band_resid(f, z, zm):
    """与面板 _band_resid 同口径：按 log f 三分位切低/中/高。"""
    f = np.asarray(f, float)
    lf = np.log10(f)
    q1, q2 = np.quantile(lf, [1 / 3, 2 / 3])
    out = {}
    for name, sel in (("low", lf <= q1), ("mid", (lf > q1) & (lf <= q2)),
                      ("high", lf > q2)):
        if sel.sum() == 0:
            out[name] = float("nan")
            continue
        rel = np.abs(zm[sel] - z[sel]) / np.maximum(np.abs(z[sel]), 1e-30)
        out[name] = float(np.sqrt(np.mean(rel**2)) * 100)
    return out


def arc_peak(f, zm):
    i = int(np.argmax(-np.asarray(zm).imag))
    return float(-np.asarray(zm).imag[i]), float(f[i])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", nargs=2, type=int, metavar=("START", "END"))
    ap.add_argument("--n-starts", type=int, default=16)
    args = ap.parse_args()

    from fit_engine import fit_one, MODELS

    # ---- 数据源 ----------------------------------------------------------
    if args.bench:
        rows = list(__import__("csv").DictReader(
            open(r"D:/LS拟合绿色版/bench_42_cases.csv", encoding="utf-8-sig")))
        groups = {}
        for x in rows:
            groups.setdefault(int(x["case"]), []).append(x)
        cases = [c for c in sorted(groups) if args.bench[0] <= c <= args.bench[1]]
        src = "bench_42"
    else:
        d = json.load(open(r"D:/bmdrt_fit/panel/workspace/state.json", encoding="utf-8"))
        r = d["results"]["MoO3-环氧化-1V"]
        cases = ["MoO3"]
        src = "MoO3"

    out_rows = []
    for cid in cases:
        if src == "MoO3":
            d = json.load(open(r"D:/bmdrt_fit/panel/workspace/state.json", encoding="utf-8"))
            r = d["results"]["MoO3-环氧化-1V"]
            f = np.asarray(r["f"], float)
            z = np.array(r["z"], float) + 1j * np.array(r["zi"], float)
            o = np.argsort(f)
            f, z = f[o], z[o]
            K_true = None
        else:
            g = groups[cid]
            f = np.array([float(x["f_Hz"]) for x in g], float)
            z = (np.array([float(x["Zre_ohm"]) for x in g], float)
                 + 1j * np.array([float(x["Zim_ohm"]) for x in g], float))
            o = np.argsort(f)
            f, z = f[o], z[o]
            K_true = int(g[0]["K_true"])

        w = 2 * np.pi * f
        wt = 1.0 / np.maximum(np.abs(z), 1e-3)
        res = {}

        # 参考：K1 / K2（面板引擎，同权重同起点数）
        for mdl in ("V-K1-ZARC", "V-K2-ZARC"):
            r0 = fit_one(w, z, mdl, n_starts=args.n_starts, seed=7)
            zm = np.asarray(r0["zmodel"], complex).ravel()
            res[mdl] = dict(
                rwp=float(np.sqrt(np.mean((np.abs(zm - z) * wt) ** 2)) * 100),
                band=band_resid(f, z, zm), peak=arc_peak(f, zm),
                k=int(r0.get("k_free") or np.size(r0["p"])),
                se=r0.get("rel_se") or {}, zm=zm)

        # 两状态变量
        r2 = fit_two_state(f, z, n_starts=args.n_starts, seed=7, w=wt)
        r3 = fit_two_state(f, z, n_starts=args.n_starts, seed=7, w=wt,
                           model_cls=TwoStateCPE)
        if r2 is not None:
            res["TwoState"] = dict(
                rwp=r2["rwp_w"], band=band_resid(f, z, r2["zmodel"]),
                peak=arc_peak(f, r2["zmodel"]), k=TwoState.nparam,
                se=r2["rel_se"], zm=r2["zmodel"], derived=r2["derived"])

        if r3 is not None:
            res["TwoStateCPE"] = dict(
                rwp=r3["rwp_w"], band=band_resid(f, z, r3["zmodel"]),
                peak=arc_peak(f, r3["zmodel"]), k=TwoStateCPE.nparam,
                se=r3["rel_se"], zm=r3["zmodel"], derived=r3["derived"])

        # 观测弧顶
        obs_peak, obs_f = arc_peak(f, z)
        print(f"\n{'='*78}")
        print(f"case {cid}   K_true={K_true}   n={len(f)} 点   实测弧顶 "
              f"{obs_peak:.2f} Ω @ {obs_f:.1f} Hz")
        print(f"{'模型':<10}{'k':>4}{'Rwp%':>9}{'低':>8}{'中':>8}{'高':>8}"
              f"{'弧顶Ω':>9}{'峰频Hz':>10}")
        for name in ("V-K1-ZARC", "V-K2-ZARC", "TwoState", "TwoStateCPE"):
            if name not in res:
                continue
            v = res[name]
            b = v["band"]
            print(f"{name:<10}{v['k']:>4}{v['rwp']:>9.3f}{b['low']:>8.2f}"
                  f"{b['mid']:>8.2f}{b['high']:>8.2f}{v['peak'][0]:>9.2f}"
                  f"{v['peak'][1]:>10.1f}")
        if "TwoState" in res:
            dv = res["TwoState"]["derived"]
            print(f"  TwoState 派生: Rs={dv['Rs']:.3f}  Rt={dv['Rt']:.3f} "
                  f"Rp={dv['Rp']:.3f}  tau1={dv['tau1']:.4g}s "
                  f"tau2={dv['tau2']:.4g}s  T²/4D={dv['T2_over_4D']:.3f}")
            se = res["TwoState"]["se"]
            worst = max(se.items(), key=lambda kv: kv[1]) if se else ("-", 0)
            print(f"  最差标准误: {worst[0]} ±{worst[1]*100:.0f}%")
            print("  全部 rel_se: " + ", ".join(
                f"{k}={v*100:.0f}%" for k, v in se.items()))
        if "TwoStateCPE" in res:
            dv = res["TwoStateCPE"]["derived"]
            se = res["TwoStateCPE"]["se"]
            worst = max(se.items(), key=lambda kv: kv[1]) if se else ("-", 0)
            print(f"  TwoStateCPE: n_cpe={dv['n_cpe']:.3f} Rp={dv['Rp']:.3f} "
                  f"tau1={dv['tau1']:.4g}s tau2={dv['tau2']:.4g}s "
                  f"T²/4D={dv['T2_over_4D']:.3f} 最差se={worst[0]}±{worst[1]*100:.0f}%")
        out_rows.append(dict(case=cid, K_true=K_true,
                             detail={k: {kk: vv for kk, vv in v.items()
                                         if kk != "zm"}
                                     for k, v in res.items()}))

    if args.bench:
        p = Path(r"D:/bmdrt_fit/panel/workspace/_two_state_bench.json")
        p.write_text(json.dumps(out_rows, ensure_ascii=False, default=str,
                                indent=1), encoding="utf-8")
        print(f"\n明细已存 {p}")


if __name__ == "__main__":
    main()
