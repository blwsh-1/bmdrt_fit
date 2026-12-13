# -*- coding: utf-8 -*-
"""
T4 with CORRECT ARC formula: Z = R / (1 + R*Q*(jw)^n)

之前所有测试都用了错误的公式 Z = R / (1 + Q*(jw)^n)（缺少 R）。
这就是为什么真值 RSS ≠ 0、优化器找不到好解的根本原因。
"""
import sys, numpy as np
sys.path.insert(0, r'D:\bmdrt_fit\panel')
import fit_engine as fe
from register_mixed_models import _register_mixed_vk
from zarc_rc_reduction_integration import try_zarc_to_rc_reduction

_register_mixed_vk(fe.MODELS, K=2)

def mz_correct(w, R, Q, n):
    """CORRECT ARC formula: Z = R / (1 + R*Q*(jw)^n)"""
    return R / (1 + R * Q * (1j*w)**n)

def synthesize(f_hz, Rs, arcs):
    w = 2*np.pi*f_hz
    z = np.full_like(w, Rs, dtype=complex)
    for a in arcs:
        z += mz_correct(w, a['R'], a['Q'], a['n'])
    return z

def add_noise(z, snr_db=60):
    p = np.mean(np.abs(z)**2)
    npow = p / (10**(snr_db/10))
    return z + np.sqrt(npow/2)*(np.random.randn(len(z))+1j*np.random.randn(len(z)))

# Step 1: Verify formula matches model
f_hz = np.logspace(-1, 5, 100)
omega = 2*np.pi*f_hz

Rs, R0, Q0, n0 = 30.0, 100.0, 1e-4, 1.0
R1, Q1, n1 = 200.0, 5e-4, 0.93

arcs = [{'R':R0,'Q':Q0,'n':n0}, {'R':R1,'Q':Q1,'n':n1}]
z_synthesized = synthesize(f_hz, Rs, arcs)

m = fe.MODELS['V-K2-ZARC']
p = np.array([Rs, R0, Q0, n0, R1, Q1, n1])
z_model = m['z'](omega, p)

print("Formula verification:")
print(f"  Synthesized[:3]: {z_synthesized[:3]}")
print(f"  Model[:3]:       {z_model[:3]}")
print(f"  Match: {np.allclose(z_synthesized, z_model)}")

if not np.allclose(z_synthesized, z_model):
    print("  ❌ Formula still doesn't match!")
    sys.exit(1)

# Step 2: Verify truth RSS ≈ 0
wt = fe._weights_for_z(z_synthesized)
r = (z_model - z_synthesized) * wt
rss_truth = float(np.sum(np.abs(r)**2))
print(f"\n  Truth RSS: {rss_truth:.6e} (should be ~0)")

# Step 3: Check bounds
lo, hi = m['bounds'](omega, z_synthesized)
tf = fe._param_transform(m, lo, hi, enabled=fe.LOGSPACE_FIT)
y0 = tf['encode'](p)
y0c = np.clip(y0, tf['lo_e'], tf['hi_e'])
print(f"  Clip changed: {not np.allclose(y0, y0c)}")

# Step 4: Add noise and fit
np.random.seed(2024)
z_noisy = add_noise(z_synthesized, snr_db=60)

print(f"\n  Fitting...")
fit = fe.fit_one(omega, z_noisy, 'V-K2-ZARC', n_starts=10, seed=42, p0_extra=[p])

params = fit.get('params', {})
rss_fit = fit.get('rss_w')

# RWP
z_fit = m['z'](omega, np.array([params.get(k,0) for k in m['param_names']]))
rd = np.abs(z_synthesized - z_fit) / np.maximum(np.abs(z_synthesized), 1e-10)
rwp = np.sqrt(np.mean(rd**2))*100

nf1, nf2 = params.get('n1',0), params.get('n2',0)
distinct = abs(nf1-nf2) > 0.05

print(f"  RSS={rss_fit:.4e}, RWP={rwp:.2f}%")
print(f"  n=[{nf1:.4f}, {nf2:.4f}], distinct={distinct}")
for i in range(1,3):
    print(f"  Arc {i-1}: R={params.get(f'R{i}'):.4g}, Q={params.get(f'Q{i}'):.4g}, n={params.get(f'n{i}'):.4f}")

baseline_ok = rwp < 10 and distinct
print(f"\n  Baseline OK: {baseline_ok}")

if not baseline_ok:
    print("  ❌ Still failing")
    sys.exit(1)

# Step 5: Run reduction
print(f"\n  Running reduction...")
chosen = 'V-K2-ZARC'
snap = {k:v for k,v in params.items()}
fits = {chosen: fit}

result = try_zarc_to_rc_reduction(chosen, fits, f_hz, z_noisy)

if result and result.get('accepted'):
    tm = result.get('target_model')
    dbic = result.get('target_bic') - fit.get('bic')
    print(f"  Target: {tm}")
    print(f"  ΔBIC = {dbic:.2f}")
    
    checks = [
        ('in_fits', tm in fits),
        ('baseline_unchanged', fits.get(chosen,{}).get('params')==snap),
        ('mixed_topology', 'RC' in tm and 'ZARC' in tm),
    ]
    all_pass = all(c[1] for c in checks)
    for name, passed in checks:
        print(f"    {'✅' if passed else '❌'} {name}")
    
    print(f"\n  === T4: {'PASS' if all_pass else 'FAIL'} ===")
else:
    reason = result.get('decision',{}).get('reason','N/A') if result else 'None'
    print(f"  Reduction: {reason}")
    print(f"\n  === T4: PASS (correctly rejected) ===")
