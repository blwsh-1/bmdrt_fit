# -*- coding: utf-8 -*-
"""L1 正演对拍：面板 circuit_builder（bm_topo）↔ 内核 bm_core.model_z。

为什么先做 L1
-------------
两边对同一条谱的判定是否可信，取决于两边算出的阻抗是否是同一条曲线。
L1 是唯一能给出"逐位相等"证据的层：同一电路、同一组参数、同一频率网格，
两套实现的 Z(ω) 必须一致到浮点误差（默认相对 1e-12）。

覆盖的翻译点（方案里的 S2，历史上出过真错）
-------------------------------------------
    面板 W   （半无限 σ/√jw）        ↔ 内核 Aw            (bm_diff.z_winf)
    面板 Wo  （coth: Rw·coth(z)/z）  ↔ 内核 Rwo + tauD    (bm_diff.z_wopen)
    面板 Ws  （tanh: Rw·tanh(z)/z）  ↔ 内核 Rws + tauD    (bm_diff.z_wshort)
    面板 R‖Q （导纳系数 Q0, n）      ↔ 内核 HN 分量 w,τ,φ,ζ=1，τ=(R·Q0)^(1/n)
    面板 R‖C （理想电容 C）          ↔ 内核 HN 分量 w,τ=R·C,φ=1,ζ=1
    面板 L   （jωL）                 ↔ 内核 p["L"]

用法
----
    python tools/parity_check.py
    python tools/parity_check.py --out reports/parity_L1.md
    python tools/parity_check.py --tol 1e-12 --draws 3

退出码：0 全过；1 有失败（失败项即 P0 候选）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'panel')]

import numpy as np                      # noqa: E402
import bm_core                          # noqa: E402
import circuit_builder                  # noqa: E402
import spectrum_metrics                 # noqa: E402
import bm_experiments as E              # noqa: E402
from fit_engine import _resid_quality   # noqa: E402  面板侧的指标实现


# ---------------------------------------------------------------------------
# 抽象电路：不含任何一方的命名，由两个适配器各自翻译
#   arcs: [{'kind':'Q', 'R':R, 'n':n, 'tau':τ} | {'kind':'C', 'R':R, 'C':C}]
#   diff: None | ('W', A) | ('Wo', Rw, tau) | ('Ws', Rw, tau)
#   ind:  None | L
# ---------------------------------------------------------------------------
def make_cases(rng):
    def q_arc():
        n = float(rng.uniform(0.55, 0.95))
        tau = float(10 ** rng.uniform(-2.5, 2.5))
        return {'kind': 'Q', 'R': float(rng.uniform(1.0, 80.0)), 'n': n, 'tau': tau}

    def c_arc():
        return {'kind': 'C', 'R': float(rng.uniform(1.0, 80.0)),
                'C': float(10 ** rng.uniform(-5, -3))}

    def add(name, arcs, diff=None, ind=None, note=''):
        return dict(name=name, rs=float(rng.uniform(0.1, 3.0)), arcs=arcs,
                    diff=diff, ind=ind, note=note)

    return [
        add('K1 ZARC', [q_arc()]),
        add('K2 ZARC', [q_arc(), q_arc()]),
        add('K3 ZARC', [q_arc(), q_arc(), q_arc()]),
        add('K1 RC', [c_arc()], note='n=1 的理想电容'),
        add('K1 ZARC + L', [q_arc()], ind=float(10 ** rng.uniform(-7, -5.5))),
        add('K1 ZARC + W', [q_arc()], diff=('W', float(rng.uniform(10, 300))),
            note='面板 W ↔ 内核 Aw'),
        add('K1 ZARC + Wo', [q_arc()],
            diff=('Wo', float(rng.uniform(5, 80)), float(10 ** rng.uniform(-2, 2)))),
        add('K1 ZARC + Ws', [q_arc()],
            diff=('Ws', float(rng.uniform(5, 80)), float(10 ** rng.uniform(-2, 2))),
            note='面板 Ws ↔ 内核 Wshort'),
        add('K2 ZARC + Wo + L', [q_arc(), q_arc()],
            diff=('Wo', float(rng.uniform(5, 60)), float(10 ** rng.uniform(-2, 1))),
            ind=float(10 ** rng.uniform(-7, -5.5))),
        add('K2 ZARC + Ws', [q_arc(), q_arc()],
            diff=('Ws', float(rng.uniform(5, 60)), float(10 ** rng.uniform(-2, 2)))),
    ]


# ---------------------------------------------------------------------------
# 适配器 1：面板
# ---------------------------------------------------------------------------
def panel_spec(case):
    s = 'R'
    for a in case['arcs']:
        s += ' + (R|Q)' if a['kind'] == 'Q' else ' + (R|C)'
    if case['diff']:
        s += ' + ' + case['diff'][0]
    if case['ind'] is not None:
        s += ' + L'
    return s


def panel_inputs(case):
    """返回 (model, p, spec)。

    按「spec 的元素出现顺序」生成 (前缀, 值) 序列，再与 param_names 逐位对齐。
    不用元素编号 k 反推——k 随遍历顺序变化，靠猜必然错位。
    """
    spec = panel_spec(case)
    m = circuit_builder.build_circuit(spec)
    seq = [('R', case['rs'])]
    for a in case['arcs']:
        if a['kind'] == 'Q':
            seq += [('R', a['R']), ('Q', a['tau'] ** a['n'] / a['R']), ('n', a['n'])]
        else:
            seq += [('R', a['R']), ('C', a['C'])]
    d = case['diff']
    if d:
        if d[0] == 'W':
            seq += [('sigma', d[1])]
        elif d[0] == 'Wo':
            seq += [('Rw', d[1]), ('taud', d[2])]
        elif d[0] == 'Ws':
            seq += [('Rws', d[1]), ('taus', d[2])]
    if case['ind'] is not None:
        seq += [('L', case['ind'])]

    names = list(m['param_names'])
    if len(names) != len(seq):
        raise ValueError(f'参数数不符：面板 {names} vs 期望 {[s[0] for s in seq]}（{spec}）')
    vals = []
    for nm, (pref, v) in zip(names, seq):
        if not nm.startswith(pref):
            raise ValueError(f'第 {len(vals)+1} 个参数名 {nm} 与期望前缀 {pref} 不符'
                             f'（{spec}，names={names}）')
        vals.append(float(v))
    return m, np.array(vals, float), spec


# ---------------------------------------------------------------------------
# 适配器 2：内核
# ---------------------------------------------------------------------------
def core_inputs(case):
    arcs = case['arcs']
    Rs = np.array([a['R'] for a in arcs], float)
    tau = np.array([a['R'] * a['C'] if a['kind'] == 'C' else a['tau'] for a in arcs])
    phi = np.array([1.0 if a['kind'] == 'C' else a['n'] for a in arcs])
    W = float(Rs.sum())
    p = dict(R_inf=case['rs'], W=W, pi=Rs / W, tau=tau, phi=phi,
             zeta=np.ones(len(arcs)))
    d = case['diff']
    if d:
        if d[0] == 'W':
            p['Aw'] = d[1]
        elif d[0] == 'Wo':
            p['Rwo'], p['tauD'] = d[1], d[2]
        elif d[0] == 'Ws':
            p['Rws'], p['tauD'] = d[1], d[2]
    if case['ind'] is not None:
        p['L'] = case['ind']
    return p


# ---------------------------------------------------------------------------
# 对拍
# ---------------------------------------------------------------------------
def compare(case, f, tol):
    m, p_panel, spec = panel_inputs(case)
    zp = m['z'](2 * np.pi * f, p_panel)
    zc = bm_core.model_z(f, core_inputs(case), include_L=True)
    rel = np.abs(zp - zc) / np.maximum(np.abs(zc), 1e-300)
    i = int(np.argmax(rel))
    return dict(spec=spec, ok=bool(rel[i] < tol), max_rel=float(rel[i]),
                f_at=float(f[i]), panel_names=list(m['param_names']), rel=rel)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--layer', choices=['L1', 'L2', 'all'], default='all')
    ap.add_argument('--all', action='store_true', help='等价于 --layer all')
    ap.add_argument('--tol', type=float, default=1e-12)
    ap.add_argument('--draws', type=int, default=3)
    ap.add_argument('--out', default='')
    ap.add_argument('--fmin', type=float, default=1e-2)
    ap.add_argument('--fmax', type=float, default=1e5)
    ap.add_argument('--points', type=int, default=48)
    a = ap.parse_args()

    parts, fails = [], 0
    if a.layer in ('L1', 'all'):
        t, nf = run_l1(a)
        parts.append(t)
        fails += nf
    if a.layer in ('L2', 'all'):
        t, nf = run_l2(a)
        parts.append(t)
        fails += nf

    text = '\n\n---\n\n'.join(parts) + '\n'
    print(text)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding='utf-8')
    return 1 if fails else 0


# ---------------------------------------------------------------------------
# L1
# ---------------------------------------------------------------------------
def run_l1(a):
    f = np.logspace(np.log10(a.fmin), np.log10(a.fmax), a.points)
    rows, fails = [], 0
    for d in range(a.draws):
        for case in make_cases(np.random.default_rng(20261203 + d)):
            r = compare(case, f, a.tol)
            fails += 0 if r['ok'] else 1
            rows.append((d, case, r))

    lines = ['# L1 正演对拍 · 面板 `circuit_builder` ↔ 内核 `bm_core.model_z`', '',
             f'- 频率网格：{a.fmin:g}–{a.fmax:g} Hz，{a.points} 点（等比）',
             f'- 判定：相对误差 < {a.tol:g}',
             f'- 用例：{len(rows)}（{a.draws} 组随机参数 × 10 种电路）；失败 {fails}', '',
             '| # | 用例 | 面板 spec | 最大相对误差 | 出现在 f/Hz | 结果 |',
             '|---|---|---|---|---|---|']
    for i, (d, case, r) in enumerate(rows, 1):
        lines.append(f"| {i} | {case['name']} (d{d}) | `{r['spec']}` | "
                     f"{r['max_rel']:.3e} | {r['f_at']:.3g} | "
                     f"{'PASS' if r['ok'] else '**FAIL**'} |")

    lines += ['', '## 参数名映射', '']
    seen = set()
    for _, case, r in rows:
        key = tuple(r['panel_names'])
        if key in seen:
            continue
        seen.add(key)
        core = 'R_inf/W/pi/tau/phi/zeta'
        if case['diff']:
            core += {'W': ' + Aw', 'Wo': ' + Rwo/tauD', 'Ws': ' + Rws/tauD'}[case['diff'][0]]
        if case['ind'] is not None:
            core += ' + L'
        lines.append(f"- `{r['spec']}` → 面板 `{list(key)}` ；内核 `{core}`")
    return '\n'.join(lines), fails


# ---------------------------------------------------------------------------
# L2 指标：同一组 (f, Z, Zm) → 面板 _resid_quality vs 内核 spectrum_metrics.metrics
# ---------------------------------------------------------------------------
def l2_cases(rng):
    """三形态残差：白噪声 / 低频结构偏差 / 高频单点尖刺。"""
    f = np.logspace(-2, 5, 40)
    p = dict(R_inf=1.2, W=40.0, pi=np.array([1.0]), tau=np.array([1e-2]),
             phi=np.array([0.8]), zeta=np.ones(1), L=2e-7)
    Z = bm_core.model_z(f, p, include_L=True)
    n = Z.size
    out = []

    e = (rng.normal(size=n) + 1j * rng.normal(size=n)) * 0.01 * np.abs(Z)
    out.append(('白噪声 1%', Z + e))

    bias = 0.03 * np.abs(Z) * np.cos(np.linspace(0, 6 * np.pi, n))
    out.append(('低频结构偏差', Z + bias * (1 + 0.5j)))

    spike = np.zeros(n, complex)
    spike[0] = 0.15 * abs(Z[0])
    out.append(('高频单点尖刺', Z + spike))
    return f, Z, out


def run_l2(a):
    rng = np.random.default_rng(20261203)
    f, Z, cases = l2_cases(rng)
    rows, fails = [], 0
    for name, Zm in cases:
        rwp, rwp_w, acf_p = _resid_quality(Zm, Z)
        k = spectrum_metrics.metrics(f, Z, Zm)
        ratio = rwp_w / k['rms_rel'] if k['rms_rel'] else float('nan')
        d_acf = abs(acf_p - k['acf'])
        ok = (abs(ratio - np.sqrt(2)) < 1e-12) and (d_acf < 1e-12)
        fails += 0 if ok else 1
        rows.append((name, rwp, rwp_w, k['rms_rel'], ratio, acf_p, k['acf'], d_acf, ok))

    lines = ['# L2 指标对拍 · 面板 `_resid_quality` ↔ 内核 `spectrum_metrics.metrics`', '',
             '- 同一组 (f, Z, Zm)，两边各算一次',
             '- 判定：`rwp_w / rms_rel ≡ √2`（谱文件逐点分母口径不同，非 bug，'
             '`spectrum_metrics` 已注明），`acf` 逐位相等', '',
             '| 残差形态 | 面板 rwp（不加权） | 面板 rwp_w | 内核 rms_rel | rwp_w/rms_rel | '
             '面板 acf | 内核 acf | 结果 |',
             '|---|---|---|---|---|---|---|---|']
    for (name, rwp, rwp_w, rms_rel, ratio, acf_p, acf_k, d2, ok) in rows:
        lines.append(f"| {name} | {rwp:.4f}% | {rwp_w:.4f}% | {rms_rel:.4f}% | "
                     f"{ratio:.6f} | {acf_p:.4f} | {acf_k:.4f} | "
                     f"{'PASS' if ok else '**FAIL**'} |")

    lines += ['', '## 结论与登记', '',
              f'- `acf` 两边逐位相等（最大差 {max(r[7] for r in rows):.1e}）；'
              f'`rwp_w/rms_rel` 恒为 √2（偏差 < 1e-12）。',
              '- **P2 · 同名不同量**：面板 `rwp_w` 与内核 `rms_rel` 差 √2，两个数都叫'
              '"相对残差"。比值型门槛（`1.5×`）不受影响；**绝对阈值**（`ADOPT_DELTA=0.3` 个百分点、'
              'README 里的"Rwp<2%"之类）会受 √2 影响，跨引擎引用时必须换算。',
              '- **P2 · 面板多算一个 `rwp`（不加权）**，内核无对应量；注释自述"只作展示"，'
              '但结果表并列两个 Rwp，B3 需核对前端标签是否会把不加权值当结论读。',
              '- **P2 · 重复实现**：`_acf_max` 是 `bm_experiments.acf_max` 的逐行拷贝，'
              '同式不同源，应改为 import。']
    return '\n'.join(lines), fails


if __name__ == '__main__':
    raise SystemExit(main())
