"""33 条真实谱上对比 K1 / K2 / TwoState / TwoStateCPE。

数据源：
  - 主工作区 15 条（MoO3 系列 + 2EMC 超低阻）
  - 绿色版 18 条 AZ31（含低频感抗环，书 IVb 属）

只读取谱，不写回任何 state.json；输出独立 CSV/JSON 报告。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import warnings
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")

ROOT = Path(r"D:/bmdrt_fit")
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "panel"))

from fit_engine import fit_one  # noqa: E402
from two_state_probe import (  # noqa: E402
    TwoState, TwoStateCPE, fit_two_state, band_resid, arc_peak,
)


def load_all():
    out = []
    specs = [
        (ROOT / "panel/workspace/state.json", "main"),
        (Path(r"D:/LS拟合绿色版/data/workspace/state.json"), "green"),
    ]
    for path, tag in specs:
        d = json.load(open(path, encoding="utf-8"))
        for sid, s in d.get("spectra", {}).items():
            f = np.asarray(s["f"], float)
            z = np.asarray(s["zre"], float) + 1j * np.asarray(s["zim"], float)
            o = np.argsort(f)
            f, z = f[o], z[o]
            im_pos = float(np.mean(z.imag > 0))
            out.append(dict(
                id=f"{tag}:{sid}", source=tag, sid=sid,
                f=f, z=z, im_pos_frac=im_pos,
                fmin=float(f.min()), fmax=float(f.max()),
                zmax=float(np.max(np.abs(z))),
                note=str(s.get("condition") or s.get("notes") or "")[:80],
            ))
    return out


def _r(v, n=4):
    """round 的安全版：None / 非数 → 空字符串"""
    if v is None:
        return ""
    try:
        return round(float(v), n)
    except (TypeError, ValueError):
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-starts", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    cases = load_all()
    if args.limit:
        cases = cases[: args.limit]

    out = []
    for i, c in enumerate(cases, 1):
        f, z = c["f"], c["z"]
        w = 2 * np.pi * f
        wt = 1.0 / np.maximum(np.abs(z), 1e-3)
        rec = dict(id=c["id"], sid=c["sid"], source=c["source"],
                   im_pos_frac=round(c["im_pos_frac"], 3),
                   fmin=c["fmin"], fmax=c["fmax"],
                   zmax=round(c["zmax"], 4), note=c["note"],
                   obs_peak=arc_peak(f, z)[0], models={})

        # K1 / K2（面板引擎）
        for mdl in ("V-K1-ZARC", "V-K2-ZARC"):
            try:
                r = fit_one(w, z, mdl, n_starts=args.n_starts, seed=7)
                zm = np.asarray(r["zmodel"], complex).ravel()
                se = r.get("rel_se") or {}
                rec["models"][mdl] = dict(
                    rwp=float(np.sqrt(np.mean((np.abs(zm - z) * wt) ** 2)) * 100),
                    band=band_resid(f, z, zm), peak=arc_peak(f, zm)[0],
                    k=int(np.size(r["p"])),
                    worst_se=float(max(se.values())) if se else None,
                )
            except Exception as e:
                rec["models"][mdl] = dict(error=str(e)[:120])

        # TwoState / TwoStateCPE
        for nm, cls in (("TwoState", TwoState), ("TwoStateCPE", TwoStateCPE)):
            try:
                r = fit_two_state(f, z, n_starts=args.n_starts, seed=7,
                                  w=wt, model_cls=cls)
                if r is None:
                    rec["models"][nm] = dict(error="fit failed")
                    continue
                dv = r["derived"]
                se = r["rel_se"]
                rec["models"][nm] = dict(
                    rwp=r["rwp_w"], band=band_resid(f, z, r["zmodel"]),
                    peak=arc_peak(f, r["zmodel"])[0], k=cls.nparam,
                    worst_se=float(max(se.values())) if se else None,
                    Rp=float(dv["Rp"]), T2_over_4D=float(dv["T2_over_4D"]),
                    tau1=float(dv["tau1"]), tau2=float(dv["tau2"]),
                    n_cpe=float(dv.get("n_cpe", float("nan"))),
                )
            except Exception as e:
                rec["models"][nm] = dict(error=str(e)[:120])

        out.append(rec)
        print(f"[{i:2d}/{len(cases)}] {c['id']:<32s} "
              + " ".join(
                  f"{nm.split('-')[-1][:9]}={rec['models'][nm].get('rwp', float('nan')):5.2f}"
                  for nm in ("V-K1-ZARC", "V-K2-ZARC", "TwoState", "TwoStateCPE")
                  if "rwp" in rec["models"][nm]), flush=True)

    # 写文件
    pj = ROOT / "panel/workspace/_two_state_real.json"
    pj.write_text(json.dumps(out, ensure_ascii=False, default=str, indent=1),
                  encoding="utf-8")

    pc = ROOT / "panel/workspace/_two_state_real.csv"
    names = ("V-K1-ZARC", "V-K2-ZARC", "TwoState", "TwoStateCPE")
    with open(pc, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "source", "im_pos_frac", "fmin", "fmax", "zmax",
                    "obs_peak", "model", "k", "rwp", "low", "mid", "high",
                    "peak", "worst_se", "Rp", "T2_over_4D", "tau1", "tau2",
                    "n_cpe", "error"])
        for rec in out:
            for nm in names:
                v = rec["models"][nm]
                b = v.get("band") or {}
                w.writerow([rec["id"], rec["source"], rec["im_pos_frac"],
                            rec["fmin"], rec["fmax"], rec["zmax"],
                            _r(rec["obs_peak"], 3), nm, v.get("k"),
                            _r(v.get("rwp")), _r(b.get("low"), 3), _r(b.get("mid"), 3),
                            _r(b.get("high"), 3), _r(v.get("peak"), 3),
                            _r(v.get("worst_se")),
                            v.get("Rp"), v.get("T2_over_4D"),
                            v.get("tau1"), v.get("tau2"), v.get("n_cpe"),
                            v.get("error", "")])
    print(f"\nDONE {pj} / {pc}  cases={len(out)}")


if __name__ == "__main__":
    main()
