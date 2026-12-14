# X 族正式注册与端到端验证（2026-12-14）

基于 bmdrt_fit `a51786a`。X 族沿用 V 的 K=1–4 ZARC 骨架，只把一个扩散元件嵌入第 1 弧；三种连接拓扑 × W/Ws/Wo × K1–4 = **36 个模型**。本轮不是独立实验脚本，而是正式注册进 `panel/fit_engine.py` 的 `MODELS` / `FAMILY_MODELS` / `expand_models` / `name_family`，并接入面板、决策、电路图与导出。

## 结果摘要

- 注册与结构测试：**56/56** 通过（含与 `arcpos.py` 的 K=1 电路串逐字一致）。
- 合成谱：144 行（36 模型 × clean / 1% noise / overlap / boundary），**完整保存 `all_starts_p` 与 `all_starts_cost`**，记录计划 8 / 实际起点 / 成功起点 / 早停。
- V/X 同观测竞争：72 对；X 按 RWP_w 更低 47 对、按 BIC 更低 47 对——**不据此宣布 X 胜出**。
- 8 条 MoO₃ 真实谱：经生产 `fit_spectrum(models=['VX'])` + `decide`；VX 选中 X 7 条，但 X 自有 RWP 最低且被选中 0 条——说明决策并非只看 RWP。
- V 族零回归：8 条谱、同一 V 模型 RWP_w/BIC 差异 **0** 处。
- 面板端到端：**10/10** 通过（族选择、拟合、候选表、电路图、导出、会话保存/重载）。
- 诚实清单：合成恢复未通过 1 模型，可辨识性告警 29 模型，挑战场景待验证 7 模型，见 `X_FAMILY_VALIDATION_REPORT.md` 第 2 节。

## 文件

| 文件 | 内容 |
|---|---|
| `X_FAMILY_VALIDATION_REPORT.md` | 主报告 + 36 模型状态清单 |
| `x_registration_tests.json` / `.md` | 注册/结构/族键/电路串测试 |
| `x_synthetic_results.json` / `x_synthetic_report.md` | 144 行合成恢复（含完整起点参数与 cost） |
| `x_synthetic_summary.json` / `x_synth.log` | 汇总与运行日志 |
| `x_competition_report.md` | 72 对 V/X 同观测竞争 |
| `x_real_spectra.json` / `x_real_spectra_report.md` | 8 条真实谱正式链路 |
| `x_real_summary.json` / `x_real.log` | 真实谱汇总与日志 |
| `x_zero_regression_report.md` | V 族零回归 |
| `x_e2e_report.json` / `.md` / `x_e2e_export.csv` | 面板端到端与导出样例 |
| `scripts/` | 可复现脚本（注册测试、合成、真实谱、端到端、报告） |

## 口径红线

- X 特殊弧的 `τ_form=(R1·Q1)^(1/n1)` **不是**标准 ZARC 时间常数；不进弧间 τ 间距硬门，只作形式对照与拓扑专属特征频率诊断。
- 普通弧（编号 ≥2）仍用 V 同款 τ 窗口与诊断。
- C4 / BIC 前瞻剪枝按 `(topology, diffusion, K)` 分组；非 X 保持旧全局口径。
- X 不进 V 默认池；MIX 语义未扩大；ALL 显式含 X 但仍非默认入口；V 的冻结阈值、边界、adopt、ZARC→RC 降维钩子均未改。
- `auto_L` 只在候选池全为 V-K* 无 L 时补 V-K*-L；X 不注册 L 变体，未静默遗漏。
- RWP/BIC 最低不等于物理成立；未通过、可辨识性告警和待验证模型已逐条列出，不隐藏。

复现脚本位于 `D:/bmdrt_fit/tools/x_family/`，Python：`D:/dmdrt/env/Scripts/python.exe`。
