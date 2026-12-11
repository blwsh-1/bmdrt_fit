# 状态导纳模型工具包（独立，不影响 LS）

## 定位

这是书里法拉第导纳模型族（L0/L1/L2/Ln）的**独立实现**，用于机理层分析。
与 LS 面板完全隔离：

- 不 import `panel/` 或 `tools/` 下的任何模块；
- 不注册模型到 `fit_engine.MODELS` / `FAMILY_MODELS`；
- 不改 `panel/` 下任何文件（已用 sha256 基线验证）；
- 面板的判型、BIC、K 选择、UI 全部保持原样。

## 模型族（16 个，四象限 + 扩散全覆盖）

| key | 导纳式 | 参数 | 出处 |
|---|---|---|---|
| `L0` | `1/Rt` | 3（+CPE 1） | 只有 E，单弧 |
| `L1c` | `1/Rt + B/(a+jω)`, B<0 | 6 | 书 p.47–49，Rp 三分支（含负阻，已验证） |
| `L1i` | `1/Rt + 1/(R0+jωL)` | 6 | 书 p.51 式(4.2.9)，R0/L 恒正 |
| `L2` | `1/Rt + (A+jωB)/(D−ω²+jωT)` | 9 | 书 p.59 式(4.3.2)，**四象限 I/II/III/IV 全覆盖** |
| `L2IV` | 同上，A<0,B<0 旧版 | 7 | 向后兼容，与旧 TwoState 结果对齐 |
| `Ln2/Ln3` | `1/Rt + ΣB_i/(a_i+jω)` | 10/13 | 书 p.41 式(3.2.12)，**每支路 B_i 可正可负** |
| `L0/L1c/Ln2` + `_W/_O/_T` | 法拉第支路串扩散 | +1/+2 | 书第6章 W/O/T 精确式 |

公共外环：`Z = Rs + 1/(Y_F + jωCdl)`，Cdl 可换 CPE(Q,n)。
扩散拓扑：`Z_F = Rt + Z_diff` 再与 Cdl 并联（书 p.112），不是简单外串。
`L1/Ln/L2` 的符号参数用 `exp(正)−exp(负)` 跨越零点，锚点起点保证四象限可达。

## 用法

```bash
# 在 D:/bmdrt_fit 下，用自带 runtime
python state_admittance/cli.py --list
python state_admittance/cli.py --case "MoO3-环氧化-1V"
python state_admittance/cli.py --compare --prefix MoO3 --starts 16
```

或作为库：

```python
import state_admittance as sa
r = sa.fit(f, z, 'L2', n_starts=16)   # f: Hz, z: complex
print(r['rwp_w'], r['derived'])
```

## 输出

`reports/state_admittance_compare.json` — 四条谱 × 六模型结果表。

## 覆盖核验（2026-12-09，四项缺口已补齐）

- `_verify_quadrants.py`：书 I/II/III/IV 四象限合成谱，L2 全部 rwp≈0 且符号/分类正确。
- `_verify_mixed_ln.py`：Ln 容+感混合支路，混合/双感抗 rwp=0；双容抗有参数分歧
  （阻抗等价、偏差 0.3%），属可辨识性问题非模型域缺失。
- `_verify_diffusion.py`：W/O/T 三种扩散，rwp=0 且 Z0/B 精确恢复；低频极限
  W 45°/O 0°/T −90°，高频均回 45°，与书 p.264 一致。
- `_verify_negR.py`：L1c 的 Rp>Rt 与 Rp<0 两支均可拟合，分支判定正确。

## 已知结论（2026-12-09）

1. L1 感抗书原型 `Rt∥(R0+L)` 优于面板串联 L；面板串联 L 拟出负值，是数值补偿。
2. L2 在 0.9V 两条谱上反而差于 L1（5.70%/5.88% vs 2.87%/2.72%），
   Ln3 全谱最优（1.76%–2.66%）；说明 0.9V 下多态强耦合不适合这两条谱。
3. 全象限 L2（9 参数）在四条 IV 谱上与旧 L2IV（7 参数）结果完全一致，
   向后兼容；Ln3 比 Ln2 改善小，符合"窗口内主要两个时间常数"。
