# -*- coding: utf-8 -*-
"""T03：Bayesian 采样诊断是否贯通结果链路（离线，低预算采样）。"""
import sys
import traceback
from pathlib import Path

import numpy as np

PANEL = Path(__file__).resolve().parent.parent / "panel"
sys.path.insert(0, str(PANEL.parent))
sys.path.insert(0, str(PANEL))

import fit_engine  # noqa: E402

R = []


def rec(tid, verdict, detail):
    R.append((tid, verdict, detail))
    print(f"\n===== {tid} :: {verdict} =====\n{detail}", flush=True)


def zarc(f, Rs=10.0, Rct=50.0, Q=1e-4, n=0.9):
    w = 2 * np.pi * np.asarray(f, float)
    zq = 1.0 / (Q * (1j * w) ** n)
    return Rs + (Rct * zq) / (Rct + zq)


F = np.logspace(-2, 4, 60)
Z = zarc(F)

try:
    # 1) 内核层：bm_top.fit_adr 原生返回里到底有什么诊断
    fit_engine._ensure_bmd_root()
    import bm_top
    kw = dict(n_warmup=40, n_samples=40, num_chains=1, seed=0, progress=False)
    res = bm_top.fit_adr(F, Z, **kw)
    native_keys = sorted(res.keys())
    diag_native = {k: res.get(k) for k in native_keys
                   if any(s in k.lower() for s in
                          ("rhat", "ess", "diverg", "n_eff", "note", "warning"))}

    # 2) 引擎层：fit_spectrum(engine='bayes') 的 fits/dec 里还剩什么
    out = fit_engine.fit_spectrum(
        F, Z.real, Z.imag, models=["T15_bmdrt_adr"], engine="bayes",
        bayes=dict(n_warmup=40, n_samples=40, num_chains=1, seed=0))
    fits = out.get("fits") or {}
    per_fit_keys = {m: sorted(v.keys()) for m, v in fits.items()}
    diag_in_fits = {m: {k: v.get(k) for k in v
                        if any(s in str(k).lower() for s in
                               ("rhat", "ess", "diverg", "n_eff"))}
                    for m, v in fits.items()}
    dec_keys = sorted((out.get("dec") or {}).keys())
    chosen = (out.get("dec") or {}).get("chosen")
    rmse_rank = [(r.get("model"), r.get("rmse")) for r in
                 (out.get("dec") or {}).get("ranking") or []]

    # 3) 服务层：_run_fit_inner 组装 fit_rows 时取哪些字段（源码口径复算）
    row_fields = ("model", "rmse", "k", "bic", "rwp", "rwp_w", "acf",
                  "params", "rel_se", "corr_top")
    sample_row = fits.get(chosen) or {}
    row_has_diag = any(f in sample_row for f in row_fields
                       if any(s in f.lower() for s in ("rhat", "ess", "diverg")))

    detail = (
        f"低预算采样配置：n_warmup=40 n_samples=40 num_chains=1\n"
        f"1) bm_top.fit_adr 原生返回键 = {native_keys}\n"
        f"   其中诊断字段 = {diag_native}\n"
        f"2) fit_engine.fit_spectrum(bayes) 每个候选的键 = {per_fit_keys}\n"
        f"   候选内诊断字段 = {diag_in_fits}\n"
        f"   dec 键 = {dec_keys}\n"
        f"   chosen = {chosen}；ranking（模型,rmse）= {rmse_rank}\n"
        f"3) server._run_fit_inner 组装结果行只取 {row_fields}，"
        f"其中不含任何采样诊断字段 = {not row_has_diag}\n"
        f"结论口径：内核有诊断 → 引擎层 _bayes_na_one(fit_engine.py:1555-1557)"
        f"只透传 elpd，rhat/ESS/divergences 被丢弃 → 服务层/快照/导出均无从显示；"
        f"低预算任务仅按 RMSE 排名参与采纳。"
    )
    lost = bool(diag_native) and not any(
        any(s in str(k).lower() for s in ("rhat", "ess", "diverg"))
        for ks in per_fit_keys.values() for k in ks)
    rec("T03", "已复现" if lost else "源码确认但未复现", detail)
except Exception:
    rec("T03", "无法测试", traceback.format_exc())

report = Path(__file__).with_name("bayes_report.txt")
report.write_text("\n\n".join(f"[{v}]\n{t}\n{d}" for t, v, d in R),
                  encoding="utf-8")
print(f"report -> {report}")
