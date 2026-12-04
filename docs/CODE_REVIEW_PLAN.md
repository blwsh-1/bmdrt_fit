# bmdrt_fit 代码审查方案 v2

> 审查对象：`D:/bmdrt_fit` · 22 278 行 py、git 入库 26 个、6 个文件未提交
> 版本：v2 · 2026-12-03（v1 修正：面板有三条引擎链路，L4 改为按引擎配对的硬/软双档）
> 执行原则：**按接缝审，不按文件审；先出数字，再下结论。**

---

## 0. 一页结论

1. 真正要审的约 **6 000 行（27%）**：`panel/server.py`(2 117) + `panel/fit_engine.py`(2 121) + `panel/panel.html`(2 054) + 电路出图 + 内核被调用面。
2. 风险集中在 **七条接缝**，其中 S2（参数翻译）历史上已经出过真错，S4（全局污染）会直接导致并发错果。
3. 对拍必须**按引擎配对**：`bayes` / `bmdrt_auto` 与内核是同一条代码路径，同 seed 下**必须逐位一致**；只有 `ls` ↔ 贝叶斯才是"数值不该相等"。
4. 分 5 批执行，单人 6.5 人日；每批有可执行门禁，不靠"跑测试全绿"（本仓库按设计不含 `test_*.py`）。

---

## 1. 审查对象与边界

### 1.1 在范围内

| 层 | 文件 | 行数 | 关注点 |
|---|---|---|---|
| 服务 | `panel/server.py` | 2 117 | 11 个端点、`do_GET` 单函数 324 行、`STATE` 全局 + 双锁 |
| 引擎 | `panel/fit_engine.py` | 2 121 | 三条链路：`ls` / `bayes` / `bmdrt_auto` |
| 前端 | `panel/panel.html` | 2 054 | 134 KB 单文件，HTML+CSS+JS 混排 |
| 电路 | `panel/circuit_draw.py` + `circuit_builder.py` | 881 + 190 | 出图正确性（图画错→论文图错） |
| 内核调用面 | `bm_real.detect_L`/门禁、`bm_top`、`bm_core.fit/model_z`、`bm_diff.z_w*`、`bm_topo` | ~800 | 对拍基准 |
| 未提交改动 | `bm_core.py` + `panel/{README,circuit_draw,fit_engine,panel.html,server.py}` | 6 个 M | 天然审查起点 |

### 1.2 不审

`bm_*` 的物理建模与采样器内部（除被面板调用的签名与口径）、`drt.py` 数学、`EISmeasurements/`（2.7 MB 原始数据）、`figures/`、`results/` 产物。

> **边界按代码路径划，不按注释划。** `fit_engine.py:9-10` 写着"不做 NUTS"，实际 1320 行起是 NUTS 封装、1876 行起是 `bm_real.run` 全自动。按注释划范围会漏掉 800 行。

---

## 2. 七条接缝

### S1 判据重写（`ls` 路径）

`decide()` / `_decide_classic()` 是 `bm_real` 门禁的平行实现：BIC(`dbic<6`) vs PSIS-LOO、加权/不加权 Rwp 双口径、`0.99`/`0.995`/`25%` 三处阈值各写一遍、`K_SCAN_MAX=4` vs `K_MAX=5`。
**审法**：喂同一份 `fits` 给 `decide()`，比 `hard/warn/reason` 条目集合与阈值字面量。

### S2 参数翻译（最高危，已出过事）

面板与内核**同名不同物**：
- 面板 `W`（半无限）→ 内核 `Ws`
- 面板 `Ws`（tanh 透射）→ 内核 `Wshort`
- 面板 `Wo`（coth）→ 内核 `Wo`
- 面板 `R‖Q`（导纳系数 `Q0,n`）→ 内核 HN 分量（`R, τ, φ, ζ`），`τ = (R·Q0)^{1/n}`

注释自述："早先面板把 'Ws' 原样传给 bm_core，物理上是半无限、名字按透射讲，是错的。"
**审法**：L1 逐点正演对拍，翻译错会直接炸。

### S3 噪声口径（三种，不可互比）

| 引擎 | 噪声 |
|---|---|
| `ls` | `1/\|Z\|` 权重，不采 σ |
| `bayes` | 采 `k·\|Z\|`（modulus）或 free `s_re/s_im` |
| `bmdrt_auto` | **强制**固定 2%·`\|Z\|`（perpoint），σ 不进采样 |

UI tooltip 自己写明"不同口径的 elpd/rms/acf 不可直接比"。**审法**：口径对照表 + 跨引擎比较处全部加标注/禁用。

### S4 全局污染（并发错果来源）

`fit_spectrum_bmdrt_auto()` 会改写 `bm_real.KW`、`bm_real.OUT`，重定向 stdout，往 `panel/workspace/results/bmdrt_auto/` 写临时 CSV（`finally` 还原）。
**审法**：两个 `bmdrt_auto` job 并发压测，检查预算与 outdir 是否互踩。

### S5 服务状态（`server.py`）

`STATE={'spectra','jobs','results','plots'}` 进程内全局 + 两把锁；`jobs` 无清理、无取消、无超时；`state.json` 重启恢复。端点 × 字段矩阵、并发串号、figure 泄漏、CSV 公式注入、`/api/import` 无大小上限。

### S6 前后端契约（`panel.html`）

不按页面审，按字段审：值来源可否追到端点；前端自算的百分比/达标判断是否与后端同口径；`innerHTML` 是否接用户可控内容（自定义电路串是自由文本）；`undefined/null/NaN` 三种缺失展示是否统一；`localStorage` schema 是否带版本。

### S7 仓库卫生

`workspace/topo_refactor/_bm_top_ref.py`（1 452 行，`bm_top` 副本）、`panel/_panel_check.js`（95 KB，实为 panel.html 快照）、`panel/workspace/state.json`（活数据）均未跟踪；无 `requirements.txt`、无 CI。

---

## 3. 对拍矩阵

| 层 | 内容 | 门槛 | 手段 |
|---|---|---|---|
| **L1 正演** | 同一物理电路 → 两套实现的 `Z(ω)` | **硬**：相对误差 < 1e-12 | 面板 `circuit_builder`（走 `bm_topo`）vs 内核 `bm_core.model_z`；覆盖 `R/Q/L/W/Ws/Wo` 全组合 |
| **L2 指标** | 同一组残差 → `Rwp`/`Rwp_w`/`BIC`/`AICc`/`acf`/`elpd` | **硬**（同公式逐位）；异公式只登记 | 固定残差数组两边各算 |
| **L3 判定** | 同一份 `fits` → 门判据 | 条目集合 + 阈值字面量一致 | 喂 `decide()`，比 `hard/warn/reason` |
| **L4 端到端** | 见下表 | 按引擎配对 | 20 条谱 × 3 引擎 |

### L4 引擎配对表

| 面板引擎 | 对内比较 | 关系 | 门槛 |
|---|---|---|---|
| `bayes` | 内核 `bm_top`/`bm_core`（同 seed/cfg） | 同一采样器 + 一层翻译 | **硬**：逐样本相等（1e-10）；不等 = P0 翻译/cfg 错 |
| `bmdrt_auto` | `bmdrt.py auto`（同 seed） | 同一 `bm_real.run` | **硬**：逐位一致；差异须由映射表解释（`krange '1,3'`、`likelihood` perpoint、3000/1000/3、`include_L=None`、`flip_im=False`） |
| `ls` | 内核贝叶斯 | 不同估计量 | 软：只统计 K/扩散档/L 一致率，且限同噪声口径 |
| `ls` | 面板 `bayes` | 同数据不同估计量 | 半软：chosen 一致率 + 不一致逐条归因 |
| `ls` | `bmdrt_auto` | 差两层 | 软：结论是否互斥 |

> 把 `bayes`/`bmdrt_auto` 当软门槛，等于放弃唯一能证明"封装没改坏"的证据。

> **附带的线程约束（B2-F05 实测）**：`bayes`/`bmdrt_auto` 与内核同代码路径，
> 也就同样继承了 numpyro 的**非线程安全**——`numpyro.primitives._PYRO_STACK`
> 是模块级全局 list，两个 job 同时建模必然撞栈（`all sites must have unique names`），
> **两个 job 都会失败**。面板的 job 是 `threading.Thread` 且无互斥，
> 所以这条不是面板自研代码的 bug，而是**调用方式违反内核约定**；
> 修复应在面板 job 层加串行锁，不动内核。详见 `reports/FINDINGS.md` F-05。

L4 量化定义：20 条谱统计 **同 K 率 / 同扩散档率 / 同 L 判定率 / 门判据一致率**，不一致样本逐条归因。这组数字直接回答 `fast_k` 的悬案——注释原话"LS 用 BIC+可辨识性门禁，bmdrt 用 PSIS-LOO，需在目标数据上确认一致率后再开"，而这个一致率目前没人算过。

> L4 的采样必须在**单线程内串行**跑。若为了省时间改用多线程并发（比如 20 谱 4 路），
> 会直接命中上面的 numpyro 约束，得到满屏 `R_inf duplicated`——这不是拟合失败，
> 是测试方法错了。

---

## 4. 执行批次

| 批次 | 内容 | 人日 | 门禁 |
|---|---|---|---|
| **B0** 基线冻结 | `git diff` 存 patch；文件哈希清单；未跟踪项清单；补 `requirements.txt`；**不提交历史**（由负责人确认后再打 tag） | 0.5 | 快照可 `git apply` 还原；哈希清单覆盖全部入库 py |
| **B1** 对拍 | `tools/parity_check.py`（`--engine ls\|bayes\|bmdrt_auto`，`--layer L1..L4`）；先跑 L1，再 L4 矩阵 | 2.5 | L1、L2 逐位相等；`bayes`/`bmdrt_auto` 同 seed 一致；L4 出一致率基线 |
| **B2** 服务与状态 | 端点×字段矩阵；job 生命周期；并发（**必含两个 `bmdrt_auto`**）；CSV 注入；figure 泄漏（50 次 `/api/plot` 看 RSS） | 1.5 | 无"无生产者字段"；无串号/预算互踩；RSS 增长 < 5% |
| **B3** 前端契约 | 字段映射表；`innerHTML` 审计；缺失值统一；`localStorage` 加版本 | 1.0 | 映射表全覆盖；无 `innerHTML` 接用户输入 |
| **B4** 文档验收 | `panel/README.md`(39 KB) 当规范逐条验收；`detect_L`、`z_w*` 符号/单位确认 | 1.0 | 每条纪律有"落实/未落实"结论 |
| **B5** 汇总 | 问题分级、修复 PR 拆分（**不改行为** / **改行为** 分开） | 0.5 | 每张工单带复现命令 |

顺序不可调：B1 不先做，B2/B3 审的是错的判定。

---

## 5. 分级与工单

| 级 | 定义 | 处置 |
|---|---|---|
| **P0** | 可能导致结论错误：口径不一致、静默 NaN、符号/单位错、K/扩散档选错、同 seed 不一致 | 立即修，修完重跑 B1 |
| **P1** | 静默错误：吞异常仍返回成功、字段无生产者、CSV 注入、并发串号、内存泄漏 | 本批修 |
| **P2** | 一致性债：阈值二写、重复实现、死代码、无依赖声明、注释过期 | 排期修，不动行为 |
| **P3** | 风格、命名、日志 | 记录 |

```
[P?] 短标题
位置：panel/fit_engine.py:822（dbic<6）
现象：
后果：
复现：
建议：
```

---

## 6. 完成定义

1. `bayes`/`bmdrt_auto` 与内核同 seed 逐位一致；`ls` 一致率有基线数字，不一致样本全部归因；
2. 每个阈值/口径只有一处定义；跨引擎比较处全部标注；
3. `git status` 干净，重复副本为零；
4. `tools/parity_check.py --all` + 一次面板冒烟一条命令跑完，写进 `panel/README.md` 的"验证"节。

## 7. 不做

- 不重构 `bm_real.py`（参考实现，动它等于移动标尺）。
- 不趁审查改判据数值（`dbic<6`、`25%`、`0.995` 是研究决策）。
- 不把同 seed 不一致记为"随机性"——那是 P0 翻译错。
- 不换 Web 框架、不拆 `panel.html`、不跑全量 lint。
- 不动 `EISmeasurements/` 与已产出 `figures/`。
- **不改内核加「取消点」**（v3 修订）：进程方案下取消 = `terminate()`，`run()` 的
  K 循环不需要插回调，warmup 也不需要分块（分块会改数值、作废历史结果）。
- **不为了提速打开 `xla_force_host_platform_device_count`**（v3 修订）：1.86× 但换种子，
  见 F-11；要并行就按谱开 worker。

---

## 8. 执行记录

| 批次 | 状态 | 产出 |
|---|---|---|
| B0 | ✅ 完成（非破坏快照，未动 git 历史） | `reports/baseline_2026-12-03.patch`（2 972 行）、`reports/hashes_2026-12-03.txt`（82 文件）、`reports/status_2026-12-03.txt` |
| B1-L1 | ✅ 通过 | `tools/parity_check.py --layer L1`；30 组用例（3 随机参数 × 10 电路），最大相对误差 9.5e-16，0 失败 → **S2 参数翻译接缝已排除** |
| B1-L2 | ✅ 通过（带登记） | 同上 `--layer L2`；`acf` 逐位相等，`rwp_w/rms_rel ≡ √2`（偏差 < 1e-12）→ F-01/F-02/F-03 |
| B1-L3 | 未开始 | 需先把 `decide()` 的输入夹具化 |
| B1-L4 | 未开始 | 20 谱 × 3 引擎；NUTS 单次 3000×1000×3 链，建议挂夜间跑 |
| **B2-F05** | ✅ **已复现，P1；修法已验证** | `tools/race_check.py`（假 run + barrier）；`tools/race_real.py`（真 run）；`tools/race_bayes.py`；`tools/proto_worker.py` → `reports/proto_worker.md`（worker 方案可行性） |
| **B2-F11** | ✅ 已实测 | `tools/chain_parallel.py` → `reports/chain_parallel.md`：3 链现状串行；开多设备 1.86× 但参数差 1e-3 → 不可默认开启 |
| B2 其余 | 未开始 | 端点×字段矩阵、job 生命周期、`/api/export` 注入、figure 泄漏测 |
| B3–B5 | 未开始 | — |

发现清单见 `reports/FINDINGS.md`：**F-05 为 P1（`bayes`/`bmdrt_auto` 两个 job 重叠即双崩 + 进程全局量永久污染；定性为面板的线程化调用违反 numpyro 非线程安全约定，不是内核 bug，修复在面板 job 层）**；F-01～F-04 为 P2；F-06 已解决；F-07 仓库卫生；F-08 待验证。

### B2-F05 执行摘要

| 脚本 | 方法 | 结论 |
|---|---|---|
| `race_check.py` | `bm_real.run` 换假函数，barrier 精确控制交错 | 四条全局量全部**永久**残留：`OUT`、`KW["seed"]`、`sys.stdout`、以及运行中 job 读到的目录错位 |
| `race_real.py` | 真 run + 真 NUTS（250/250/2 链），两 job 并发 | B 在 4.9 s 崩溃：`all sites must have unique names but got 'R_inf' duplicated`；A 216 s 成功。并发下**先崩再污染** |
| `race_bayes.py` | 同进程两线程跑 `bayes`，对照串行 | 串行两条都 ok；并发**两条都失败**，一条 `R_inf duplicated`、一条 `PRNG key NoneType` → 见 `reports/F05b_bayes.md` |

---

## 9. 修法设计（v3，已验证可行）

### 9.1 一句话

**`bayes` / `bmdrt_auto` 派到常驻 worker 进程，`ls` 留在主进程线程。**
「取消」和「重拟合」是同一个原语——`terminate()`，差别只在之后是否起 successor。

### 9.2 为什么可行（实测，不是推断）

`reports/proto_worker.md`（`tools/proto_worker.py`）：

| 项目 | 实测 |
|---|---|
| `spawn` → worker 可用 | 2.4 s（Windows 无 fork，走 spawn） |
| 首拟合（含 jax 编译） | 14.8 s |
| 二次复用（编译缓存命中） | 4.8 s |
| `terminate()` | 0.06 s，`exitcode=-15`，无残留 |
| 被杀后重建 + 首拟合 | ≈ 14 s |
| **两个 worker 同时拟合** | **两条都成功**，墙钟 14.8 s，无串行化 |

最后一行是决定性的：F-05a 那个 `R_inf duplicated` **在进程边界下不再出现**，
因为 `numpyro._PYRO_STACK` 是进程内全局，不是线程内全局。

**代码结构已经支持这个切法**，不需要搬迁逻辑：

- `panel/server.py` 顶层只 import numpy（无 jax）
- `panel/fit_engine.py` 的 `bm_*` / jax 全部是**函数内延迟导入**（1367/1496/1556/1629/1725/1884 行）

所以主进程保持轻量，worker 首次用到 jax 时才付 2.4 s。

### 9.3 取消 ≡ 重拟合

用户问：取消后换引擎重拟合，跟直接重拟合有什么不一样？
**没有不一样**。两者都是「当前 job 作废 → 必要时开新 job」：

| 动作 | 原语 | 结果处理 |
|---|---|---|
| 取消 | `supersede(job, successor=None)` | 已算完的谱保留，未算的标记 `cancelled` |
| 重拟合 | `supersede(job, successor=new_job)` | 同上，然后立刻起新 job |

因为结果**每谱一条 `Pipe.send()`** 回传，杀掉时已经发出的谱都在（最多丢当前那条）。
所以不需要 cancel 标志、不需要内核加取消点——**之前提的「内核 A 类改造」可以不做**。

只有一种情况要区分：**幂等命中**。指纹相同（引擎 + 模型 + cfg + `sid` + `sorted(mask)`）
且 job 在跑 → 直接返回原 `job_id`，不 kill 不重启。指纹漏掉 mask 会把「改了屏蔽点」
误判成重复，用户点了没反应。

### 9.4 边界与已知坑

1. `Pipe.send()` 是同步写；被杀时正在写一半 → 读端 `UnpicklingError`，必须丢弃该条继续读。
   不能用 `Queue`：feeder 线程的缓冲会随 `terminate` 蒸发。
2. worker 复用会继承上一 job 的 `bm_real.KW`/`OUT` 残留 → **job 开头显式重置**，或崩溃后重建 worker。
3. 内存：一个 worker ≈ 500 MB–1 GB。本机 15.8 GB / 4 物理核 → **池大小默认 1**，
   多谱想并行再开到 2（开到 3 会与 3 链抢核）。
4. 取消粒度 = 当前谱。单谱 `bmdrt_auto` 杀起来是 0.06 s，但**下一个 job 要等 14 s 重建**。

### 9.5 硬件约束（已核实）

- **没有可用 GPU**：`jax.default_backend()=='cpu'`、`devices=[CpuDevice(id=0)]`；
  显卡 Intel Iris Xe 集显，无 `nvidia-smi`、无任何 cuda 包。JAX 只支持 CUDA/ROCm，
  Intel 集显没有后端。且本模型 ~10 参数 / 32–61 点，GPU 启动开销会吃掉全部收益。
- **并行单元是「谱」不是「链」**：`num_chains=3` 在 CPU 上串行跑，开多设备能快 1.86×，
  但会改变 RNG 切分（参数差 1e-3），**破坏「同 seed 逐位一致」**（F-11）。
  要提速就走 worker 池按谱并行，每条谱的拟合一字不改。



