# -*- coding: utf-8 -*-
"""通用 EIS 等效电路构建器：用字符串描述任意串并联组合，自动生成拟合模型。

**实现在内核 `bm_topo.py`**（`bmdrt/bm_topo.py`）。本文件只做两件事：
把电路串编译成 `MODELS` 里那种模型 dict，以及维护内置模板目录。贝叶斯侧的
`nested` / `adr` 也编译成同一套 spec，两侧不再各存一份正演代码——以前加一个
拓扑要在 8 处同步改，已经出现过「图按 R+L 画、模型其实是 R∥L」的不同步。

语法：
  '+'   串联      '||' 或 '|'   并联      括号分组
  元件：R(电阻) C(电容) Q(CPE，导纳系数) W(半无限扩散) Wo(有限扩散) L(感抗)
        RL(R∥L，参数 R+τ，与 bmdrt.bm_top.z_rl_parallel 同式)
        Qw(CPE，窗口幅值参数化，与 bmdrt.bm_top.z_cpe 同式；需 build_circuit(w_ref=...))
        Ws(有限长透射，tanh，与 bm_diff.z_wshort 同式)
  缩写：ARC = (R|Q)，RC = (R|C)，CPE = Q

n/a 族（T15–T18）由 na_family.py 的**递归并联原语**生成，见 register_templates()。

示例：
  'R + (R|Q)'                Rs + 单个 R‖CPE 弧
  'R + (R|Q) + (R|Q) + W'    Rs + 双弧 + 扩散
  'R + (R|Q) + L'            Rs + 弧 + 感抗（正虚部）
  'R + ARC + ARC'            同上，缩写写法

产出的 dict 与 fit_engine.MODELS 中的条目同构（z / unpack / init / bounds / nparam），
因此可直接注册进 MODELS，批量、决策、手动脚本自动识别。
`backend='jax'` 时额外给一个 `jz(omega, p)`，供 numpyro 前向使用（同一条树）。

注意：构建器负责"把电路变成可拟合模型"，不保证该电路在物理上适合你的数据。
模型选择仍由 fit_engine.decide_topology() 的 BIC + 门判据完成。
"""
import os
import sys

import numpy as np

# 拓扑/求值器在内核里，面板只是调用方。server.py 虽然也插了 ROOT，但独立脚本
# （画图、批量拟合）经常只 import 本文件，所以这里自己兜一次 sys.path。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import bm_topo
from bm_topo import (ELEMENTS, EXPANSIONS,  # noqa: F401  （兼容旧导入路径）
                     Node as _Node,
                     assign_params as _assign_params,
                     parse as _parse,
                     tokenize as _tokenize)

from na_family import register_na_family, na_catalog, NA_CONFIGS


def _eval(node, w, pm, w_ref=None):
    """numpy 求值（保留旧签名；实现在 bm_topo.eval_node）。"""
    return bm_topo.eval_node(node, np.asarray(w, float), pm, w_ref, np)


def build_circuit(spec, description='', w_ref=None, n_max=1.0, neg_r=False,
                  backend='np'):
    """把电路描述串编译成可直接放进 MODELS 的模型 dict。

    n_max：CPE 指数上界，默认 1.0（普通 CPE/双层电容）。超电容、多孔阻塞
           电极要给 >1；上限 1.5 够用，再大 Z 在低频会反向发散。
    neg_r：允许第 2 个及以后的 R 取负（吸附/钝化体系的感抗环）。第一个 R
           （惯例为 Rs）始终保持正——串联欧姆电阻跑负是拟合伪影。
    backend：'np'（默认）只给 numpy 正演；'jax' 额外给 `jz(omega, p)`，
           参数可以是 tracer，供 numpyro 追踪（自定义电路跑贝叶斯用）。
    """
    ov = {}
    if neg_r:
        ov['R'] = dict(lo=-1e7, first_lo=1e-3)
    if n_max > 1.0:
        ov['Q'] = dict(n_hi=float(n_max))
        ov['Qw'] = dict(n_hi=float(n_max))
    model = bm_topo.compile_spec(spec, overrides=ov)
    names = list(model.names)
    los, his = list(model.bounds[0]), list(model.bounds[1])

    def zfun(w, p):
        return model.z_np(np.asarray(w, dtype=float), dict(zip(names, p)), w_ref)

    def initfun(w, z):
        return model.init_from(np.asarray(w, float), z)

    def unpack(p):
        d = dict(zip(names, p))
        # 决策逻辑依赖 Rs：若首个元件是串联 R，给一个别名
        first = model.root
        while first.kind == 'series':
            first = first.children[0]
        if first.kind == 'elem' and first.elem == 'R':
            d['Rs'] = d[first.params[0][0]]
        return d

    out = dict(nparam=len(names), z=zfun, unpack=unpack, init=initfun,
               bounds=(los, his), spec=spec, circuit=spec,
               description=description, param_names=names,
               backend=backend,
               # 标记：任意拓扑，不能假定「第一个 R = Rs = 高频截距」
               custom=True)
    if backend == 'jax':
        out['jz'] = lambda omega, p: model.z_jax(omega, dict(zip(names, p)), w_ref)
    return out


# ---------- 内置模板（覆盖常见 EIS 数据） ----------
CATALOG = [
    ('T01_R',        'R',                         '纯电阻（无弧）'),
    ('T02_RC',       'R + (R|C)',                 'Rs + 单 RC 弧（理想电容）'),
    ('T03_RQ',       'R + ARC',                   'Rs + 单 R‖CPE 弧'),
    ('T04_RQ_W',     'R + ARC + W',               '单弧 + 半无限扩散'),
    ('T05_RQ_Wo',    'R + ARC + Wo',              '单弧 + 有限长扩散'),
    ('T06_RQ_L',     'R + ARC + L',               '单弧 + 感抗（正虚部数据）'),
    ('T07_R_RQ',     'R + ARC + R',               '单弧 + 串联电阻'),
    ('T08_2RQ',      'R + ARC + ARC',             '双弧'),
    ('T09_3RQ',      'R + ARC + ARC + ARC',       '三弧'),
    ('T10_2RQ_W',    'R + ARC + ARC + W',         '双弧 + 半无限扩散'),
    ('T11_2RQ_Wo',   'R + ARC + ARC + Wo',        '双弧 + 有限长扩散'),
    ('T12_RQ_C',     'R + ARC + C',               '单弧 + 串联电容'),
    ('T13_L_RQ',     'R + L + ARC',               '感抗在前的弧'),
    ('T14_RQ_RC',    'R + ARC + (R|C)',           'CPE 弧 + 理想 RC 弧'),
]

#: n/a 族由 na_family 的递归并联原语生成，不再硬编码描述串。
NA_CATALOG = na_catalog(NA_CONFIGS)


def register_templates(models, prefix_note=True):
    """把 CATALOG（V 族）与 NA_CATALOG（n/a 族）写入 models，返回模板名列表。"""
    made = []
    for name, spec, desc in CATALOG:
        models[name] = build_circuit(spec, desc if prefix_note else '')
        made.append(name)
    made += register_na_family(models)
    return made
