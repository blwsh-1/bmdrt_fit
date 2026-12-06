# 面板拟合链路 vs 原项目 bmdrt：全面对比

对照对象：`D:\bmdrt_fit`（面板专用子集，下文「面板」）与 `D:\bmdrt`（原项目，下文「上游」）。  
核对方式：文件清单 + 函数集合 + 关键源码逐段对照 + 本轮 AZ31/真实谱实测。  
日期：2026-12-06。

---

## 0. 一句话定位

|      | 上游 bmdrt                                              | 面板 bmdrt_fit                                                |
| ---- | ----------------------------------------------------- | ----------------------------------------------------------- |
| 定位   | 研究型 CLI + 证据/准入体系，`bmdrt auto/watch/list/check/bench` | 浏览器批量拟合面板，本地 HTTP 8766，导入→拟合→出图→导出                          |
| 默认引擎 | 贝叶斯 NUTS（HN + stick-breaking），DRT 只做 K 预判断            | **加权复数最小二乘**（多起点 + BIC + 硬门 + C4 剪枝）；可切贝叶斯 NUTS 或 bmdrt 全自动 |
| 核心命题 | 「DRT 只给候选，K 由逐点 PSIS-LOO 选」                           | 「同一条谱上同时摆多个电路/两族，按共同口径排序并标注可引用性」                            |
| 模型空间 | 单一 voigt 族为主；nested/adr 为**临时准入**、默认不改族               | V-K1..K4 × 扩散 × L + 旧模板 + n/a 族 T15–T18 + 任意 CUSTOM 电路串     |

**关键事实**：面板并不是另写了一套拟合算法。四个共有内核文件 `bm_real.py / bm_core.py / bm_top.py / drt.py` 的函数集合与上游**完全一致**，`bm_kk.py` 逐字相同。差异集中在「入口、候选池、选择口径、噪声口径、标注与产物」。

---

## 1. 代码与文件层面的实际差异

| 项                       | 上游                                                                                                                                 | 面板                                                                                                                 |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| 顶层模块数                   | 79 个（含 `bmdrt.py`、`bm_select.py`、`circuit_registry.py`、`circuit_runner.py`、`nested_fit.py`、`admission.py`、各 cmd\_* 与 30+ test\_\*） | 24 个；**没有** `bm_select.py`、`circuit_registry.py`、`circuit_runner.py`、`nested_fit.py`、`admission.py`、CLI 与测试        |
| `bm_real.py`            | 3336 行（含 CLI、出图、保存）                                                                                                                | 3324 行；函数集合相同，CLI/绘图/save_out 相关实现被剥离，只保留 `run()` 等被面板调用的部分                                                        |
| `bm_core.py`            | 880 行                                                                                                                              | 908 行；新增 `sigma='modulus'`（逐点 |Z| 加权）与 `Wshort`/`Winf` 命名，模型公式不变                                                   |
| `bm_top.py`             | 1689 行                                                                                                                             | 1693 行；函数集合相同                                                                                                      |
| `drt.py` / `bm_kk.py`   | 420 / 904 行                                                                                                                        | **逐字相同**                                                                                                           |
| `spectrum_io.py`        | 349 行                                                                                                                              | 485 行；新增 `merge_duplicate_freq`、`phase_unit`、`xlsx_budget`                                                         |
| `panel/fit_engine.py`   | 1633 行                                                                                                                             | 2584 行；新增 `name_family`、`gate_candidate_rows`、`detect_spectrum_family`、`adopt_gate`、`_merge_bmdrt_families`、三引擎封装等 |
| `panel/server.py`       | 1388 行                                                                                                                             | 3187 行；批量任务、状态快照、回收站、导出、样式持久化                                                                                      |
| `panel/panel.html`      | 1241 行                                                                                                                             | 2562 行；多选模型族、DRT 双基、样式编辑、逐峰表等                                                                                      |
| `panel/drt_gaussian.py` | 450 行                                                                                                                              | 530 行；新增 PWL 三角帽基（2026-12-05）                                                                                      |

---

## 2. 模型空间

### 2.1 V 族

|       | 上游                                                                      | 面板                                                              |
| ----- | ----------------------------------------------------------------------- | --------------------------------------------------------------- |
| 基本式   | `R_inf + jωL + Σ_k w_k·R_k/[1+(jωτ_k)^φ_k]^ζ_k`                         | `Rs + Σ_k R_k/(1+(jωR_kQ_k)^{n_k})`（R‖CPE，ζ≡1）                  |
| 权重    | stick-breaking `w = W·π_k`，`π_k~Beta(1,α)`                              | 各弧独立 `R_i`，无权重耦合                                                |
| 权重    | stick-breaking `w = W·π_k`，`π_k~Beta(1,α)`                              | 各弧独立 `R_i`，无权重耦合                                                |
| 广义 HN | ζ 可放开（`zeta_fixed=None`，`ζ\|φ~U(0.3,1/φ)`）                              | 无 ζ 自由度；只做 ZARC（ζ=1）                                            |
| 广义 HN | ζ 可放开（`zeta_fixed=None`，`ζ\|φ~U(0.3,1/φ)`）                              | 无 ζ 自由度；只做 ZARC（ζ=1）                                            |
| K 范围  | DRT 预判 `K_drt±1`，`LARGE_K_MIN=4` 时跳过 `K_drt+1`；显式 `--krange/--wide` 才恢复 | `bmdrt_auto` 固定 `krange='1,3'`（等价于显式 opt-in），`fast_k` 时可锁单个 K≤5 |
| 扩散    | `none / Winf / Wo / both`（Wshort 为 research）                            | `none / W / Ws / Wo`；面板口径 W=半无限、Ws=透射(tanh)、Wo=阻挡(coth)         |
| 电感    | `include_L`（自动 `detect_L`），串联 jωL → 高频感抗                                | 同样有 `-L` 变体；`auto_L` 在 detect_L 命中时补进候选池                        |
| k 上限  | `kmax=5` 可 `--wide`                                                     | 面板 K 扫描上限 4（`K_SCAN_MAX`）                                       |

**术语坑**：上游 DRT/内核里旧名 `Ws` 指**半无限 Warburg**，面板已统一叫 `Winf`（旧名保留别名）；而面板 `Ws` 指**有限长透射 Warburg**。跨仓对照时 `Ws` 不是同一个东西。

### 2.2 n/a 族与跨族

|      | 上游                                                                                                                   | 面板                                                                                  |
| ---- | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 拓扑   | voigt 主路径；nested/adr 通过 `circuit_registry` + `nested_fit.py`，状态 `provisional`、`passed=False`，**不接 `bmdrt auto` 默认族** | `na_family.py` 递归实现 T15 adr / T16 nested-2 / T17 nested-1 / T18 nested-3，可与 V 族同池拟合 |
| 族分派  | 确定性预检 `l0_precheck` / `voigt_can_represent`：`excluded` 才切 nested；`_voigt_excluded_only_by_L` 防止把只需高频 include_L 的谱误切  | 2026-12-06 移植同一判据到 `detect_spectrum_family`，**只写 reason/alarm，不改 chosen**           |
| 跨族比较 | 不做跨族胜出判决；nested 结果独立出 `<stem>.nested.*` 并标 provisional                                                               | `fit_spectrum_bmdrt_auto` 两族同时跑，按后验中位曲线 RMSE **同池排序**，另有 2% ΔRMSE 简约保护              |
| 参数口径 | adr 报 `G=1/Rct+1/R_ad`、`L_ad=R_ad·τ_ad`（单值不可辨识）                                                                      | 同样报 G/L_ad；`na_family.z_qw` 用**阻抗**口径 Q·(wr/w)^n，与 V 族电容口径 Q=τ^n/R 不同               |

**跨族比较里的参数个数（2026-12-06 修正）**：2% 简约保护的前提是「n/a 参数更多」，
但这一点不能假设——用统一口径 `fit_engine.n_free_params` 实测，`V-K2-ZARC`（带 L）
是 k=8、`T17_bmdrt_nested1` 是 k=7，**n/a 反而更少**。旧实现用 `len(params)` 数键，
两族 params 装的东西根本不同（LS 分支 T15 只有 8 键且含派生量 `G`/`L_ad` 少算，
后验分支 11–12 键且含扩散/σ/元信息多算），于是同一个模型换个引擎就换一个 k，
「多参数换微小改善」的判决会把一个**既更贴又更简约**的 n/a 模型判成过拟合。
现在只有 `k_na > k_v` 时才用 2% 阈值挡；参数相等或更少时 n/a 赢了就是赢了，
并在 reason 里明说「简约保护不适用」。回归见 `workspace/probe_na_margin.py`
（四场景：多参数小改善/多参数大改善/少参数小改善/更差）。

---

## 3. 拟合引擎与选择口径

| 引擎            | 上游                                                       | 面板                                                                                         |
| ------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| **LS**        | 无（bmdrt 主线是贝叶斯）                                          | 默认。加权复数最小二乘 + 多起点（参数越多起点越少）+ BIC + 硬门 + C4 剪枝 + `adopt` 采纳门槛                               |
| **贝叶斯 NUTS**  | `bm_core.fit` / `bm_real.run`：K 扫描、逐点联合似然、自由 `s_re/s_im` | 同内核；V 走 `bm_core`，n/a 走 `bm_top.fit_adr/fit_top`，自定义电路走 `_bayes_topo`；新增 `sigma='modulus'` |
| **bmdrt 全自动** | `bmdrt.py auto` CLI：DRT 预判 → K 扫描 → 选 K → 出图/归档          | `fit_spectrum_bmdrt_auto` 调 `bm_real.run(krange='1,3')`，**不经 CLI**，产物不落上游 out/             |

### 3.1 模型/K 选择的判据

| 步骤   | 上游 `select_k()`                                   | 面板 LS `decide(style='bmdrt')`                                            | 面板 bmdrt_auto              |
| ---- | ------------------------------------------------- | ------------------------------------------------------------------------ | -------------------------- |
| 硬剔除  | 采样分级 0、`frac_neg>NONPHYS_TOL`、LOO 不可用/Pareto-k 越线 | 多起点 frac_best<0.5、电阻相对标准误>50%、Q/n 贴界、慢过程峰位<f_min/2                       | 沿用 `bm_real.select_k()` 原样 |
| 分档   | 严格池（grade 2）优先，严格池非空时 grade 1 不参与                 | 按可用门集合，无 grade 概念                                                        | 严格池优先、配对 LOO、简约优先，逐字沿用     |
| 池内排序 | 配对 `elpd_loo` / `az.compare` 的 rank               | **BIC**（`ΔBIC<6` 视为难区分）                                                  | 同上游                        |
| 简约优先 | `deficit < max(2, dse)` 时取小 K                     | `ΔBIC<6` 时取小 K；同 K 内扩散档 ΔBIC<6 不加扩散                                      | 同上游                        |
| 峰位出窗 | 2026-11-06 起只记录不淘汰（`component_review()` 单独报）      | 同样只记录不淘汰                                                                 | 同上游                        |
| 全灭   | 返回 dict 但标 `rejected`，不包装成"最优"                    | `adopt` 判"不可采纳"：chosen 的 `rwp_w > max(1.5×全池最优, 最优+0.8pp)` 时告警，不改 chosen | 沿用 bmdrt 门禁结论，不翻盘重挑 K      |

**跨族额外判据（面板独有）**：`_merge_bmdrt_families` 的资格门禁（grade≠0）+ 2% ΔRMSE 简约保护 + 结构预检冲突告警。上游没有对应物，因为它不做跨族胜出判决。

---

## 4. 采样预算与门禁（本轮发现的关键差异）

|       | 上游                                                                       | 面板 bmdrt_auto（现状）                                                   |
| ----- | ------------------------------------------------------------------------ | ------------------------------------------------------------------- |
| V 支   | `bm_real.KW = 3000 warmup / 1000 samples / 3 chains`，`target_accept=0.9` | 同（调 `bm_real.run`，不改预算）                                             |
| n/a 支 | nested 走 `nested_fit.budget_kw()`，按档位                                    | 2026-12-06 起对齐 V 支 3000/1000/3；**此前**是 `_bayes_na_one` 默认 100/160/2 |
| 门禁    | R̂≤1.01 / tail ESS≥400 / div=0 / 触顶<1%，grade 2/1/0                       | 同口径（面板 NA 支此前也被同一门禁卡，但预算只有上游 1/10–1/30）                             |
| 快速档   | `--quick` 800/400/2，状态强制 `exploratory`，不与严格线混读                           | 面板有 `fast_k`（LS 预判 K），但预算不降级                                        |

**实测后果（AZ31-4Li_100，50 点）**：

| 状态    | n/a 采样      | n/a 结果                                              | chosen                                          |
| ----- | ----------- | --------------------------------------------------- | ----------------------------------------------- |
| 预算对齐前 | 100/160/2   | rmse 0.106–0.170，但 R̂=1.06–1.09、ESS=13–42，全 grade 0 | `BMDRT_AUTO_K1`（V，rmse 0.471）；reason 明写"族结论不可信" |
| 预算对齐后 | 3000/1000/3 | 全 grade 2（R̂≤1.007、ESS≥560、div=0）                   | `T17_bmdrt_nested1`（NA，rmse 0.106），ΔRMSE 77.5%  |

用时 82s → 142s。回归：`Blank_0.1KBr`→V-K2（438s）、`2EMC1-1_0050mA`→V-K2（315s），均未被 n/a 抢走。

### 4.1 同一条谱、同一份 `bm_real.run`，只换调用参数（实测）

`workspace/probe_callparity.py` 用同一份 AZ31-4Li_100.csv（50 点、无 mask），同一份 `bm_real.run`，  
只把调用参数分别换成面板 call 与上游 CLI 默认 call：

|                    | 面板 call                                 | 上游 CLI 默认 call                      |
| ------------------ | --------------------------------------- | ----------------------------------- |
| K 扫描               | `krange='1,3'` → 扫 [1,2,3]              | `krange=None` → DRT 引导扫 [1,2]       |
| KK                 | `kk_mode='warn'`                        | `kk_mode='gate'`                    |
| 机制比较               | `auto_mechanism=True` → `choice='none'` | 默认 False → 不跑                       |
| `flip_im` / `seed` | `False` / `0`                           | `'auto'` / `None`                   |
| 结果                 | K=1、elpd=-775.8323011418871、grade=2     | K=1、elpd=-775.8323011418871、grade=2 |
| 用时                 | 59s                                     | 32s                                 |

**结论**：内核与判据相同，所以同一条谱在两者上选出的 K 与 ELPD **逐位一致**（这条谱上游还省一半时间，因为 DRT 只引导扫 2 个 K）。但调用配置不同，所以不能说"完全一样"：  
面板多扫一个 K、强制跑机制比较、KK 只警告；而面板最终 `chosen` 还会被跨族 merge 改写（这条谱最终是 `T17_bmdrt_nested1`/NA，`run()` 本身给的是 K=1）。

### 4.2 面板要不要加 DRT 判 K？——按现有证据是**坏交易**

`reports/drt_kbench.csv` 42 条已知 K 的合成谱，按内核实际扫描窗（K_drt±1 且 `K_drt+1≥4` 跳格）统计：

| 口径                     | 覆盖真 K            | 平均扫描 K 数 |
| ---------------------- | ---------------- | -------- |
| 面板固定 1–3               | **95.2%**（40/42） | 3.0      |
| DRT 引导（PWL）            | **78.6%**（33/42） | 2.4      |
| DRT 引导（Gaussian cv1se） | 69.0%            | —        |

固定 1–3 覆盖而 DRT 漏掉 7 条；DRT 覆盖而固定漏掉 **0 条**。也就是说换判 K 换来约 20% 的采样时间，代价是 17 个百分点的漏 K 率——对一个以"可引用性"为核心的面板是坏交易。上游之所以能用判 K，是因为它的设计前提是 DRT 只做粗预判断且有一整套证据/准入体系兜底；面板的"固定 1–3 + LOO 三层级选 K"同样满足"K 不由 DRT 定"，而且更保守。

补充：面板已有 `fast_k`（LS 预判 K 后锁一个 K），默认关，理由是 LS 的 BIC+可辨识性与 bmdrt 的配对 LOO 口径不同。再加第三个预选器只会让"为什么扫这几个 K"更难解释。除非将来要支持 K≥4 的谱，否则不建议把 DRT 判 K 接到默认路径；真要加，也应做成 opt-in 并在 reason 里写明覆盖率。

**为什么会漏这么多（机制）**：漏的 7 条全部是 `layout='close'`，即相邻 τ 只隔 **0.9 decade**（`sep` 是 2.2 dec）。Tikhonov 二阶差分惩罚在残差比 λ 下偏向平滑，把 3 个挨得很近的弧并成一个宽峰，`prescreen()` 过滤后只剩 1 个峰 → `K_drt=1` → 扫描窗 `[1,2]`，真 K=3 直接出窗。统计：`K_true≥2` 的 `close` 谱 4/13（30.8%）低估 ≥2 档，`sep` 谱 0/15。换成弱 λ（Gaussian manual 1e-3）后这 4 条里有 3 条找回 2–3 个峰，说明**主要是 λ 太强而非信息不存在**。上游自己也在 `bm_real.py` 文件头写了同样的事：`example_caseF` 真值 2 个 ZARC + L，λ=17 把相距 3 倍的峰并成 1 个，K_drt=1，而 rms/PPC 全都"合格"，只有残差 acf=0.70 暴露漏项。它给的补救是 `--dry` 看预判断 + 手动 `--krange`，不是自动扩窗；`prescreen_stage` 遇到端部堆积也只打印"峰数可能被低估，K 范围要往上放"的警告。面板固定 1–3 对 K≤3 的谱正好避开了这个失效模式。

### 4.3 "贝叶斯 NUTS" 不是 bmdrt 的自主预算档

面板三个引擎里只有「bmdrt 全自动」会调 `bm_real.run`；「贝叶斯 NUTS」走的是另一条路：

|        | 贝叶斯 NUTS                                                                                 | bmdrt 全自动                                 |
| ------ | ---------------------------------------------------------------------------------------- | ----------------------------------------- |
| 入口     | `fit_spectrum_bayes` → `_bayes_voigt` / `_bayes_na_one` → `bm_core.fit` / `bm_top.fit_*` | `fit_spectrum_bmdrt_auto` → `bm_real.run` |
| 默认预算   | **100 warmup / 160 samples / 2 chains**（可在 `bayes` 配置里改）                                 | `bm_real.KW` = **3000 / 1000 / 3**        |
| K      | `cfg['K']` 默认 1，扫描由调用方给                                                                  | `krange='1,3'`                            |
| DRT 预判 | 无                                                                                        | 无（因为传了 krange，等于显式 opt-in）                |
| 选 K    | 采样门禁后按后验中位曲线 RMSE 取优                                                                     | `bm_real.select_k()` 严格池 + 配对 LOO         |
| 预算自主性  | 用户配置                                                                                     | 内核 KW（面板不覆盖，调用方显式 cfg 才覆盖）                |

本轮 AZ31 暴露的问题正是把这两条路的预算混为一谈：n/a 支走 `_bayes_na_one` 的 100/160/2，V 支走 bm_real 的 3000/1000/3，门禁却用同一条线，才出现"n/a rmse 好 4 倍却全被拒"。现已在 merge 处把 n/a 预算对齐到 V 支。

---

## 5. 噪声口径与数据入口

| 口径       | 上游                                                                       | 面板                                                                 |
| -------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------ |
| free     | `Normal(Z',s_re)` + `Normal(Z'',s_im)`，σ 自由采样；`fit.likelihood='free'` 默认 | 同名同式                                                               |
| 逐点 |Z|   | 无对应（上游 `sigma_floor` 是绝对下限，不是逐点权重）                                       | `sigma='modulus'`：采一个相对噪声 k，σ_i=k·|Z_i|，与 LS 目标 1/|Z| 同构           |
| perpoint | `bm_real.run(likelihood='perpoint')`：固定 2%·|Z|，σ 不采样                     | bmdrt_auto 把面板 `modulus` 映射成 `perpoint`；落盘 `likelihood` 字段         |
| 虚部符号     | `bm_real.load_spectrum`：Im>0 占 ≥98% 时自动取共轭                               | `server.py` 导入时同规则；`state.json` 的 `zim` 已是换算后的 Z.imag，`sign` 只是元数据 |
| 重复频率     | 组内取平均                                                                    | `merge_duplicate_freq` 同口径                                         |
| KK       | `kk_check` 作事前门禁（可 warn/gate）                                            | 同样调用，bmdrt_auto 固定 `kk_mode='warn'`                                |

---

## 6. DRT

|      | 上游 `drt.py`                         | 面板 DRT                                                                                                  |
| ---- | ----------------------------------- | ------------------------------------------------------------------------------------------------------- |
| 基函数  | 三角帽 PWL + 二阶差分 Tikhonov             | **两条轨**：① 同一 `drt.py`（内核）；② `drt_gaussian.py` 的 Gaussian-RBF / PWL（DRTtools-Lite、pyDRTtools 同款，复数联合、非负） |
| λ 选择 | 残差比 / discrepancy，`prescreen()` 自动档 | Gaussian 用 cv1se / manual / GCV；**残差比 λ 不可移植**（高斯上需 tol≈40% 才等效 cv1se，W 谱覆盖仅 1/4）                       |
| 角色   | 只给 K 候选范围与 NUTS 初值，不进似然、不决定 K       | 模型无关诊断 + LS 初值（取阻力最大的 K 个峰）；不参与三者择一                                                                     |
| 输出   | 峰位/峰面积供 bm_real 使用                  | 曲线 + 逐峰表 + Rp 积分；可导出 τ/γ 两列                                                                             |

---

## 7. 产物、证据与准入

|      | 上游                                                                                                                 | 面板                                                                       |
| ---- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------ |
| 单条结果 | `out/<stem>/real_<stem>.json/.png`、`_circuit.png`、`_samples.npz`、`meta.json`、`run.log`；nested 另出 `<stem>.nested.*` | `state.json` 内存态 + 结果表/图；`results/session_*.json` 手动快照                   |
| 六联图  | 有（数据+拟合+残差+DRT 等）                                                                                                  | 面板自绘 Nyquist/Bode/残差/DRT/Tafel/Rpol/电路图，样式逐条可编辑                          |
| 证据分层 | `THREE_LAYER_SCOPE.md`：L1 质量控制 / L2 模型比较 / L3 物理相容性；A/B/C 证据资格                                                     | 没有 A/B/C 档；用 `verdict`、`selection_status`、`grade`、alarm、reason 字符串表达可引用性 |
| 准入   | `admission.py` + `CIRCUIT_TOPOLOGY_ADMISSION.md`：新拓扑默认关、`exploratory`、不接 CLI；§13 留出 0/3、§14 全量 4/14、§17 文献电路 0/10  | 无准入制度；新模型加进候选池即可参与排序                                                     |
| 可复核性 | 有 `sampler_capture` / `sampler_provenance` / `exec_identity` / `source_manifest`，强调身份契约                            | 有数据 hash + mask 版本记录、结果过期标记；无采样溯源合同                                      |
| 批量   | CLI `watch`/`auto` + inbox/archive/rejected 目录流转                                                                   | 浏览器中批量勾选谱，一键重算                                                           |

---


## 8. 行为差异速查（实测与口径事故）

| 场景 | 上游 | 面板（现状） |
|---|---|---|
| AZ31 低频感抗环 | `l0_precheck` → `excluded` → 切 nested，标 provisional | 结构预检写 reason；预算对齐后 chosen = T17（NA），不再只是标注 |
| 高频感抗（2EMC/3E 那类） | `_voigt_excluded_only_by_L` → **不切族**，交给 `detect_L` 挂 include_L | `family='V+L'`，reason 写"不构成改族理由" |
| 高频电感谱的 n/a 比较 | 不比较 | n/a 族**没有 include_L 变体**，RMSE 被高频电感主导，V 天然占优——这是结构不对等，不是证据 |
| 微小 RMSE 捡漏 | 无跨族比较，不存在 | 2% ΔRMSE 保护：n/a 比 V 低不足 2% 判过拟合、保留 V |
| K 扫描 | DRT 引导 ±1，大 K 有 `LARGE_K_MIN` 保护 | 固定 1–3（等于显式 opt-in），不扫 K=4 |
| ζ 自由 | 支持（隔离在 exploratory 通道） | 不支持 |
| 旧名 Ws | 半无限 Warburg | 有限长透射 Warburg（面板的半无限叫 W） |

---

## 9. 结论：什么时候用哪个

- **要"这次拟合可信吗、模型够不够、证据能撑到哪一步"**，且需要可复核产物/准入状态 → 上游 `bmdrt.py`。它有 LOO 配对比较、A/B/C 证据资格、采样溯源、拓扑准入。
- **要"一批谱快速横向比较多个电路/两族、出图导出、看 DRT 逐峰与样式"** → 面板。LS 秒级、三引擎可切、候选表把可引用性直接标在行上。
- **判族不要靠 RMSE**：低频感抗环是 V 族结构上做不出的特征（V 只有串联 jωL），高频感抗则只是缺 include_L。RMSE 同池比较只回答"谁更贴数据"，且必须先把两族采样预算拉齐，否则会出现 AZ31 那种"n/a 好 4 倍却被门禁判死"的假判决。

## 10. 证据来源

- `reports/family_real_evidence.md`：15 条面板谱 + 5 条 AZ31 的结构预检 / ΔRMSE 对照与端到端验证。
- `reports/family_bench.md`：修正后的 V/NA 合成谱判族基准。
- 代码位置：`panel/fit_engine.py`（三引擎与跨族合并）、`panel/server.py`（导入口径）、`panel/drt_gaussian.py`（双基 DRT）、`D:/bmdrt/bm_select.py`（上游族预检与选择）、`D:/bmdrt/bmdrt.py`（上游 CLI 与族分派）、`D:/bmdrt/docs/THREE_LAYER_SCOPE.md`、`CIRCUIT_TOPOLOGY_ADMISSION.md`。
