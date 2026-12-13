# -*- coding: utf-8 -*-
"""
B-3.2.1: 单弧真实拟合验证

目标：确认基础拟合和参数恢复可靠。
覆盖：RC 单弧、ZARC 单弧、不同 R/Q/n、不同频率范围、不同噪声水平。

方法：
1. 用正确公式合成已知真值的单弧谱
2. 用 fit_one 拟合对应模型
3. 记录参数恢复误差、RSS、BIC、收敛状态
4. 离线评价（真值不参与生产判决）
"""
import sys, time, json, numpy as np
sys.path.insert(0, r'D:\bmdrt_fit\panel')
import fit_engine as fe

def mz_arc(w, R, Q, n):
    """ARC impedance: Z = R / (1 + R*Q*(jw)^n) — CORRECT formula"""
    return R / (1 + R * Q * (1j*w)**n)

def mz_rc(w, R, C):
    """RC impedance: Z = R / (1 + jwRC)"""
    return R / (1 + 1j*w*R*C)

def synthesize_single(f_hz, Rs, arc_type, params):
    """Synthesize single-arc spectrum with correct formula"""
    w = 2 * np.pi * f_hz
    z = np.full_like(w, Rs, dtype=complex)
    if arc_type == 'ZARC':
        z += mz_arc(w, params['R'], params['Q'], params['n'])
    elif arc_type == 'RC':
        z += mz_rc(w, params['R'], params['C'])
    return z

def add_noise(z, snr_db):
    p = np.mean(np.abs(z)**2)
    npow = p / (10**(snr_db/10))
    return z + np.sqrt(npow/2)*(np.random.randn(len(z))+1j*np.random.randn(len(z)))

def compute_rwp(z_true, z_fit):
    rd = np.abs(z_true - z_fit) / np.maximum(np.abs(z_true), 1e-10)
    return float(np.sqrt(np.mean(rd**2)) * 100)

def param_error(truth, fitted, keys):
    """Compute relative error for each parameter"""
    errors = {}
    for k in keys:
        t = truth.get(k, 0)
        f = fitted.get(k, 0)
        if abs(t) > 1e-15:
            errors[k] = abs(f - t) / abs(t) * 100
        else:
            errors[k] = 0.0 if abs(f) < 1e-15 else float('inf')
    return errors

def run_single_test(test_id, model_name, arc_type, truth_params, Rs, 
                    f_hz, snr_db, seed, n_starts=10):
    """Run a single fitting test and return results"""
    omega = 2 * np.pi * f_hz
    
    # Synthesize
    z_clean = synthesize_single(f_hz, Rs, arc_type, truth_params)
    
    np.random.seed(seed)
    z_noisy = add_noise(z_clean, snr_db)
    
    # Verify truth RSS ≈ 0
    if arc_type == 'ZARC':
        z_truth_model = np.full_like(omega, Rs, dtype=complex) + mz_arc(omega, truth_params['R'], truth_params['Q'], truth_params['n'])
    else:
        z_truth_model = np.full_like(omega, Rs, dtype=complex) + mz_rc(omega, truth_params['R'], truth_params['C'])
    
    wt = fe._weights_for_z(z_noisy)
    r_truth = (z_truth_model - z_noisy) * wt
    rss_truth = float(np.sum(np.abs(r_truth)**2))
    
    # Fit
    t0 = time.time()
    fit = fe.fit_one(omega, z_noisy, model_name, n_starts=n_starts, seed=seed)
    elapsed = time.time() - t0
    
    if fit is None:
        return {
            'test_id': test_id, 'status': 'FAIL', 'reason': 'fit_returned_None',
            'rss_truth': rss_truth, 'elapsed': elapsed,
        }
    
    params = fit.get('params', {})
    rss_fit = fit.get('rss_w')
    bic_fit = fit.get('bic')
    
    # Convergence
    converged = False
    if 'opt' in fit and isinstance(fit['opt'], dict):
        converged = bool(fit['opt'].get('converged', False))
    if not converged and 'params' in fit:
        converged = not bool(fit['params'].get('unconverged', True))
    
    # RWP
    z_fit_model = fe.MODELS[model_name]['z'](omega, np.array([params.get(k, 0) for k in fe.MODELS[model_name]['param_names']]))
    rwp = compute_rwp(z_clean, z_fit_model)
    
    # Parameter errors
    if arc_type == 'ZARC':
        pkeys = ['R', 'Q', 'n']
        truth_p = {'R': truth_params['R'], 'Q': truth_params['Q'], 'n': truth_params['n']}
        fit_p = {'R': params.get('R1', 0), 'Q': params.get('Q1', 0), 'n': params.get('n1', 0)}
    else:
        pkeys = ['R', 'C']
        truth_p = {'R': truth_params['R'], 'C': truth_params['C']}
        fit_p = {'R': params.get('R1', 0), 'C': params.get('C1', 0)}
    
    errors = param_error(truth_p, fit_p, pkeys)
    
    # Also check Rs
    rs_err = abs(params.get('Rs', 0) - Rs) / max(Rs, 1e-10) * 100
    
    status = 'PASS' if (converged and rwp < 5) else 'FAIL'
    
    return {
        'test_id': test_id,
        'status': status,
        'model': model_name,
        'arc_type': arc_type,
        'converged': converged,
        'rss_truth': rss_truth,
        'rss_fit': rss_fit,
        'bic': bic_fit,
        'rwp_percent': rwp,
        'param_errors_pct': errors,
        'rs_error_pct': rs_err,
        'fitted_params': {k: float(v) for k, v in fit_p.items()},
        'truth_params': truth_p,
        'snr_db': snr_db,
        'seed': seed,
        'n_starts': n_starts,
        'elapsed_sec': round(elapsed, 2),
    }

def main():
    print("=" * 70)
    print("B-3.2.1: Single-Arc Real Fitting Validation")
    print("=" * 70)
    print(f"Python: {sys.version.split()[0]}, NumPy: {np.__version__}")
    
    results = []
    
    # ============================================================
    # Test matrix
    # ============================================================
    # Frequency ranges
    f_narrow = np.logspace(0, 4, 50)      # 1 Hz - 10 kHz
    f_wide = np.logspace(-2, 6, 120)      # 0.01 Hz - 1 MHz  
    f_mid = np.logspace(-1, 5, 80)        # 0.1 Hz - 100 kHz
    
    # Noise levels
    snr_levels = [80, 60, 40]  # dB
    
    # ZARC test cases
    zarc_cases = [
        # (Rs, R, Q, n, desc)
        (10, 100, 1e-4, 1.0, "ZARC n=1.0 (ideal RC behavior)"),
        (10, 100, 1e-4, 0.95, "ZARC n=0.95"),
        (10, 100, 1e-4, 0.85, "ZARC n=0.85"),
        (10, 50, 5e-5, 0.90, "ZARC small R"),
        (20, 500, 2e-5, 0.92, "ZARC large R"),
        (5, 30, 1e-3, 0.80, "ZARC low R high Q"),
    ]
    
    # RC test cases
    rc_cases = [
        # (Rs, R, C, desc)
        (10, 100, 1e-5, "RC standard"),
        (10, 50, 2e-5, "RC small R"),
        (20, 200, 5e-6, "RC large R small C"),
        (5, 1000, 1e-6, "RC very large R"),
    ]
    
    test_num = 0
    
    # ZARC tests across frequency ranges and noise levels
    for f_hz, f_name in [(f_narrow, "narrow"), (f_wide, "wide"), (f_mid, "mid")]:
        for snr in snr_levels:
            for Rs, R, Q, n, desc in zarc_cases:
                test_num += 1
                tid = f"ZARC_{test_num:03d}"
                truth = {'R': R, 'Q': Q, 'n': n}
                
                r = run_single_test(tid, 'V-K1-ZARC', 'ZARC', truth, Rs, f_hz, snr, seed=test_num*100)
                results.append(r)
                
                status_icon = '✅' if r['status'] == 'PASS' else '❌'
                print(f"  {status_icon} {tid} [{f_name},{snr}dB] {desc}: "
                      f"RWP={r.get('rwp_percent', 'N/A'):.2f}%, conv={r.get('converged')}, "
                      f"R_err={r.get('param_errors_pct', {}).get('R', 'N/A'):.1f}%, "
                      f"n_err={r.get('param_errors_pct', {}).get('n', 'N/A'):.1f}%")
    
    # RC tests
    for f_hz, f_name in [(f_narrow, "narrow"), (f_mid, "mid")]:
        for snr in [60]:  # RC is simpler, only test at moderate noise
            for Rs, R, C, desc in rc_cases:
                test_num += 1
                tid = f"RC_{test_num:03d}"
                truth = {'R': R, 'C': C}
                
                r = run_single_test(tid, 'V-K1-RC', 'RC', truth, Rs, f_hz, snr, seed=test_num*100)
                results.append(r)
                
                status_icon = '✅' if r['status'] == 'PASS' else '❌'
                print(f"  {status_icon} {tid} [{f_name},{snr}dB] {desc}: "
                      f"RWP={r.get('rwp_percent', 'N/A'):.2f}%, conv={r.get('converged')}, "
                      f"R_err={r.get('param_errors_pct', {}).get('R', 'N/A'):.1f}%")
    
    # ============================================================
    # Summary statistics
    # ============================================================
    print(f"\n{'='*70}")
    print("Summary")
    print(f"{'='*70}")
    
    passed = [r for r in results if r['status'] == 'PASS']
    failed = [r for r in results if r['status'] != 'PASS']
    
    print(f"\n  Total: {len(results)}")
    print(f"  PASS:  {len(passed)} ({100*len(passed)/len(results):.1f}%)")
    print(f"  FAIL:  {len(failed)} ({100*len(failed)/len(results):.1f}%)")
    
    if passed:
        rwps = [r['rwp_percent'] for r in passed]
        convs = [r['converged'] for r in passed]
        r_errs = [r['param_errors_pct'].get('R', 0) for r in passed]
        n_errs = [r['param_errors_pct'].get('n', 0) for r in passed if 'n' in r.get('param_errors_pct', {})]
        
        print(f"\n  Passed tests stats:")
        print(f"    RWP:     mean={np.mean(rwps):.2f}%, max={np.max(rwps):.2f}%")
        print(f"    Converged: {sum(convs)}/{len(convs)}")
        print(f"    R error: mean={np.mean(r_errs):.2f}%, max={np.max(r_errs):.2f}%")
        if n_errs:
            print(f"    n error: mean={np.mean(n_errs):.2f}%, max={np.max(n_errs):.2f}%")
    
    if failed:
        print(f"\n  Failed tests:")
        for r in failed[:10]:
            print(f"    {r['test_id']}: {r.get('reason', 'unknown')} RWP={r.get('rwp_percent','N/A')}")
    
    # Save results
    output = {
        'total': len(results),
        'passed': len(passed),
        'failed': len(failed),
        'pass_rate': len(passed)/len(results) if results else 0,
        'results': results,
    }
    
    def serialize(obj):
        if isinstance(obj, np.ndarray): return obj.tolist()
        if isinstance(obj, (np.integer, np.floating)): return float(obj)
        if isinstance(obj, dict): return {k: serialize(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)): return [serialize(v) for v in obj]
        return obj
    
    with open(r'D:/bmdrt_fit/panel/B321_single_arc_results.json', 'w', encoding='utf-8') as f:
        json.dump(serialize(output), f, indent=2, ensure_ascii=False, default=str)
    
    print(f"\nResults saved to B321_single_arc_results.json")
    
    return 0 if len(failed) == 0 else 1

if __name__ == '__main__':
    sys.exit(main())
