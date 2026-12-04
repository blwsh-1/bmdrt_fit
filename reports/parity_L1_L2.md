# L1 正演对拍 · 面板 `circuit_builder` ↔ 内核 `bm_core.model_z`

- 频率网格：0.01–100000 Hz，48 点（等比）
- 判定：相对误差 < 1e-12
- 用例：30（3 组随机参数 × 10 种电路）；失败 0

| # | 用例 | 面板 spec | 最大相对误差 | 出现在 f/Hz | 结果 |
|---|---|---|---|---|---|
| 1 | K1 ZARC (d0) | `R + (R|Q)` | 3.310e-16 | 0.863 | PASS |
| 2 | K2 ZARC (d0) | `R + (R|Q) + (R|Q)` | 5.810e-16 | 2.42 | PASS |
| 3 | K3 ZARC (d0) | `R + (R|Q) + (R|Q) + (R|Q)` | 8.879e-16 | 2.54e+04 | PASS |
| 4 | K1 RC (d0) | `R + (R|C)` | 2.991e-16 | 105 | PASS |
| 5 | K1 ZARC + L (d0) | `R + (R|Q) + L` | 8.878e-16 | 2.3e+03 | PASS |
| 6 | K1 ZARC + W (d0) | `R + (R|Q) + W` | 0.000e+00 | 0.01 | PASS |
| 7 | K1 ZARC + Wo (d0) | `R + (R|Q) + Wo` | 3.251e-16 | 37.5 | PASS |
| 8 | K1 ZARC + Ws (d0) | `R + (R|Q) + Ws` | 9.527e-16 | 2.3e+03 | PASS |
| 9 | K2 ZARC + Wo + L (d0) | `R + (R|Q) + (R|Q) + Wo + L` | 6.068e-16 | 583 | PASS |
| 10 | K2 ZARC + Ws (d0) | `R + (R|Q) + (R|Q) + Ws` | 5.047e-16 | 0.863 | PASS |
| 11 | K1 ZARC (d1) | `R + (R|Q)` | 2.566e-16 | 0.0783 | PASS |
| 12 | K2 ZARC (d1) | `R + (R|Q) + (R|Q)` | 5.258e-16 | 0.613 | PASS |
| 13 | K3 ZARC (d1) | `R + (R|Q) + (R|Q) + (R|Q)` | 6.856e-16 | 74.5 | PASS |
| 14 | K1 RC (d1) | `R + (R|C)` | 3.700e-16 | 822 | PASS |
| 15 | K1 ZARC + L (d1) | `R + (R|Q) + L` | 7.539e-16 | 37.5 | PASS |
| 16 | K1 ZARC + W (d1) | `R + (R|Q) + W` | 3.227e-16 | 583 | PASS |
| 17 | K1 ZARC + Wo (d1) | `R + (R|Q) + Wo` | 1.510e-16 | 9.52 | PASS |
| 18 | K1 ZARC + Ws (d1) | `R + (R|Q) + Ws` | 3.383e-16 | 0.309 | PASS |
| 19 | K2 ZARC + Wo + L (d1) | `R + (R|Q) + (R|Q) + Wo + L` | 3.825e-16 | 583 | PASS |
| 20 | K2 ZARC + Ws (d1) | `R + (R|Q) + (R|Q) + Ws` | 5.889e-16 | 1e+05 | PASS |
| 21 | K1 ZARC (d2) | `R + (R|Q)` | 4.995e-16 | 37.5 | PASS |
| 22 | K2 ZARC (d2) | `R + (R|Q) + (R|Q)` | 4.373e-16 | 37.5 | PASS |
| 23 | K3 ZARC (d2) | `R + (R|Q) + (R|Q) + (R|Q)` | 5.573e-16 | 294 | PASS |
| 24 | K1 RC (d2) | `R + (R|C)` | 3.427e-16 | 1.16e+03 | PASS |
| 25 | K1 ZARC + L (d2) | `R + (R|Q) + L` | 3.616e-16 | 0.613 | PASS |
| 26 | K1 ZARC + W (d2) | `R + (R|Q) + W` | 0.000e+00 | 0.01 | PASS |
| 27 | K1 ZARC + Wo (d2) | `R + (R|Q) + Wo` | 5.263e-16 | 583 | PASS |
| 28 | K1 ZARC + Ws (d2) | `R + (R|Q) + Ws` | 2.006e-16 | 0.11 | PASS |
| 29 | K2 ZARC + Wo + L (d2) | `R + (R|Q) + (R|Q) + Wo + L` | 2.188e-16 | 0.863 | PASS |
| 30 | K2 ZARC + Ws (d2) | `R + (R|Q) + (R|Q) + Ws` | 1.922e-16 | 0.0783 | PASS |

## 参数名映射

- `R + (R|Q)` → 面板 `['Rs', 'R1', 'Q1', 'n1']` ；内核 `R_inf/W/pi/tau/phi/zeta`
- `R + (R|Q) + (R|Q)` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'R2', 'Q2', 'n2']` ；内核 `R_inf/W/pi/tau/phi/zeta`
- `R + (R|Q) + (R|Q) + (R|Q)` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'R2', 'Q2', 'n2', 'R3', 'Q3', 'n3']` ；内核 `R_inf/W/pi/tau/phi/zeta`
- `R + (R|C)` → 面板 `['Rs', 'R1', 'C1']` ；内核 `R_inf/W/pi/tau/phi/zeta`
- `R + (R|Q) + L` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'L1']` ；内核 `R_inf/W/pi/tau/phi/zeta + L`
- `R + (R|Q) + W` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'sigma1']` ；内核 `R_inf/W/pi/tau/phi/zeta + Aw`
- `R + (R|Q) + Wo` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'Rw1', 'taud1']` ；内核 `R_inf/W/pi/tau/phi/zeta + Rwo/tauD`
- `R + (R|Q) + Ws` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'Rws1', 'taus1']` ；内核 `R_inf/W/pi/tau/phi/zeta + Rws/tauD`
- `R + (R|Q) + (R|Q) + Wo + L` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'R2', 'Q2', 'n2', 'Rw1', 'taud1', 'L1']` ；内核 `R_inf/W/pi/tau/phi/zeta + Rwo/tauD + L`
- `R + (R|Q) + (R|Q) + Ws` → 面板 `['Rs', 'R1', 'Q1', 'n1', 'R2', 'Q2', 'n2', 'Rws1', 'taus1']` ；内核 `R_inf/W/pi/tau/phi/zeta + Rws/tauD`

---

# L2 指标对拍 · 面板 `_resid_quality` ↔ 内核 `spectrum_metrics.metrics`

- 同一组 (f, Z, Zm)，两边各算一次
- 判定：`rwp_w / rms_rel ≡ √2`（谱文件逐点分母口径不同，非 bug，`spectrum_metrics` 已注明），`acf` 逐位相等

| 残差形态 | 面板 rwp（不加权） | 面板 rwp_w | 内核 rms_rel | rwp_w/rms_rel | 面板 acf | 内核 acf | 结果 |
|---|---|---|---|---|---|---|---|
| 白噪声 1% | 1.3494% | 1.3427% | 0.9494% | 1.414214 | 0.3041 | 0.3041 | PASS |
| 低频结构偏差 | 2.4034% | 2.4012% | 1.6979% | 1.414214 | 0.8353 | 0.8353 | PASS |
| 高频单点尖刺 | 3.6141% | 2.3717% | 1.6771% | 1.414214 | 0.0032 | 0.0032 | PASS |

## 结论与登记

- `acf` 两边逐位相等（最大差 0.0e+00）；`rwp_w/rms_rel` 恒为 √2（偏差 < 1e-12）。
- **P2 · 同名不同量**：面板 `rwp_w` 与内核 `rms_rel` 差 √2，两个数都叫"相对残差"。比值型门槛（`1.5×`）不受影响；**绝对阈值**（`ADOPT_DELTA=0.3` 个百分点、README 里的"Rwp<2%"之类）会受 √2 影响，跨引擎引用时必须换算。
- **P2 · 面板多算一个 `rwp`（不加权）**，内核无对应量；注释自述"只作展示"，但结果表并列两个 Rwp，B3 需核对前端标签是否会把不加权值当结论读。
- **P2 · 重复实现**：`_acf_max` 是 `bm_experiments.acf_max` 的逐行拷贝，同式不同源，应改为 import。
