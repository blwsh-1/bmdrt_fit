# 审查发现登记（B1 阶段）

> 只登记已复现的条目；未复现的假设进 §待验证，不混进结论。
> 复现命令统一：`D:/dmdrt/env/Scripts/python.exe tools/parity_check.py --all`

## 已复现

### F-01 [P2] `rwp_w` 与 `rms_rel` 同名不同量，差 √2

- 位置：`panel/fit_engine.py:532 _resid_quality` ↔ `spectrum_metrics.py:123 metrics`
- 事实：同一组残差，`rwp_w / rms_rel ≡ 1.414214`（三形态残差全部，偏差 < 1e-12）
- 成因：面板分母 `√mean(|Z·wt|²)=1`，内核按 Re/Im 分量摊开 → `rms_rel = Rwp/√2`
- 影响：比值型门槛（`ADOPT_RATIO=1.5`）免疫；**绝对阈值**受影响——
  `ADOPT_DELTA=0.3` 个百分点、README 里"Rwp<2%"这类表述，换引擎引用就会差 41%
- 建议：在口径对照表里固定换算关系；结果表标注是哪一个 Rwp

### F-02 [P2] 面板多算一个不加权 `rwp`，内核无对应量

- 位置：`panel/fit_engine.py:554`
- 事实：`rwp`（Σ|e|/Σ|Z|）只出现在面板，注释自述"只作展示"
- 影响：结果表并列 `rwp` 与 `rwp_w`，差 10–50%（尖刺残差 3.61% vs 2.37%）
- 建议：B3 核对前端列名/排序是否按不加权值排序

### F-03 [P2] `_acf_max` 是 `bm_experiments.acf_max` 的逐行拷贝

- 位置：`panel/fit_engine.py:517` ↔ `bm_experiments.py:174`
- 事实：公式逐位相同（L2 实测差 0.0e+00），代码是复制的
- 建议：改为 import，避免两处漂移

### F-04 [P2] 文件头注释与实现不符，会误导审查边界

- 位置：`panel/fit_engine.py:9-10`（"适合交互式批量：不做 NUTS"）
- 事实：同文件 1320 行起是 NUTS 封装、1876 行起是 `bm_real.run` 全自动
- 影响：按注释划范围会漏掉约 800 行贝叶斯路径
- 建议：注释改为三引擎说明（`ls` / `bayes` / `bmdrt_auto`）

### F-05 [P1] 面板用线程跑 numpyro，但没有任何互斥 → 两个贝叶斯 job 重叠即双崩

**定性**：这条**不是内核 bug，是调用方式的约束**。`bayes` 是 bmdrt 的 NUTS 手动档，
`bmdrt_auto` 是 `bm_real.run` 全自动档，两者都走 `bm_core.fit` → numpyro。
`numpyro.primitives._PYRO_STACK` 是**模块级全局 list**（已核实），numpyro 本身
**不支持多线程并发调用**。面板把 job 放 `threading.Thread` 里跑（`server.py:1978`），
却没有排队或互斥，于是把这条内核约束暴露成了用户可见的崩溃。

**所以修复位置在面板的 job 层，不在内核**（内核不改，符合方案 §7 不做清单）。
反过来，任何别处并发调 `bm_core.fit`（脚本、notebook）也会撞同一面墙，
建议在内核 README 里补一句「非线程安全」。

- 位置 A（崩溃）：`bm_core.fit` → numpyro，根因 `numpyro.primitives._PYRO_STACK`
- 位置 B（污染）：`panel/fit_engine.py:1931-1964`（`bm_real.KW` / `OUT` / `redirect_stdout`）

**F-05a 并发必崩（`reports/F05b_bayes.md`）**

| 场景 | 结果 |
|---|---|
| 同线程先后（对照） | 两条都 `ok` |
| 两线程同时·同谱族 | **两条都 `RuntimeError`**：`AssertionError: all sites must have unique names but got 'R_inf' duplicated` |
| 两线程同时·不同电路 | **两条都失败**，其中一条 `TypeError: unexpected PRNG key type NoneType`（随机流也被串） |

同一份代码、同一组预算，差别只在「是否同时进入 numpyro」→ 根因确定为线程共享
trace 栈，不是模型或数据问题。`race_real.py` 的真 `bmdrt_auto` 并发同样命中
（B 在 4.9 s 崩，A 跑完 216 s）。

**触发路径**（不依赖「并发功能」，前端是 3 选 1 单 job 交互，但没有任何拦截）：

| # | 路径 | 可达性 |
|---|---|---|
| 1 | `bmdrt_auto` 单次 3000/1000/3 约十分钟，用户等不及，改参数或换引擎再点「重拟合这一条」 | **高**——等待期操作的动机很强 |
| 2 | 连点两次「拟合」（`$('fit')` 提交后不禁用） | 中 |
| 3 | 开两个标签页 | 中 |
| 4 | 内网第二个用户 | 低（当前是单机自用） |

- 前端事实：`panel.html:1276` `$('fit').onclick=()=>submitFit()`，提交后**不禁用按钮**；
  `poll()` 只是 `setTimeout` 循环（1356 行），不拦截任何操作；`$('st')` 只显示「拟合中 x/y」。
- 服务端事实：`/api/fit`（`server.py:1960-1983`）无 busy 检查，
  `STATE['jobs']` 允许同时挂多个 job，每个 job 独立起线程。
- 结论：**同一个用户、同一个标签页就能触发**，不需要任何「并发功能」。

**F-05b 全局量污染（`reports/F05_race.md`，假 run + barrier 精确交错）**

| # | 现象 | 后果 |
|---|---|---|
| 1 | 运行中的 job B 读到 `OUT = figures` | 图与电路图写到**项目根** `figures/`，不是面板目录 |
| 2 | `bm_real.OUT` 残留为 panel 临时目录 | 此后命令行 `bm_real.py` 的产物也落这里 |
| 3 | `bm_real.KW["seed"]` 残留为上一个 job 的值 | 后续所有 `bm_real` 调用沿用错误 seed |
| 4 | `sys.stdout` 残留为已离开上下文的 `StringIO` | 服务日志**永久静默**，缓冲只增不减 |

- 「永久」是关键：只有重启进程才清。一次重叠之后，该进程后续所有结果都受影响。
- 真实场景下崩溃先于污染发生（崩得快），所以用户看到的是「报错」，不是「结果错」——
  但两者同源，修锁时一起解决。
- 条件性：`KW` 那条要求两 job 的 `seed` 不同（`panel.html:1266` 无条件发 `seed`，
  默认 0，故 `cfg` 恒非空、`if cfg:` 恒真）；`OUT`/`stdout` 无条件命中。
- 对照组（串行）环境干净，证明污染由**重叠**引起。

**影响矩阵**（只有两个 numpyro 调用重叠才危险）：

| 组合 | 结果 |
|---|---|
| `ls` + `ls` / `ls` + `bayes` / `ls` + `bmdrt_auto` | 安全（只有一个 job 进 numpyro；`ls` 也不读 `KW`/`OUT`） |
| `bayes` + `bayes` / `bayes` + `bmdrt_auto` / `bmdrt_auto` + `bmdrt_auto` | **两个 job 都失败** |

**修复方向**（不在本次审查内改；1 与 2 已用原型实测，见 F-09）：
1. 临时：面板 job 层加模块级 `threading.Lock()`，把「进 numpyro + 改 `KW`/`OUT`
   + 重定向 stdout」整段串行化。一次加锁同时解决崩溃与四条污染，内核零改动。
2. **推荐**：`bayes`/`bmdrt_auto` 派到 worker 进程（`spawn`），`ls` 留线程。进程边界
   天然隔离 `_PYRO_STACK` 与 `KW`/`OUT`/`stdout`，且 `terminate()` 就是取消。
   实测：两个 worker **同时拟合两条都成功**（F-09），成本 2.4 s 启动 + 约 12 s 首编译。
3. 兜底：`/api/fit` 检测已有 `running` job 就返回 409 + 前端禁用按钮。
   只挡住误操作，挡不住两个用户，但作为补充能给出明确提示而不是静默排队。

### F-09 [设计结论] worker 进程方案实测可行，且顺带消灭 F-05 的崩溃

- 脚本：`tools/proto_worker.py`（原型，未改生产代码）→ `reports/proto_worker.md`
- 环境：py3.10 / Windows `spawn`（无 fork）/ 4 物理核 8 逻辑核 / 15.8 GB

| 阶段 | 耗时 |
|---|---|
| `spawn` → `import jax` 完成 | **2.4 s**（import 自计 2.10 s） |
| 首拟合（含 jax 编译，预算 100/160×2 链） | 14.8 s |
| 二次复用（编译缓存命中） | **4.8 s** |
| `terminate()` → 进程消失 | **0.06 s**（`exitcode=-15`，无残留） |
| 被杀后重建 + 首拟合 | 2.0 + 11.8 s ≈ **14 s** |

- **F-05a 的根因被进程边界消掉**：两个 worker 同时拟合两条不同谱，**两条都成功**
  （各 14.8 / 14.6 s，墙钟 14.8 s，无串行化）。`R_inf duplicated` 不再出现。
  → 「进程不共享 `_PYRO_STACK`」这一条从推断变成实测。
- 由此，**取消与重拟合是同一个动作**：`terminate()`。差别只在 terminate 之后是否
  立刻起 successor。不需要 cancel 标志、不需要内核加取消点。
- 唯一需要防御的边界：worker 被杀时若正 `send()` 到一半，读端会抛
  `pickle.UnpicklingError`；必须 catch 并丢弃该条，否则读线程死掉（原型已按此处理）。
- 结果必须 **每谱一条消息**、用 `Pipe.send()`（同步）；不能用 `Queue`（feeder 线程
  缓冲会随 `terminate` 蒸发）。

### F-10 [结论] 这台机器没有可用 GPU，且 GPU 也不解决本项目的瓶颈

- 事实：`jax.default_backend() == 'cpu'`，`jax.devices() == [CpuDevice(id=0)]`；
  显卡是 **Intel Iris Xe（集显）**，无 `nvidia-smi`，pip 里无任何 `jax-cuda`/`nvidia-*` 包。
- JAX 的 GPU 后端只支持 NVIDIA CUDA / AMD ROCm（Linux），**Intel 集显没有 JAX 后端**，
  装驱动也没用（那是 PyTorch/IPEX 的路）。
- 即便有 CUDA：本模型 ~10 个参数、32–61 个数据点，单步 NUTS 计算量极小，GPU 的
  kernel launch 开销（~10 µs/步）会吃掉全部收益；并行度只有 3 条链，不值得。
- 真正的并行单元是「谱」不是「链」——多谱本来就该靠多进程，而不是 GPU。

### F-11 [P1·决策项] 3 条链在 CPU 上是**串行**跑的；开多设备快 1.86×，但会改数值

- 脚本：`tools/chain_parallel.py` → `reports/chain_parallel.md`
- 现状：numpyro 只看到 1 个 CPU 设备，`num_chains=3` 实际一前一后跑
  （日志原话：`There are not enough devices to run parallel chains: expected 3 but got 1`）
- 打开 `XLA_FLAGS=--xla_force_host_platform_device_count=3` 后：

| 设定 | jax 设备 | 采样耗时 | 加速 |
|---|---|---|---|
| 现状（串行） | 1 | 14.2 s | — |
| 3 设备并行 | 3 | 7.6 s | **1.86×** |

- **但参数不是逐位相同**：`R1` 29.61093 → 29.60774、`Q1` 0.00040531 → 0.00040562
  （相对差 1e-4～1e-3），8/10 个参数有差异。
- 成因不是浮点重排（那会是 1e-15），而是 **RNG 切分方式不同**：`chain_method`
  从 `sequential` 变 `parallel` 后，每链拿到的 subkey 变了 → 等价于换了种子。
- 影响：这条**破坏「同 seed 逐位一致」**，而这是本项目 L4 对拍的验收前提。
  所以不能默认打开；若要提速，正确做法是 **worker 池按谱并行**（每条谱的拟合
  一字不改，bitwise 安全），而不是拆链。

### F-08 [待验证] `plot_real` / `draw_circuit` 在两个线程里同时跑 matplotlib

- 位置：`bm_real.py:3221` / `3228`，由 `run()` 调用，而 `run()` 在面板里跑在线程中
- 待验：`pyplot` 全局 figure 状态是否串号、`draw_circuit` 的字体缓存是否冲突
- 与 F-05 同源（都在 `run` 内的全局状态），但机制独立，需单独复现

## 待验证（已定位，B2 执行）

### F-06 [已解决] 仓库无依赖声明
- B0 已补 `requirements.txt`（py3.10.7 / numpy 2.2.6 / scipy 1.15.3 / jax 0.6.2 /
  numpyro 0.19.0 / pandas 2.3.3 / matplotlib 3.10.9 / openpyxl 3.1.5 / arviz 0.23.4）
- 仍缺：无 `pyproject.toml`、无 CI

### F-07 [P2] 未跟踪副本
- `workspace/topo_refactor/_bm_top_ref.py`（1 452 行，`bm_top` 旧副本）
- `panel/_panel_check.js`（95 KB，实为 `panel.html` 快照，扩展名错）
- `panel/workspace/state.json`（运行期活数据）
- 建议：前两个删除或移入 `archive/`；第三个进 `.gitignore`

## 已排除

### S2 参数翻译（`W/Ws/Wo` 与 `R‖Q ↔ HN`）

L1 对拍 30 组（3 组随机参数 × 10 种电路），最大相对误差 **9.5e-16**，全部 PASS。
面板 `R‖Q` 的 `τ=(R·Q0)^{1/n}` 与内核 HN（`ζ=1`）逐点一致；`W↔Aw`、`Wo↔Rwo`、`Ws↔Wshort` 一致。
→ **当前代码里这条接缝没有问题**，历史那个"Ws 当半无限传"的错已修好，L1 可作为回归门禁保留。
