# X 族注册与结构测试
检查 92/92 通过。
| 检查 | 结果 | 说明 |
|---|---|---|
| 36 个 X 模型 | PASS | 36 |
| 模型名唯一 | PASS | 0 |
| 无 RC / L 变体 | PASS |  |
| 无 X 进入 V 默认池 | PASS |  |
| MIX 语义未扩大 | PASS |  |
| X/VX/ALL 族键存在 | PASS |  |
| VX = V K扫描 + X | PASS | 54 models |
| ALL 含 X 且默认族仍 V | PASS |  |
| name_family 识别 X | PASS |  |
| expand_models 去重 | PASS |  |
| 与 arcpos 一致 W_pall | PASS | R + ((R|Q)|W) vs R + ((R|Q)|W) |
| 与 arcpos 一致 W_Qser | PASS | R + (R|(Q+W)) vs R + (R|(Q+W)) |
| 与 arcpos 一致 W_Rser | PASS | R + ((R+W)|Q) vs R + ((R+W)|Q) |
| 与 arcpos 一致 Ws_pall | PASS | R + ((R|Q)|Ws) vs R + ((R|Q)|Ws) |
| 与 arcpos 一致 Ws_Qser | PASS | R + (R|(Q+Ws)) vs R + (R|(Q+Ws)) |
| 与 arcpos 一致 Ws_Rser | PASS | R + ((R+Ws)|Q) vs R + ((R+Ws)|Q) |
| 与 arcpos 一致 Wo_pall | PASS | R + ((R|Q)|Wo) vs R + ((R|Q)|Wo) |
| 与 arcpos 一致 Wo_Qser | PASS | R + (R|(Q+Wo)) vs R + (R|(Q+Wo)) |
| 与 arcpos 一致 Wo_Rser | PASS | R + ((R+Wo)|Q) vs R + ((R+Wo)|Q) |
| 换序等价 X-PALL-K1-ZARC-W | PASS | rel=0.00e+00 |
| 换序等价 X-PALL-K1-ZARC-Ws | PASS | rel=0.00e+00 |
| 换序等价 X-PALL-K1-ZARC-Wo | PASS | rel=0.00e+00 |
| 换序等价 X-PALL-K2-ZARC-W | PASS | rel=2.10e-16 |
| 换序等价 X-PALL-K2-ZARC-Ws | PASS | rel=2.02e-16 |
| 换序等价 X-PALL-K2-ZARC-Wo | PASS | rel=2.10e-16 |
| 换序等价 X-PALL-K3-ZARC-W | PASS | rel=2.01e-16 |
| 换序等价 X-PALL-K3-ZARC-Ws | PASS | rel=2.20e-16 |
| 换序等价 X-PALL-K3-ZARC-Wo | PASS | rel=2.25e-16 |
| 换序等价 X-PALL-K4-ZARC-W | PASS | rel=3.24e-16 |
| 换序等价 X-PALL-K4-ZARC-Ws | PASS | rel=3.30e-16 |
| 换序等价 X-PALL-K4-ZARC-Wo | PASS | rel=3.37e-16 |
| 换序等价 X-QSER-K1-ZARC-W | PASS | rel=0.00e+00 |
| 换序等价 X-QSER-K1-ZARC-Ws | PASS | rel=0.00e+00 |
| 换序等价 X-QSER-K1-ZARC-Wo | PASS | rel=0.00e+00 |
| 换序等价 X-QSER-K2-ZARC-W | PASS | rel=2.01e-16 |
| 换序等价 X-QSER-K2-ZARC-Ws | PASS | rel=1.72e-16 |
| 换序等价 X-QSER-K2-ZARC-Wo | PASS | rel=1.99e-16 |
| 换序等价 X-QSER-K3-ZARC-W | PASS | rel=1.82e-16 |
| 换序等价 X-QSER-K3-ZARC-Ws | PASS | rel=1.90e-16 |
| 换序等价 X-QSER-K3-ZARC-Wo | PASS | rel=1.75e-16 |
| 换序等价 X-QSER-K4-ZARC-W | PASS | rel=2.88e-16 |
| 换序等价 X-QSER-K4-ZARC-Ws | PASS | rel=2.93e-16 |
| 换序等价 X-QSER-K4-ZARC-Wo | PASS | rel=2.08e-16 |
| 换序等价 X-RSER-K1-ZARC-W | PASS | rel=0.00e+00 |
| 换序等价 X-RSER-K1-ZARC-Ws | PASS | rel=0.00e+00 |
| 换序等价 X-RSER-K1-ZARC-Wo | PASS | rel=0.00e+00 |
| 换序等价 X-RSER-K2-ZARC-W | PASS | rel=1.73e-16 |
| 换序等价 X-RSER-K2-ZARC-Ws | PASS | rel=2.02e-16 |
| 换序等价 X-RSER-K2-ZARC-Wo | PASS | rel=1.88e-16 |
| 换序等价 X-RSER-K3-ZARC-W | PASS | rel=2.02e-16 |
| 换序等价 X-RSER-K3-ZARC-Ws | PASS | rel=2.07e-16 |
| 换序等价 X-RSER-K3-ZARC-Wo | PASS | rel=1.86e-16 |
| 换序等价 X-RSER-K4-ZARC-W | PASS | rel=2.15e-16 |
| 换序等价 X-RSER-K4-ZARC-Ws | PASS | rel=1.72e-16 |
| 换序等价 X-RSER-K4-ZARC-Wo | PASS | rel=2.73e-16 |
| auto_L 不静默遗漏 | PASS | X 无 L 变体，auto_L 只作用于全 V-K* 无 L 池 |

36 个模型的逐项结构检查全部通过（见 JSON `models` 段）。

族池规模：V=18, V:kscan=18, V:all=38, V:legacy=17, NA=8, NA:all=8, MIX=46, X=36, VX=54, P=4, ALL=66

detect_L 仅在候选池全部属于 VK_NO_L 时补 V-K*-L；X/VX/ALL 池不触发，X 不注册 L 变体，未静默遗漏。
