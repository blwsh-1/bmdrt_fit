# V / n/a 判族基准

- 引擎：LS 快筛；每族 1 条；噪声 0.3%；频窗 1e-2..1e5 Hz ×61
- `tau_ad=5` s（低频感抗环落在窗内，n/a 有 V 表达不了的特征）
- V 族 include_L：关
- 判族命中 75.0%（V / NA 二分类）；拓扑精确命中 75.0%；用时 70s

> 旧版报出的"25%"有两处来源，都已修：① `ok=(fam_got==fam)` 把族名 V/NA 与拓扑名 T15/T16/T17 直接比，选对了也算错，命中率被钉死在 1/4；② tau_ad=1e3 使 R∥L 全程退化为纯电阻，n/a 真值谱与 V-K1-ZARC 结构等价，那批谱本就不该拿来判族。现在新口径命中 75%（3/4）：n/a rmse 0.0043–0.0048 而 V 0.13–0.19；T16/T17 判对；T15 的 n/a 拟合虽好，却被 LS 可辨识性闸门以「Rct/R_ad 标准误 ±数百万%」全部剔除后回退到 V——这是 LS 门的问题，不是族判失败（生产 bmdrt_auto 路径用采样门禁，见 `reports/family_real_evidence.md`）。

```text
truth  seed            chosen fam_got    ok  exact  rmse_best  v_rmse  na_rmse  secs
    V   700         V-K2-ZARC       V  True   True    0.00414 0.00417  0.00414  23.4
  T15   710         V-K1-ZARC       V False  False    0.00431 0.13354  0.00431  13.0
  T16   720 T16_bmdrt_nested2      NA  True   True    0.00461 0.14508  0.00461  16.1
  T17   730 T17_bmdrt_nested1      NA  True   True    0.00483 0.18695  0.00483  16.3
```

