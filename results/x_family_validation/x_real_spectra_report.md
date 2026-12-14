# 8 条 MoO3 真实谱：X/VX 正式链路验证
数据来自 arcpos 同 8 条代表谱，经生产 fit_spectrum + decide 的 X/VX 池；未把 arcpos_results.json 当生产验收。
| 谱名 | V-only chosen | VX chosen | X 过门数/候选数 | X RWP 最优 | X BIC 最优 | V 零回归差异 |
|---|---|---|---|---|---|---|
| MoO3-OER-0.7V | V-K2-ZARC-W | X-QSER-K2-ZARC-W | 19/36 | X-QSER-K3-ZARC-W | X-QSER-K3-ZARC-W | 0 |
| MoO3-OER-0.8V | V-K1-ZARC-W | X-PALL-K1-ZARC-Wo | 20/36 | X-PALL-K2-ZARC-Wo | X-PALL-K2-ZARC-Wo | 0 |
| MoO3-OER-1.0V | V-K1-ZARC-W | X-QSER-K1-ZARC-W | 22/36 | X-QSER-K3-ZARC-Ws | X-RSER-K3-ZARC-W | 0 |
| MoO3-OER-1.2V | V-K2-ZARC | X-QSER-K2-ZARC-Ws | 24/36 | X-QSER-K3-ZARC-Wo | X-QSER-K3-ZARC-Wo | 0 |
| MoO3-环氧化-0.7V | V-K1-RC | X-QSER-K1-ZARC-W | 20/36 | X-QSER-K4-ZARC-W | X-RSER-K2-ZARC-Ws | 0 |
| MoO3-环氧化-0.8V | V-K1-ZARC-Ws | V-K1-ZARC-Ws | 20/36 | X-PALL-K2-ZARC-Wo | X-PALL-K2-ZARC-Wo | 0 |
| MoO3-环氧化-1.2V | V-K2-ZARC | X-QSER-K2-ZARC-Ws | 22/36 | X-RSER-K2-ZARC-Ws | X-RSER-K2-ZARC-Ws | 0 |
| MoO3-环氧化-1V | V-K1-ZARC-Ws | X-RSER-K1-ZARC-Ws | 25/36 | X-PALL-K4-ZARC-W | X-QSER-K3-ZARC-Ws | 0 |

V 零回归：同一 V 模型在 V-only 与 VX 池中的 RWP_w/BIC 必须逐项一致；当前总差异数 = 0。
