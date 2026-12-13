# -*- coding: utf-8 -*-
"""
B-3.2.2: Dual-Arc Real Fitting Validation (Revised Matrix)

Corrections applied per GPT review:
- Z4 moved to B-3.2.3 (tau ratio ~2.26 too close)
- Z1 n=1.0 marked as boundary-equivalent case
- RC1/RC2 params fixed for proper tau separation
- Order swap uses SAME noisy data (same noise realization)
- M3_reverse added
"""
import sys, time, json, numpy as np
sys.path.insert(0, r'D:\bmdrt_fit\panel')
import fit_engine as fe
from register_mixed_models import _register_mixed_vk

_register_mixed_vk(fe.MODELS, K=2)

def mz_arc(w, R, Q, n):
    return R / (1 + R * Q * (1j*w)**n)

def mz_rc(w, R, C):
    return R / (1 + 1j*w*R*C)

def synthesize_dual(f_hz, Rs, arc0, arc1):
    w = 2 * np.pi * f_hz
    z = np.full_like(w, Rs, dtype=complex)
    for arc in [arc0, arc1]:
        if arc['type'] == 'ZARC':
            z += mz_arc(w, arc['R'], arc['Q'], arc['n'])
        elif arc['type'] == 'RC':
            z += mz_rc(w, arc['R'], arc['C'])
    return z

def add_noise(z, snr_db, seed):
    """Noise: complex Gaussian, real+imag each with sigma^2 = P_signal/(2*SNR_linear)"""
    rng = np.random.default_rng(seed)
    p = np.mean(np.abs(z)**2)
    sigma = np.sqrt(p / (2 * 10**(snr_db/10)))
    noise = sigma * (rng.standard_normal(len(z)) + 1j * rng.standard_normal(len(z)))
    return z + noise

def compute_rwp(z_true, z_fit):
    rd = np.abs(z_true - z_fit) / np.maximum(np.abs(z_true), 1e-10)
    return float(np.sqrt(np.mean(rd**2)) * 100)

def tau_zarc(R, Q, n):
    return (R * Q) ** (1.0 / n) if n > 0 and Q > 0 and R > 0 else float('inf')

def tau_rc(R, C):
    return R * C

def run_dual_test(test_id, model_name, arc0, arc1, Rs, f_hz, snr_db, seed,
                  expected_topology=None, z_clean_for_eval=None):
    """Run a single dual-arc fit test"""
    omega = 2 * np.pi * f_hz
    
    # Synthesize with correct formula
    z_clean = synthesize_dual(f_hz, Rs, arc0, arc1)
    z_noisy = add_noise(z_clean, snr_db, seed)
    
    # Verify truth RSS ≈ 0
    m = fe.MODELS[model_name]
    pnames = m['param_names']
    
    # Build truth param vector based on model
    if 'ZARC' in model_name and 'RC' not in model_name:
        # V-K2-ZARC: [Rs, R1, Q1, n1, R2, Q2, n2]
        p_truth = np.array([Rs, arc0['R'], arc0['Q'], arc0['n'], arc1['R'], arc1['Q'], arc1['n']])
    elif 'RC' in model_name and 'ZARC' not in model_name:
        # V-K2-RC: [Rs, R1, C1, R2, C2]
        p_truth = np.array([Rs, arc0['R'], arc0['C'], arc1['R'], arc1['C']])
    elif model_name == 'V-K2-RC-ZARC':
        # [Rs, R1, C1, R2, Q2, n2]
        p_truth = np.array([Rs, arc0['R'], arc0['C'], arc1['R'], arc1['Q'], arc1['n']])
    elif model_name == 'V-K2-ZARC-RC':
        # [Rs, R1, Q1, n1, R2, C2]
        p_truth = np.array([Rs, arc0['R'], arc0['Q'], arc0['n'], arc1['R'], arc1['C']])
    else:
        p_truth = None
    
    if p_truth is not None and len(p_truth) == len(pnames):
        z_truth_model = m['z'](omega, p_truth)
        wt = fe._weights_for_z(z_noisy)
        r_t = (z_truth_model - z_noisy) * wt
        rss_truth = float(np.sum(np.abs(r_t)**2))
    else:
        rss_truth = None
    
    # Fit
    t0 = time.time()
    fit = fe.fit_one(omega, z_noisy, model_name, n_starts=10, seed=seed)
    elapsed = time.time() - t0
    
    if fit is None:
        return {'test_id': test_id, 'status': 'FAIL', 'reason': 'fit_None', 'elapsed': elapsed}
    
    params = fit.get('params', {})
    rss_fit = fit.get('rss_w')
    bic_fit = fit.get('bic')
    
    converged = False
    if 'opt' in fit and isinstance(fit['opt'], dict):
        converged = bool(fit['opt'].get('converged', False))
    if not converged and 'params' in fit:
        converged = not bool(fit['params'].get('unconverged', True))
    
    # RWP against clean truth
    z_fit_model = m['z'](omega, np.array([params.get(k, 0) for k in pnames]))
    rwp = compute_rwp(z_clean, z_fit_model)
    
    # Parameter recovery
    param_recovery = {}
    if arc0['type'] == 'ZARC' or (hasattr(arc0, '__getitem__') and 'n' in arc0):
        # Find which fitted arc corresponds to arc0 (by n value or position)
        n1 = params.get('n1', params.get('n', 0))
        n2 = params.get('n2', 0)
        param_recovery['arc0_n'] = float(n1)
        param_recovery['arc1_n'] = float(n2)
        param_recovery['arc0_R'] = float(params.get('R1', 0))
        param_recovery['arc1_R'] = float(params.get('R2', params.get('R1', 0)))
    
    status = 'PASS' if (converged and rwp < 10) else 'FAIL'
    
    result = {
        'test_id': test_id,
        'status': status,
        'model': model_name,
        'converged': converged,
        'rss_fit': rss_fit,
        'bic': bic_fit,
        'rwp_percent': rwp,
        'rss_truth': rss_truth,
        'fitted_params': {k: float(v) if isinstance(v, (int, float, np.floating)) else str(v) 
                          for k, v in params.items()},
        'param_recovery': param_recovery,
        'snr_db': snr_db,
        'seed': seed,
        'elapsed_sec': round(elapsed, 2),
    }
    
    # Topology check for mixed models
    if expected_topology:
        # Check if the fitted model name suggests correct topology
        # (This is indirect; full topology check requires V2 reduction pipeline)
        result['expected_topology'] = expected_topology
    
    return result

def main():
    print("=" * 70)
    print("B-3.2.2: Dual-Arc Real Fitting Validation (Revised)")
    print("=" * 70)
    
    # Frequency ranges (logspace)
    f_mid = np.logspace(-1, 5, 80)   # 0.1 Hz - 100 kHz
    f_wide = np.logspace(-2, 6, 120) # 0.01 Hz - 1 MHz
    
    results = []
    test_num = 0
    
    # ============================================================
    # ZARC+ZARC tests (Z1-Z3, Z5; Z4 moved to B-3.2.3)
    # ============================================================
    zarc_cases = [
        # (Rs, R0, Q0, n0, R1, Q1, n1, desc, notes)
        (10, 100, 1e-4, 0.98, 200, 5e-4, 0.93, "Z1: n~1 boundary", "boundary_equivalent"),
        (10, 80, 2e-5, 0.95, 150, 3e-4, 0.88, "Z2: moderate sep", ""),
        (20, 50, 5e-5, 0.92, 300, 1e-4, 0.90, "Z3: R diff large", ""),
        (15, 200, 2e-5, 0.85, 80, 5e-4, 0.82, "Z5: small R first", ""),
    ]
    
    print("\n--- ZARC+ZARC ---")
    for Rs, R0, Q0, n0, R1, Q1, n1, desc, notes in zarc_cases:
        tau0 = tau_zarc(R0, Q0, n0)
        tau1 = tau_zarc(R1, Q1, n1)
        tau_ratio = tau1 / tau0 if tau0 > 0 else float('inf')
        
        arc0 = {'type': 'ZARC', 'R': R0, 'Q': Q0, 'n': n0}
        arc1 = {'type': 'ZARC', 'R': R1, 'Q': Q1, 'n': n1}
        
        for f_hz, fname in [(f_mid, 'mid'), (f_wide, 'wide')]:
            for snr in [60, 40]:
                test_num += 1
                tid = f"Z{test_num:03d}"
                r = run_dual_test(tid, 'V-K2-ZARC', arc0, arc1, Rs, f_hz, snr, 
                                  seed=test_num*1000, expected_topology='ZARC+ZARC')
                r['desc'] = desc
                r['tau_ratio'] = tau_ratio
                r['notes'] = notes
                results.append(r)
                
                icon = '✅' if r['status'] == 'PASS' else '❌'
                print(f"  {icon} {tid} [{fname},{snr}dB] {desc}: RWP={r.get('rwp_percent','N/A'):.2f}%, conv={r.get('converged')}")
    
    # ============================================================
    # RC+RC tests (corrected params)
    # ============================================================
    rc_cases = [
        (10, 100, 1e-5, 200, 5e-5, "RC1: tau_ratio~10"),
        (15, 50, 2e-5, 300, 1e-4, "RC2: tau_ratio~30"),
    ]
    
    print("\n--- RC+RC ---")
    for Rs, R0, C0, R1, C1, desc in rc_cases:
        tau0 = tau_rc(R0, C0)
        tau1 = tau_rc(R1, C1)
        tau_ratio = tau1 / tau0
        
        arc0 = {'type': 'RC', 'R': R0, 'C': C0}
        arc1 = {'type': 'RC', 'R': R1, 'C': C1}
        
        for f_hz, fname in [(f_mid, 'mid'), (f_wide, 'wide')]:
            for snr in [60, 40]:
                test_num += 1
                tid = f"RC{test_num:03d}"
                r = run_dual_test(tid, 'V-K2-RC', arc0, arc1, Rs, f_hz, snr,
                                  seed=test_num*1000, expected_topology='RC+RC')
                r['desc'] = desc
                r['tau_ratio'] = tau_ratio
                results.append(r)
                
                icon = '✅' if r['status'] == 'PASS' else '❌'
                print(f"  {icon} {tid} [{fname},{snr}dB] {desc}: RWP={r.get('rwp_percent','N/A'):.2f}%")
    
    # ============================================================
    # Mixed RC+ZARC / ZARC+RC tests
    # ============================================================
    mixed_cases = [
        # (Rs, arc0, arc1, model, desc, is_swap_pair_with)
        (10, {'type':'RC','R':100,'C':1e-5}, {'type':'ZARC','R':200,'Q':5e-4,'n':0.93}, 
         'V-K2-RC-ZARC', "M1: RC+ZARC", None),
        (10, {'type':'ZARC','R':200,'Q':5e-4,'n':0.93}, {'type':'RC','R':100,'C':1e-5}, 
         'V-K2-ZARC-RC', "M2: ZARC+RC (swap of M1)", "M1"),
        (15, {'type':'RC','R':50,'C':2e-5}, {'type':'ZARC','R':150,'Q':3e-4,'n':0.88}, 
         'V-K2-RC-ZARC', "M3: RC+ZARC variant", None),
        (15, {'type':'ZARC','R':150,'Q':3e-4,'n':0.88}, {'type':'RC','R':50,'C':2e-5}, 
         'V-K2-ZARC-RC', "M3_rev: ZARC+RC (swap of M3)", "M3"),
    ]
    
    print("\n--- Mixed RC+ZARC / ZARC+RC ---")
    for Rs, arc0, arc1, model, desc, swap_with in mixed_cases:
        for f_hz, fname in [(f_mid, 'mid'), (f_wide, 'wide')]:
            for snr in [60, 40]:
                test_num += 1
                tid = f"M{test_num:03d}"
                
                # For swap pairs, use SAME seed as the original
                if swap_with:
                    # Find the original test's seed
                    orig_tid = swap_with
                    orig_results = [r for r in results if r.get('desc','').startswith(orig_tid)]
                    if orig_results:
                        seed = orig_results[0]['seed']  # Same noise!
                    else:
                        seed = test_num * 1000
                else:
                    seed = test_num * 1000
                
                r = run_dual_test(tid, model, arc0, arc1, Rs, f_hz, snr,
                                  seed=seed, expected_topology=model)
                r['desc'] = desc
                r['swap_with'] = swap_with
                results.append(r)
                
                icon = '✅' if r['status'] == 'PASS' else '❌'
                print(f"  {icon} {tid} [{fname},{snr}dB] {desc}: RWP={r.get('rwp_percent','N/A'):.2f}%")
    
    # ============================================================
    # Order swap analysis for mixed pairs
    # ============================================================
    print(f"\n--- Order Swap Analysis ---")
    
    swap_pairs = [('M1', 'M2'), ('M3', 'M3_rev')]
    # Group by desc prefix
    for base_desc, swap_desc in [('M1:', 'M2:'), ('M3:', 'M3_rev:')]:
        base_tests = [r for r in results if r.get('desc','').startswith(base_desc)]
        swap_tests = [r for r in results if r.get('desc','').startswith(swap_desc)]
        
        for bt, st in zip(base_tests, swap_tests):
            if bt.get('status') == 'PASS' and st.get('status') == 'PASS':
                bic_diff = abs(bt.get('bic',0) - st.get('bic',0))
                rss_diff = abs(bt.get('rss_fit',0) - st.get('rss_fit',0))
                print(f"  {bt['test_id']} vs {st['test_id']}: |ΔBIC|={bic_diff:.4f}, |ΔRSS|={rss_diff:.4e}")
    
    # ============================================================
    # Summary
    # ============================================================
    print(f"\n{'='*70}")
    print("Summary")
    print(f"{'='*70}")
    
    passed = [r for r in results if r['status'] == 'PASS']
    failed = [r for r in results if r['status'] != 'PASS']
    
    print(f"\n  Total: {len(results)}")
    print(f"  PASS:  {len(passed)} ({100*len(passed)/len(results):.1f}%)")
    print(f"  FAIL:  {len(failed)}")
    
    if passed:
        rwps = [r['rwp_percent'] for r in passed]
        convs = [r['converged'] for r in passed]
        print(f"\n  RWP: mean={np.mean(rwps):.2f}%, max={np.max(rwps):.2f}%")
        print(f"  Converged: {sum(convs)}/{len(convs)}")
    
    # By category
    for cat in ['ZARC', 'RC', 'Mixed']:
        cat_results = [r for r in results if cat.lower() in r.get('desc','').lower() or 
                       (cat == 'Mixed' and 'RC-ZARC' in r.get('model','')) or
                       (cat == 'Mixed' and 'ZARC-RC' in r.get('model',''))]
        if cat_results:
            cat_pass = sum(1 for r in cat_results if r['status'] == 'PASS')
            print(f"  {cat}: {cat_pass}/{len(cat_results)} PASS")
    
    if failed:
        print(f"\n  Failed:")
        for r in failed:
            print(f"    {r['test_id']}: {r.get('reason','')} RWP={r.get('rwp_percent','N/A')}")
    
    # Save
    def serialize(obj):
        if isinstance(obj, np.ndarray): return obj.tolist()
        if isinstance(obj, (np.integer, np.floating)): return float(obj)
        if isinstance(obj, dict): return {k: serialize(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)): return [serialize(v) for v in obj]
        return obj
    
    with open(r'D:/bmdrt_fit/panel/B322_dual_arc_results.json', 'w', encoding='utf-8') as f:
        json.dump(serialize({'results': results, 'total': len(results), 'passed': len(passed)}), 
                  f, indent=2, ensure_ascii=False, default=str)
    
    print(f"\nResults saved to B322_dual_arc_results.json")
    return 0 if len(failed) == 0 else 1

if __name__ == '__main__':
    sys.exit(main())
