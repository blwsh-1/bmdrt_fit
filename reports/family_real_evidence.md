# 真实谱上的跨族判据证据

## 口径

- state.json 的 `zim` 已是导入后 Z.imag，`sign` 只是元数据；再乘一次 sign 会把 MoO3 容性谱翻成感性（此前探针踩过，"NA 以 2.2%/2.4% 捡漏"是翻号造成的假象）。
- 每条都打印实际用 n/N 点与 mask。
- 跨族门槛 `na_margin=2%`：n/a 的 RMSE 要比 V 最优低超过该比例才算真胜出，否则按过拟合保留 V。
- V 族含 `auto_L`（高频串联电感）；n/a 族用 T15–T18。

## 结构预检（确定性，不改 chosen）

按几何中频切分：`Im Z > 5%·max|Z|` 的低频点 ≥3 → `NA`（V 只有串联 jωL，结构性做不出低频 R∥L 环）；只有高频点 → `V+L`（挂 include_L 即可，不是改族理由）。

- 判据一致：16/20
- 分歧 4 条：3 条落在 2EMC1-1_0350/0500/0670mA 的 20–50 mΩ 短接谱上（预检看到 3–4 个低频感抗点，但那里几乎没有可辨识极化，且 n/a 族没有 include_L，RMSE 被高频电感主导，任何族判都没有物理意义）；1 条是 Blank_0.1KBr（V 的 rmse 已 0.003，n/a 只低 5.2%，属噪声级差异，BIC 也只是弱证据）。

## 结论

- AZ31 五条：低频感抗 9–12 点（0.01–0.373 Hz），预检判 NA，上游 out/meta.json 独立判 nested；ΔRMSE = +38.7% ~ +86.6%，n/a 大胜，2% 门槛**没有**挡住真特征。
- 面板 state 里的其余谱：没有 n/a 专属特征，V 全胜（Blank 上 n/a 仅 +5.2%，但 V 的 rmse 已 0.003，属噪声级差异）。
- 结论：ΔRMSE 门槛是**过拟合保护**，不是族判据；族判据应看低频感抗这类结构性不可能特征。

## 端到端验证（fit_spectrum_bmdrt_auto，AZ31-4Li_100）

- 预算对齐**前**：n/a 支走 `_bayes_na_one` 默认 100 warmup / 160 samples / 2 链，V 支走 bm_real 的 3000/1000/3，差 10–30 倍。n/a 三条 R̂=1.06–1.09、ESS=13–42 全被门禁拒，chosen=BMDRT_AUTO_K1（V，rmse 0.471），虽然 n/a rmse 已 0.106–0.170。reason 明写"结构预检判 n/a 而 chosen 落在 V，本次族结论不可信"。
- 预算对齐**后**（n/a 用 V 支同款 3000/1000/3）：T15/T16/T17 全部 grade=2（R̂≤1.007、ESS≥560、div=0），chosen=T17_bmdrt_nested1（NA，rmse 0.106），对 V 最优 0.471 的 ΔRMSE=77.5%，远超 2% 门槛，与结构预检、上游 out/meta.json 的 nested 三方一致。用时 82s → 142s。
- 结论：此前"n/a 支已补采样门禁、两族对称"只补了门禁没补预算；预算对齐才是 AZ31 上判族正确的关键。
- 回归（同预算）：`Blank_0.1KBr` 用 50 点无 mask，chosen=BMDRT_AUTO_K2（V，rmse 0.00372，grade 2）；`2EMC1-1_0050mA` 用 56 点无 mask，chosen=BMDRT_AUTO_K2（V，rmse 0.04431，grade 2）。两条 V 谱都没被 n/a 抢走，高频感抗也只写"挂 include_L 即可"、没有误改族。用时分别 438s / 315s——这是预算对齐的代价。

## 明细

```text
                           name  n mask precheck  n_lo  n_hi            v      rv  kv                na      rn  kn   delta rmse_call verdict upstream                                                                                                                                                                    notes
                 2EMC1-1_0005mA 56 [55]      V+L     0    10  V-K2-ZARC-L 0.09572   8 T18_bmdrt_nested3 0.16638  12  -73.81         V  caveat                                                         数据侧：高频感抗 1.54e+04–1e+05 Hz（10 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由；数据侧：-Im Z 极大值落在频窗下边缘（f=1 Hz），窗内没有完整的弧峰，K 再叠加也只是在拟窗外尾巴
                 2EMC1-1_0050mA 56           V+L     0    11  V-K4-ZARC-L 0.04311  14 T18_bmdrt_nested3 0.20307  12 -371.05         V      ok                                                                                                               数据侧：高频感抗 1.22e+04–1e+05 Hz（11 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由
                 2EMC1-1_0100mA 56           V+L     0    12  V-K4-ZARC-L 0.05033  14 T18_bmdrt_nested3 0.24354  13 -383.84         V      ok                                                                                                               数据侧：高频感抗 9.95e+03–1e+05 Hz（12 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由
                 2EMC1-1_0150mA 56           V+L     1    13  V-K4-ZARC-L 0.06328  14 T16_bmdrt_nested2 0.26238   9 -314.63         V      ok                                                                                                               数据侧：高频感抗 8.12e+03–1e+05 Hz（13 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由
                 2EMC1-1_0200mA 56           V+L     1    13  V-K4-ZARC-L 0.07523  14 T18_bmdrt_nested3 0.28178  12 -274.56         V  caveat                                                         数据侧：高频感抗 8.12e+03–1e+05 Hz（13 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由；数据侧：-Im Z 极大值落在频窗下边缘（f=1 Hz），窗内没有完整的弧峰，K 再叠加也只是在拟窗外尾巴
                 2EMC1-1_0350mA 56            NA     3    13  V-K3-ZARC-L 0.07941  11 T18_bmdrt_nested3 0.30610  12 -285.47         V  caveat                                                                          数据侧：低频感抗 1–2.34 Hz（3 点，Im Z>5%·max|Z|，分界 317 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                 2EMC1-1_0500mA 56            NA     3    13  V-K1-ZARC-L 0.10013   5 T16_bmdrt_nested2 0.34834   9 -247.87         V  caveat                                                                          数据侧：低频感抗 1–3.55 Hz（3 点，Im Z>5%·max|Z|，分界 317 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                 2EMC1-1_0670mA 56            NA     4    13  V-K2-ZARC-L 0.14427   8 T18_bmdrt_nested3 0.37814  12 -162.10         V  caveat                                                                          数据侧：低频感抗 1–3.55 Hz（4 点，Im Z>5%·max|Z|，分界 317 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                 2EMC1-1_0750mA 56           V+L     2    13  V-K1-ZARC-L 0.16620   5 T16_bmdrt_nested2 0.39806   9 -139.50         V  caveat                                                         数据侧：高频感抗 8.12e+03–1e+05 Hz（13 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由；数据侧：-Im Z 极大值落在频窗下边缘（f=1 Hz），窗内没有完整的弧峰，K 再叠加也只是在拟窗外尾巴
           2EMC1-1_0005mA_clean 55           V+L     0    10  V-K3-ZARC-L 0.03946  11     T15_bmdrt_adr 0.18395   8 -366.21         V  caveat                                                      数据侧：高频感抗 1.54e+04–1e+05 Hz（10 点）可用 V 族的 include_L（串联 jωL）表达，不构成改族理由；数据侧：-Im Z 极大值落在频窗下边缘（f=1.23 Hz），窗内没有完整的弧峰，K 再叠加也只是在拟窗外尾巴
Blank_0.1KBr_pH10_EIS_PtCu_1.2V 50             V     0     0  V-K3-ZARC-W 0.00306  11 T18_bmdrt_nested3 0.00290  12    5.20        NA      ok                                                                                                                                                                                  
                  MoO3-OER-1.0V 61             V     0     0    V-K3-ZARC 0.01967  10 T18_bmdrt_nested3 0.02081  12   -5.82         V      ok                                                                                                                                                                                  
                    MoO3-环氧化-1V 61             V     0     0    V-K4-ZARC 0.02547  13 T17_bmdrt_nested1 0.03723   6  -46.16         V      ok                                                                                                                                                                                  
                  MoO3-环氧化-0.9V 61             V     0     0 V-K2-ZARC-Ws 0.02507   9 T18_bmdrt_nested3 0.02824  12  -12.63         V      ok                                                                                                                                                                                  
                  MoO3-OER-0.9V 61             V     0     0    V-K3-ZARC 0.00529  10 T18_bmdrt_nested3 0.00685  12  -29.50         V      ok                                                                                                                                                                                  
                  AZ31-12Li_150 50            NA    12     0 V-K3-ZARC-Ws 0.47385  12 T18_bmdrt_nested3 0.13461  12   71.59        NA  caveat   nested                                                           数据侧：低频感抗 0.01–0.373 Hz（12 点，Im Z>5%·max|Z|，分界 31.6 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                    AZ31-12Li_5 50            NA    11     0 V-K3-ZARC-Wo 0.12915  12 T16_bmdrt_nested2 0.07912   9   38.74        NA  caveat   nested 数据侧：低频感抗 0.01–0.268 Hz（11 点，Im Z>5%·max|Z|，分界 31.6 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用；数据侧：-Im Z 极大值落在频窗上边缘（f=1e+05 Hz），窗内没有完整的弧峰，K 再叠加也只是在拟窗外尾巴
                   AZ31-12Li_50 50            NA    10     0 V-K4-ZARC-Ws 0.36918  15 T16_bmdrt_nested2 0.04959   9   86.57        NA  caveat   nested                                                           数据侧：低频感抗 0.01–0.193 Hz（10 点，Im Z>5%·max|Z|，分界 31.6 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                   AZ31-4Li_100 50            NA    10     0  V-K2-ZARC-W 0.63803   8 T18_bmdrt_nested3 0.12403  13   80.56        NA  caveat   nested                                                           数据侧：低频感抗 0.01–0.193 Hz（10 点，Im Z>5%·max|Z|，分界 31.6 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
                   AZ31-4Li_150 50            NA     9     0 V-K2-ZARC-Ws 0.35233  10 T18_bmdrt_nested3 0.10127  12   71.26        NA  caveat   nested                                                            数据侧：低频感抗 0.01–0.139 Hz（9 点，Im Z>5%·max|Z|，分界 31.6 Hz）——V 族只有串联 jωL（高频感抗），结构上造不出低频 R∥L 环；这条谱的 V 曲线只能作对照，参数不宜引用
```

