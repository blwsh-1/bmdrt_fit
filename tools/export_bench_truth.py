"""导出合成谱基准的原始谱 + 真值（默认 1-39 条）。

原始谱从 workspace/results/bmdrt_bench/cNN/bench_in_N.csv 读取（跑批时落盘），
真值从 tools/ls_bench.py::make_spectrum 用同 seed 重建（已验证与落盘谱逐位
一致，最大误差 ~1e-14）。

产出：
  reports/bench_cases_<start>_<end>.json   每条完整对象（真值 + 61 点谱）
  reports/bench_cases_<start>_<end>.csv    长表，每行一个频点，便于 Excel 筛选
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from ls_bench import make_spectrum  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--end", type=int, default=39)
    a = ap.parse_args()

    from ls_bench import build_cases
    cases = build_cases(quick=False)

    out = []
    for i in range(a.start - 1, a.end):
        lay, K, dif, noise, seed = cases[i]
        case = i + 1
        p = ROOT / "workspace/results/bmdrt_bench" / f"c{case:02d}" / f"bench_in_{case}.csv"
        df = pd.read_csv(p)
        f = df["freq_Hz"].to_numpy(float)
        zr = df["Zre_ohm"].to_numpy(float)
        zi = df["Zim_ohm"].to_numpy(float)
        _, Zc, truth = make_spectrum(K, lay, seed, diff=dif, noise=noise)
        # 逐位复核：落盘谱必须能由真值重建，否则说明取错了 case
        assert np.abs(Zc.real - zr).max() < 1e-10, f"case {case} Zre mismatch"
        assert np.abs(Zc.imag - zi).max() < 1e-10, f"case {case} Zim mismatch"
        out.append(dict(
            case=case, layout=lay, K_true=K,
            diff_true=dif or "none", noise=noise, seed=seed,
            Rs=truth["Rs"], arcs=truth["arcs"], ns=truth["ns"],
            sigma=truth["sigma"],
            f_Hz=f.tolist(), Zre_ohm=zr.tolist(), Zim_ohm=zi.tolist(),
        ))

    jp = ROOT / f"reports/bench_cases_{a.start}_{a.end}.json"
    jp.parent.mkdir(parents=True, exist_ok=True)
    json.dump(dict(source="tools/ls_bench.py::make_spectrum",
                   note="原始谱从跑批落盘 CSV 读取，真值按同 seed 重建并逐位复核",
                   n=len(out), cases=out),
              open(jp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    rows = []
    for r in out:
        for j, x in enumerate(r["f_Hz"]):
            rec = dict(case=r["case"], layout=r["layout"], K_true=r["K_true"],
                       diff_true=r["diff_true"], noise=r["noise"], seed=r["seed"],
                       Rs=r["Rs"], sigma=r["sigma"],
                       f_Hz=x, Zre_ohm=r["Zre_ohm"][j], Zim_ohm=r["Zim_ohm"][j])
            for k, ((R, tau), n) in enumerate(zip(r["arcs"], r["ns"]), 1):
                rec[f"arc{k}_R"] = R
                rec[f"arc{k}_tau_s"] = tau
                rec[f"arc{k}_n"] = n
            rows.append(rec)
    cp = ROOT / f"reports/bench_cases_{a.start}_{a.end}.csv"
    pd.DataFrame(rows).to_csv(cp, index=False, encoding="utf-8-sig")
    print(f"JSON -> {jp}  ({len(out)} cases)")
    print(f"CSV  -> {cp}  ({len(rows)} rows = {len(out)}x61)")


if __name__ == "__main__":
    main()
