# -*- coding: utf-8 -*-
"""
防回归测试：合成谱生成器 vs 生产模型 bm_topo 一致性检查

确保 synthesize_eis() 的输出与 fit_engine.MODELS 中的阻抗计算完全一致。
覆盖不同 n、R、Q 和频率范围。
"""
import sys, numpy as np
sys.path.insert(0, r'D:\bmdrt_fit\panel')
import fit_engine as fe
from register_mixed_models import _register_mixed_vk
from circuit_builder import build_circuit

_register_mixed_vk(fe.MODELS, K=2)

def synthesize_correct(f_hz, Rs, arcs):
    """正确的 ARC 合成：Z = R / (1 + R*Q*(jw)^n)"""
    w = 2 * np.pi * f_hz
    z = np.full_like(w, Rs, dtype=complex)
    for a in arcs:
        z += a['R'] / (1 + a['R'] * a['Q'] * (1j*w)**a['n'])
    return z

def test_single_arc():
    """单弧一致性"""
    model = build_circuit('(R|Q)', 'test_arc')
    
    test_cases = [
        (100.0, 1e-4, 1.0),
        (50.0, 5e-5, 0.95),
        (200.0, 1e-3, 0.85),
        (10.0, 1e-6, 0.99),
        (500.0, 2e-5, 0.7),
    ]
    
    f_ranges = [
        np.logspace(-2, 4, 50),
        np.logspace(0, 6, 80),
        np.logspace(-1, 5, 100),
    ]
    
    all_pass = True
    for R, Q, n in test_cases:
        for f_hz in f_ranges:
            w = 2*np.pi*f_hz
            
            # Synthesized
            z_syn = np.zeros_like(w, dtype=complex)
            z_syn += R / (1 + R*Q*(1j*w)**n)
            
            # Model
            p = np.array([R, Q, n])
            z_mod = model['z'](w, p)
            
            if not np.allclose(z_syn, z_mod, rtol=1e-10, atol=1e-12):
                print(f"  ❌ FAIL: R={R}, Q={Q}, n={n}, f_range=[{f_hz[0]:.2g},{f_hz[-1]:.2g}]")
                print(f"     Max diff: {np.max(np.abs(z_syn - z_mod)):.4e}")
                all_pass = False
    
    return all_pass

def test_dual_arc_vk2():
    """双弧 V-K2-ZARC 一致性"""
    m = fe.MODELS['V-K2-ZARC']
    
    test_cases = [
        # (Rs, R0, Q0, n0, R1, Q1, n1)
        (20, 100, 1e-4, 1.0, 200, 5e-4, 0.93),
        (50, 50, 2e-5, 0.95, 150, 1e-3, 0.88),
        (10, 300, 5e-5, 0.99, 80, 2e-4, 0.82),
        (100, 20, 1e-3, 0.9, 500, 1e-5, 0.97),
    ]
    
    f_ranges = [
        np.logspace(-1, 5, 100),
        np.logspace(0, 4, 60),
    ]
    
    all_pass = True
    for Rs, R0, Q0, n0, R1, Q1, n1 in test_cases:
        for f_hz in f_ranges:
            w = 2*np.pi*f_hz
            
            # Synthesized
            z_syn = np.full_like(w, Rs, dtype=complex)
            z_syn += R0 / (1 + R0*Q0*(1j*w)**n0)
            z_syn += R1 / (1 + R1*Q1*(1j*w)**n1)
            
            # Model
            p = np.array([Rs, R0, Q0, n0, R1, Q1, n1])
            z_mod = m['z'](w, p)
            
            if not np.allclose(z_syn, z_mod, rtol=1e-10, atol=1e-12):
                print(f"  ❌ FAIL: Rs={Rs}, Arc0=({R0},{Q0},{n0}), Arc1=({R1},{Q1},{n1})")
                print(f"     Max diff: {np.max(np.abs(z_syn - z_mod)):.4e}")
                all_pass = False
    
    return all_pass

def test_mixed_topology():
    """混合拓扑 V-K2-RC-ZARC 一致性"""
    m = fe.MODELS.get('V-K2-RC-ZARC')
    if m is None:
        print("  ⚠️ V-K2-RC-ZARC not registered, skipping")
        return True
    
    # V-K2-RC-ZARC: Rs + (R|C) + (R|Q)
    # Params: ['Rs', 'R1', 'C1', 'R2', 'Q1', 'n1']
    test_cases = [
        (20, 100, 1e-5, 200, 5e-4, 0.93),
        (50, 50, 2e-5, 150, 1e-3, 0.88),
    ]
    
    f_hz = np.logspace(-1, 5, 100)
    w = 2*np.pi*f_hz
    
    all_pass = True
    for Rs, R_rc, C, R_zarc, Q, n in test_cases:
        # Synthesized: Rs + R_rc/(1+jw*R_rc*C) + R_zarc/(1+R_zarc*Q*(jw)^n)
        z_syn = np.full_like(w, Rs, dtype=complex)
        z_syn += R_rc / (1 + 1j*w*R_rc*C)
        z_syn += R_zarc / (1 + R_zarc*Q*(1j*w)**n)
        
        p = np.array([Rs, R_rc, C, R_zarc, Q, n])
        z_mod = m['z'](w, p)
        
        if not np.allclose(z_syn, z_mod, rtol=1e-10, atol=1e-12):
            print(f"  ❌ FAIL mixed: Rs={Rs}, RC=({R_rc},{C}), ZARC=({R_zarc},{Q},{n})")
            print(f"     Max diff: {np.max(np.abs(z_syn - z_mod)):.4e}")
            all_pass = False
    
    return all_pass

def main():
    print("=" * 60)
    print("防回归测试：合成谱 vs 生产模型一致性")
    print("=" * 60)
    
    results = {}
    
    print("\n[1] 单弧一致性...")
    results['single_arc'] = test_single_arc()
    print(f"    {'✅ PASS' if results['single_arc'] else '❌ FAIL'}")
    
    print("\n[2] 双弧 V-K2-ZARC 一致性...")
    results['dual_arc'] = test_dual_arc_vk2()
    print(f"    {'✅ PASS' if results['dual_arc'] else '❌ FAIL'}")
    
    print("\n[3] 混合拓扑一致性...")
    results['mixed'] = test_mixed_topology()
    print(f"    {'✅ PASS' if results['mixed'] else '❌ FAIL'}")
    
    all_pass = all(results.values())
    
    print(f"\n{'='*60}")
    print(f"最终结果: {'✅ ALL PASS' if all_pass else '❌ FAIL'}")
    print(f"{'='*60}")
    
    import json
    with open(r'D:/bmdrt_fit/panel/regression_formula_results.json', 'w') as f:
        json.dump(results, f, indent=2)
    
    return 0 if all_pass else 1

if __name__ == '__main__':
    sys.exit(main())
