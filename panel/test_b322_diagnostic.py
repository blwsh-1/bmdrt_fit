# -*- coding: utf-8 -*-
"""
B-3.2.2 定向诊断：40dB 顺序交换差异分析
仅针对 M1/M2 和 M3/M3_reverse 的 40dB mid 配对
"""
import sys, numpy as np
sys.path.insert(0, r'D:\bmdrt_fit\panel')
import fit_engine as fe
from register_mixed_models import _register_mixed_vk

_register_mixed_vk(fe.MODELS, K=2)

def mz_arc(w, R, Q, n): return R / (1 + R * Q * (1j*w)**n)
def mz_rc(w, R, C): return R / (1 + 1j*w*R*C)

def synthesize(f_hz, Rs, arcs):
    w = 2*np.pi*f_hz
    z = np.full_like(w, Rs, dtype=complex)
    for a in arcs:
        z += mz_arc(w,a['R'],a['Q'],a['n']) if a['type']=='ZARC' else mz_rc(w,a['R'],a['C'])
    return z

def add_noise(z, snr_db, seed):
    rng = np.random.default_rng(seed)
    p = np.mean(np.abs(z)**2)
    sigma = np.sqrt(p / (2 * 10**(snr_db/10)))
    return z + sigma*(rng.standard_normal(len(z))+1j*rng.standard_normal(len(z)))

def diagnose_pair(name, Rs, arc0, arc1, model_fwd, model_rev, f_hz, snr, seed):
    """Diagnose a swap pair at given SNR"""
    print(f"\n{'='*60}")
    print(f"Diagnosing {name} at {snr}dB")
    print(f"{'='*60}")
    
    omega = 2*np.pi*f_hz
    
    # Synthesize with arc0 first, then arc1
    z_clean = synthesize(f_hz, Rs, [arc0, arc1])
    z_noisy = add_noise(z_clean, snr, seed)
    
    # Fit forward order
    fit_fwd = fe.fit_one(omega, z_noisy, model_fwd, n_starts=10, seed=seed)
    # Fit reverse order  
    fit_rev = fe.fit_one(omega, z_noisy, model_rev, n_starts=10, seed=seed)
    
    for label, fit, model_name in [("Forward", fit_fwd, model_fwd), ("Reverse", fit_rev, model_rev)]:
        if fit is None:
            print(f"\n  {label}: FIT FAILED")
            continue
        
        params = fit.get('params', {})
        rss = fit.get('rss_w')
        bic = fit.get('bic')
        
        conv = False
        if 'opt' in fit and isinstance(fit['opt'], dict):
            conv = bool(fit['opt'].get('converged', False))
        if not conv and 'params' in fit:
            conv = not bool(fit['params'].get('unconverged', True))
        
        # Compute model impedance
        z_model = fe.MODELS[model_name]['z'](omega, np.array([params.get(k,0) for k in fe.MODELS[model_name]['param_names']]))
        
        rd = np.abs(z_clean - z_model) / np.maximum(np.abs(z_clean), 1e-10)
        rwp = float(np.sqrt(np.mean(rd**2))*100)
        
        print(f"\n  {label} ({model_name}):")
        print(f"    RSS={rss:.6e}, BIC={bic:.4f}, converged={conv}")
        print(f"    RWP vs clean: {rwp:.2f}%")
        print(f"    Params:")
        for k in sorted(params.keys()):
            v = params[k]
            if isinstance(v, (int, float, np.floating)):
                print(f"      {k} = {v:.6g}")
        
        # Store for comparison
        if label == "Forward":
            z_fwd = z_model
            params_fwd = params
            rss_fwd, bic_fwd = rss, bic
        else:
            z_rev = z_model
            params_rev = params
            rss_rev, bic_rev = rss, bic
    
    # Compare
    print(f"\n  Comparison:")
    if 'z_fwd' in dir() and 'z_rev' in dir():
        abs_diff = np.abs(z_fwd - z_rev)
        max_abs = np.max(abs_diff)
        rel_diff = abs_diff / np.maximum(np.abs(z_fwd), 1e-10)
        max_rel = np.max(rel_diff)
        mean_rel = np.mean(rel_diff)
        
        print(f"    Impedance max abs diff: {max_abs:.4e}")
        print(f"    Impedance max rel diff: {max_rel:.4f}")
        print(f"    Impedance mean rel diff: {mean_rel:.4f}")
        
        rss_rel = abs(rss_fwd - rss_rev) / max(rss_fwd, rss_rev) * 100
        print(f"    RSS relative diff: {rss_rel:.4f}%")
        print(f"    BIC diff: {abs(bic_fwd - bic_rev):.4f}")
        
        # Parameter comparison by physical identity
        print(f"\n    Parameter comparison (by physical identity):")
        # Find which fitted arc corresponds to which physical arc
        # Use n value or tau as identifier
        for pname in fe.MODELS[model_fwd]['param_names']:
            if pname.startswith('n'):
                idx = pname[-1]
                n_fwd = params_fwd.get(pname, 0)
                # Find corresponding param in reverse model
                # Need to map based on physical identity
                print(f"      {pname}: fwd={n_fwd:.4f}")

def main():
    print("="*60)
    print("B-3.2.2 Diagnostic: 40dB Order Swap Analysis")
    print("="*60)
    
    f_mid = np.logspace(-1, 5, 80)
    
    # M1/M2 pair
    diagnose_pair(
        "M1/M2",
        Rs=10,
        arc0={'type':'RC','R':100,'C':1e-5},
        arc1={'type':'ZARC','R':200,'Q':5e-4,'n':0.93},
        model_fwd='V-K2-RC-ZARC',
        model_rev='V-K2-ZARC-RC',
        f_hz=f_mid, snr=40, seed=25000
    )
    
    # M3/M3_rev pair  
    diagnose_pair(
        "M3/M3_rev",
        Rs=15,
        arc0={'type':'RC','R':50,'C':2e-5},
        arc1={'type':'ZARC','R':150,'Q':3e-4,'n':0.88},
        model_fwd='V-K2-RC-ZARC',
        model_rev='V-K2-ZARC-RC',
        f_hz=f_mid, snr=40, seed=33000
    )

if __name__ == '__main__':
    main()
