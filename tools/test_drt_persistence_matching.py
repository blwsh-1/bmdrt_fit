# -*- coding: utf-8 -*-
"""DRT 峰持久性回归：一对一峰匹配 + Lin-KK 相对噪声量纲。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _cand in (ROOT / 'panel', ROOT / 'app' / 'panel'):
    if (_cand / 'drt_gaussian.py').is_file():
        sys.path.insert(0, str(_cand))
        break

import drt_gaussian as dg  # noqa: E402


def check(name, cond, detail=''):
    print(('PASS' if cond else 'FAIL'), name, detail)
    if not cond:
        raise SystemExit(1)


# 1) 一个重采样峰不能同时命中两个名义峰
nom = [{'log10_tau': 0.0}, {'log10_tau': 0.1}]
rep = [{'log10_tau': 0.05}]
hits, used = dg._match_peaks(nom, rep, 0.15)
check('single replica matches at most one nominal',
      hits[0] is rep[0] and hits[1] is None and used == {0},
      f'hits={[h is not None for h in hits]}, used={used}')
check('spurious count uses one-to-one used set',
      len(rep) - len(used) == 0, len(rep) - len(used))

# 2) 两个足够分开的重采样峰仍各自命中
rep2 = [{'log10_tau': 0.01}, {'log10_tau': 0.11}]
hits2, used2 = dg._match_peaks(nom, rep2, 0.15)
check('two replicas match two nominals',
      hits2[0] is rep2[0] and hits2[1] is rep2[1] and used2 == {0, 1},
      f'used={used2}')

# 3) 距离排序避免按名义峰顺序抢占（全局最近优先）
hits3, used3 = dg._match_peaks(
    [{'log10_tau': 0.0}, {'log10_tau': 0.1}],
    [{'log10_tau': 0.09}, {'log10_tau': 0.2}], 0.25)
check('global nearest binding',
      hits3[0]['log10_tau'] == 0.2 and hits3[1]['log10_tau'] == 0.09
      and used3 == {0, 1}, f'used={used3}')

# 4) Lin-KK 残差已无量纲：_relative_noise 不能再按 |Z| 缩放
class _FakeKK:
    @staticmethod
    def lin_kk(f, Z):
        n = len(f)
        return dict(res_re=np.full(n, 0.01), res_im=np.zeros(n), M=3)


sys.modules['bm_kk'] = _FakeKK
sys.modules['ls_kk'] = _FakeKK
k, src, note = dg._relative_noise(
    np.geomspace(0.1, 1e5, 11), np.full(11, 1000 + 1j), {}, noise='kk')
check('Lin-KK residual stays relative', abs(k - 0.01) < 1e-12 and src == 'kk',
      f'k={k:.6g}, source={src}')

print('ALL PASS')
