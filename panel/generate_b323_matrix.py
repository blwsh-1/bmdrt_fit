# -*- coding: utf-8 -*-
"""
B-3.2.3: Generate corrected test matrix with programmatic tau/Q calculation.
Outputs a JSON matrix for review before execution.
"""
import json, numpy as np

def tau_zarc(R, Q, n):
    return (R * Q) ** (1.0 / n)

def f_peak(tau):
    return 1.0 / (2 * np.pi * tau)

def Q_from_tau(R, tau, n):
    """Inverse: given R, target tau, n -> Q"""
    return tau**n / R

# ============================================================
# Baseline reference
# ============================================================
RS = 10.0
N0_BASE, N1_BASE = 0.95, 0.90
R0_BASE, R1_BASE = 100.0, 200.0
Q0_BASE, Q1_BASE = 1e-4, 5e-4

TAU0_BASE = tau_zarc(R0_BASE, Q0_BASE, N0_BASE)
TAU1_BASE = tau_zarc(R1_BASE, Q1_BASE, N1_BASE)
TAU_RATIO_BASE = TAU1_BASE / TAU0_BASE

print("=== Baseline Reference ===")
print(f"  Arc0: R={R0_BASE}, Q={Q0_BASE}, n={N0_BASE}, tau={TAU0_BASE:.6f}s, f_peak={f_peak(TAU0_BASE):.2f}Hz")
print(f"  Arc1: R={R1_BASE}, Q={Q1_BASE}, n={N1_BASE}, tau={TAU1_BASE:.6f}s, f_peak={f_peak(TAU1_BASE):.2f}Hz")
print(f"  tau_ratio={TAU_RATIO_BASE:.3f}")

matrix = []
spectrum_id = 0

# ============================================================
# Scan A: tau separation (fixed R ratio=2:1, n=0.95/0.90)
# ============================================================
print("\n=== Scan A: tau separation ===")
tau_targets = [30, 20, 10, 5, 3, 2, 1.5]

for ratio in tau_targets:
    # Arc1 fixed
    tau1 = TAU1_BASE
    tau0 = tau1 / ratio
    
    # Arc0: R=100, n=0.95, solve for Q
    Q0 = Q_from_tau(R0_BASE, tau0, N0_BASE)
    
    # Verify
    actual_tau0 = tau_zarc(R0_BASE, Q0, N0_BASE)
    actual_ratio = tau1 / actual_tau0
    
    for snr in [60, 40]:
        for freq_name, f_hz in [('mid', np.logspace(-1, 5, 80)), ('wide', np.logspace(-2, 6, 120))]:
            spectrum_id += 1
            sid = f"A_tau{ratio}_{snr}_{freq_name}"
            
            entry = {
                'scan': 'A',
                'test_id': sid,
                'spectrum_id': spectrum_id,
                'Rs': RS,
                'arc0': {'type': 'ZARC', 'R': R0_BASE, 'Q': float(Q0), 'n': N0_BASE},
                'arc1': {'type': 'ZARC', 'R': R1_BASE, 'Q': Q1_BASE, 'n': N1_BASE},
                'model': 'V-K2-ZARC',
                'tau_ratio_target': ratio,
                'tau_ratio_actual': float(actual_ratio),
                'tau0': float(actual_tau0),
                'tau1': float(tau1),
                'f_peak0': float(f_peak(actual_tau0)),
                'f_peak1': float(f_peak(tau1)),
                'snr_db': snr,
                'freq_range': freq_name,
                'n_points': len(f_hz),
                'seed': spectrum_id * 1000,
                'is_challenge': ratio <= 2,
                'research_question': 'At what tau separation does parameter recovery degrade?',
            }
            matrix.append(entry)
            
            if snr == 60 and freq_name == 'mid':
                print(f"  ratio={ratio:5.1f}x: Q0={Q0:.6e}, actual_ratio={actual_ratio:.2f}, "
                      f"f_peak0={f_peak(actual_tau0):.1f}Hz {'[CHALLENGE]' if ratio<=2 else ''}")

# ============================================================
# Scan B: R ratio (fixed tau ratio=10, n=0.95/0.90)
# ============================================================
print("\n=== Scan B: R ratio ===")
tau0_fixed = TAU0_BASE
tau1_fixed = 10 * tau0_fixed
r_ratios = [(100, 100), (100, 200), (100, 500), (100, 1000)]

for r0, r1 in r_ratios:
    Q0 = Q_from_tau(r0, tau0_fixed, N0_BASE)
    Q1 = Q_from_tau(r1, tau1_fixed, N1_BASE)
    
    actual_tau0 = tau_zarc(r0, Q0, N0_BASE)
    actual_tau1 = tau_zarc(r1, Q1, N1_BASE)
    actual_ratio = actual_tau1 / actual_tau0
    
    for snr in [60, 40]:
        for freq_name in ['mid', 'wide']:
            spectrum_id += 1
            sid = f"B_R{r0}:{r1}_{snr}_{freq_name}"
            
            entry = {
                'scan': 'B',
                'test_id': sid,
                'spectrum_id': spectrum_id,
                'Rs': RS,
                'arc0': {'type': 'ZARC', 'R': r0, 'Q': float(Q0), 'n': N0_BASE},
                'arc1': {'type': 'ZARC', 'R': r1, 'Q': float(Q1), 'n': N1_BASE},
                'model': 'V-K2-ZARC',
                'tau_ratio_target': 10,
                'tau_ratio_actual': float(actual_ratio),
                'r_ratio': f"{r0}:{r1}",
                'tau0': float(actual_tau0),
                'tau1': float(actual_tau1),
                'f_peak0': float(f_peak(actual_tau0)),
                'f_peak1': float(f_peak(actual_tau1)),
                'snr_db': snr,
                'freq_range': freq_name,
                'n_points': 80 if freq_name == 'mid' else 120,
                'seed': spectrum_id * 1000,
                'is_challenge': max(r0,r1)/min(r0,r1) >= 5,
                'research_question': 'How does arc strength imbalance affect identifiability?',
            }
            matrix.append(entry)
            
            if snr == 60 and freq_name == 'mid':
                print(f"  R={r0}:{r1}: Q0={Q0:.6e}, Q1={Q1:.6e}, tau_ratio={actual_ratio:.2f}")

# ============================================================
# Scan C: Noise sensitivity (baseline params)
# ============================================================
print("\n=== Scan C: Noise ===")
snr_levels = [80, 60, 40, 30]

for snr in snr_levels:
    for freq_name in ['mid', 'wide']:
        spectrum_id += 1
        sid = f"C_snr{snr}_{freq_name}"
        
        entry = {
            'scan': 'C',
            'test_id': sid,
            'spectrum_id': spectrum_id,
            'Rs': RS,
            'arc0': {'type': 'ZARC', 'R': R0_BASE, 'Q': Q0_BASE, 'n': N0_BASE},
            'arc1': {'type': 'ZARC', 'R': R1_BASE, 'Q': Q1_BASE, 'n': N1_BASE},
            'model': 'V-K2-ZARC',
            'tau_ratio_actual': float(TAU_RATIO_BASE),
            'snr_db': snr,
            'freq_range': freq_name,
            'n_points': 80 if freq_name == 'mid' else 120,
            'seed': spectrum_id * 1000,
            'is_challenge': snr <= 30,
            'research_question': 'At what noise level does fitting quality degrade?',
        }
        matrix.append(entry)
        
        if freq_name == 'mid':
            print(f"  SNR={snr}dB{' [HIGH NOISE CHALLENGE]' if snr<=30 else ''}")

# ============================================================
# Scan D: n combinations (fixed tau, fixed R)
# ============================================================
print("\n=== Scan D: n combinations ===")
n_combos = [
    (0.95, 0.90, "D1: standard"),
    (1.00, 1.00, "D2: both RC-equivalent"),
    (1.00, 0.85, "D3: one RC, one non-ideal"),
    (0.85, 0.85, "D4: both non-ideal"),
    (0.99, 0.85, "D5: near reduction boundary"),
]

for n0, n1, desc in n_combos:
    Q0 = Q_from_tau(R0_BASE, TAU0_BASE, n0)
    Q1 = Q_from_tau(R1_BASE, TAU1_BASE, n1)
    
    for freq_name in ['mid', 'wide']:
        spectrum_id += 1
        sid = f"D_{desc.split(':')[0]}_{freq_name}"
        
        entry = {
            'scan': 'D',
            'test_id': sid,
            'spectrum_id': spectrum_id,
            'Rs': RS,
            'arc0': {'type': 'ZARC', 'R': R0_BASE, 'Q': float(Q0), 'n': n0},
            'arc1': {'type': 'ZARC', 'R': R1_BASE, 'Q': float(Q1), 'n': n1},
            'model': 'V-K2-ZARC',
            'tau0': float(TAU0_BASE),
            'tau1': float(TAU1_BASE),
            'tau_ratio_actual': float(TAU_RATIO_BASE),
            'n0': n0, 'n1': n1,
            'desc': desc,
            'snr_db': 60,
            'freq_range': freq_name,
            'n_points': 80 if freq_name == 'mid' else 120,
            'seed': spectrum_id * 1000,
            'is_challenge': n0 >= 0.99 or n1 >= 0.99,
            'research_question': 'How does n affect identifiability and reduction eligibility?',
            'reduction_note': f'n0={n0} {"eligible" if n0>0.99 else "NOT eligible"}, n1={n1} {"eligible" if n1>0.99 else "NOT eligible"}',
        }
        matrix.append(entry)
        
        if freq_name == 'mid':
            print(f"  {desc}: n=({n0},{n1}), Q0={Q0:.6e}, Q1={Q1:.6e} | {entry['reduction_note']}")

# ============================================================
# Scan E: Order swap (reverse direction only, reuse A's spectra)
# ============================================================
print("\n=== Scan E: Order swap (reverse only) ===")
# For each tau ratio in A at 60dB mid, add reverse fit using SAME spectrum
a_mid_60 = [e for e in matrix if e['scan'] == 'A' and e['snr_db'] == 60 and e['freq_range'] == 'mid']

for orig in a_mid_60:
    spectrum_id += 1
    ratio = orig['tau_ratio_target']
    
    # Swap arcs
    swapped_entry = {
        'scan': 'E',
        'test_id': f"E_swap_tau{ratio}",
        'spectrum_id': spectrum_id,
        'swap_of_spectrum_id': orig['spectrum_id'],
        'Rs': RS,
        'arc0': orig['arc1'],  # swapped
        'arc1': orig['arc0'],  # swapped
        'model': 'V-K2-ZARC',
        'tau_ratio_target': ratio,
        'snr_db': 60,
        'freq_range': 'mid',
        'n_points': 80,
        'seed': orig['seed'],  # SAME seed = SAME noise!
        'research_question': 'Is order invariance maintained across tau separations?',
    }
    matrix.append(swapped_entry)
    print(f"  tau={ratio}x: swap of spectrum {orig['spectrum_id']}, same seed={orig['seed']}")

# ============================================================
# Dedup check and summary
# ============================================================
print(f"\n{'='*60}")
print("Matrix Summary")
print(f"{'='*60}")

# Count by scan
from collections import Counter
scan_counts = Counter(e['scan'] for e in matrix)
print(f"\  Total entries: {len(matrix)}")
for scan in ['A', 'B', 'C', 'D', 'E']:
    print(f"  Scan {scan}: {scan_counts.get(scan, 0)} tests")

# Check for duplicate spectrum configs
configs = {}
for e in matrix:
    key = (e['Rs'], 
           e['arc0']['R'], e['arc0']['Q'], e['arc0']['n'],
           e['arc1']['R'], e['arc1']['Q'], e['arc1']['n'],
           e.get('snr_db'), e.get('freq_range'))
    if key in configs:
        print(f"  ⚠ Duplicate: {e['test_id']} matches {configs[key]['test_id']}")
    else:
        configs[key] = e

unique_count = len(configs)
print(f"\  Unique spectrum configs: {unique_count}")
print(f"  Total fits needed: {len(matrix)} (including swap reverses)")

# Save
with open(r'D:/bmdrt_fit/panel/B323_test_matrix.json', 'w', encoding='utf-8') as f:
    json.dump(matrix, f, indent=2, ensure_ascii=False, default=str)

print(f"\nMatrix saved to B323_test_matrix.json")
print(f"Review before execution.")
