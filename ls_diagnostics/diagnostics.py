# -*- coding: utf-8 -*-
"""Two independent identifiability diagnostics for LS fits.

1) frequency_window_scan: progressively drop lowest-frequency points, refit,
   and find the range where parameter SEs are stable.  Detects extrapolation.
2) cluster_solutions: cluster all converged multistart solutions; report
   near-optimal but parameter-distant clusters (multi-signature = nonidentifiable).
"""
import numpy as np

from fit_core import fit_all_starts, rel_se, z_model, canonical, W0


def freq_window_scan(f, z, K=2, min_frac=0.60, steps=8, n_starts=10, seed=0):
    """Drop lowest-f points stepwise; track Rwp and parameter SE stability.

    Returns rows with: frac, f_min, rwp, se_median, se_max, n_param_unstable.
    """
    f = np.asarray(f, float)
    z = np.asarray(z, complex)
    n = len(f)
    rows = []
    for s in range(steps + 1):
        drop = int(s * n * (1 - min_frac) / steps)
        idx = np.arange(drop, n)
        ff, zz = f[idx], z[idx]
        r = fit_all_starts(ff, zz, K, n_starts=n_starts, seed=seed)
        if r is None:
            continue
        p = r['best']['p']
        se = rel_se(ff, zz, K, p, r['best']['cost'])
        # relative SE of the resistance parameters (Rs + each R)
        rse = np.array([se[0]] + [se[1 + 3 * i] for i in range(K)])
        rows.append(dict(frac=round(len(idx) / n, 3),
                         f_min=float(ff.min()),
                         rwp=round(r['best']['rwp'], 3),
                         se_R_median=float(np.nanmedian(rse)),
                         se_R_max=float(np.nanmax(rse)),
                         n_unstable=int(np.sum(rse > 0.5))))
    return rows


def classify_window(rows):
    """Return (verdict, suggested_f_min) from a scan result.

    Two independent low-failure signals:
      (a) SE explosion after truncation -> low-f was holding an unstable fit;
      (b) Rwp *improves* materially when low-f is dropped -> low-f is the
          worst-fitting band (systematic residual / out-of-window process).
    """
    if len(rows) < 3:
        return 'insufficient', None
    max_se = [r['se_R_max'] for r in rows]
    med_se = [r['se_R_median'] for r in rows]
    rwp = [r['rwp'] for r in rows]
    if max_se[0] > 0.5:
        return 'low_f_unreliable_from_start', rows[0]['f_min']
    base = max(med_se[0], 1e-6)
    # Use ABSOLUTE instability threshold.  Relative jumps from a tiny base
    # (e.g. SE 0.03 -> 0.3 after dropping 40% of points) are just loss of
    # degrees of freedom, not evidence that low-f was driving the fit.
    jump = next((i for i in range(1, len(rows))
                 if max_se[i] > 0.5 and med_se[i] > 2.0 * base), None)
    # signal (b): dropping low-f improves Rwp by >20%, but only counts as
    # 'unreliable' if SE is also unstable there; otherwise it's just a residual band.
    improve = next((i for i in range(1, len(rows))
                    if rwp[i] < 0.8 * rwp[0]), None)
    if jump is not None:
        return 'low_f_drives_fit', rows[jump]['f_min']
    if improve is not None:
        se_at_improve = max(med_se[improve], max_se[improve])
        if se_at_improve > 0.3:
            return 'low_f_residual_unreliable', rows[improve]['f_min']
        return 'low_f_residual_band_only', rows[improve]['f_min']
    return 'stable_full_window', rows[0]['f_min']


def _param_distance(a, b, K):
    """Scale-free parameter distance: compare Rs/R/Q/n in log space."""
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    # compare resistances and time constants (R*Q)^(1/n), plus n
    def feats(p):
        out = [max(p[0], 1e-9)]
        for i in range(K):
            R, Q, n = p[1 + 3 * i], p[2 + 3 * i], p[3 + 3 * i]
            tau = (max(R, 1e-9) * max(Q, 1e-15)) ** (1.0 / max(n, 0.3))
            out += [max(R, 1e-9), max(tau, 1e-12), n]
        return np.array(out)
    fa, fb = feats(a), feats(b)
    return float(np.sqrt(np.mean((np.log(fa) - np.log(fb)) ** 2)))


def cluster_solutions(fitres, rwp_tol=1.5, dist_tol=0.4, max_clusters=8):
    """Cluster near-optimal solutions by parameter distance (single-linkage).

    Returns n_clusters of solutions with rwp <= rwp_tol * best_rwp, and the
    maximum cross-cluster parameter distance.
    """
    sols = fitres['sols']
    K = fitres['K']
    best_rwp = min(s['rwp'] for s in sols)
    cand = [s for s in sols if s['rwp'] <= rwp_tol * best_rwp]
    # canonicalise arc order to remove permutation symmetry
    cand = [dict(s, p=canonical(s['p'], K)) for s in cand]
    if len(cand) < 2:
        return dict(n_clusters=1, n_cand=len(cand),
                    max_dist=0.0, best_rwp=round(best_rwp, 3),
                    verdict='unique')
    # greedy single-linkage clustering
    clusters = [[cand[0]]]
    for s in cand[1:]:
        dmin = min(_param_distance(s['p'], m['p'], K)
                   for cl in clusters for m in cl)
        if dmin <= dist_tol:
            # attach to nearest cluster
            k = min(range(len(clusters)),
                    key=lambda i: min(_param_distance(s['p'], m['p'], K)
                                      for m in clusters[i]))
            clusters[k].append(s)
        else:
            clusters.append([s])
    max_dist = 0.0
    for i in range(len(clusters)):
        for j in range(i + 1, len(clusters)):
            for a in clusters[i]:
                for b in clusters[j]:
                    max_dist = max(max_dist, _param_distance(a['p'], b['p'], K))
    n = len(clusters)
    # a single outlier start is numerical noise, not a competing solution
    substantive = [c for c in clusters if len(c) >= 2]
    verdict = 'multi_signature' if len(substantive) >= 2 else 'unique'
    return dict(n_clusters=n, n_substantive=len(substantive),
                n_cand=len(cand),
                max_dist=round(max_dist, 3),
                best_rwp=round(best_rwp, 3),
                cluster_sizes=[len(c) for c in clusters[:max_clusters]],
                verdict=verdict)
