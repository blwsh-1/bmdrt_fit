# F-05 复现 · `fit_spectrum_bmdrt_auto` 进程级全局污染

被审代码：`panel/fit_engine.py:1931-1964`（`bm_real.KW` / `bm_real.OUT` / `redirect_stdout` 的保存—改写—还原）。
调用方：`panel/server.py:1978` `threading.Thread(..., daemon=True)` —— job 是线程，共享进程全局。

**方法**：`bm_real.run` 换成受控假函数（只替换 NUTS 计算，封装层的全局操作一行未改），用 barrier 精确控制两个 job 的交错时点。

## 对照组：两个 job 串行

| 状态 | `bm_real.OUT` | `KW.seed` | `sys.stdout` 是真 stdout |
|---|---|---|---|
| 开始前 | `figures` | 0 | True |
| 结束后 | `figures` | 0 | True |

结论：干净，符合预期（此组用于证明污染由 job 重叠引起，而非脚本副作用）。

## 实验组：两个 job 重叠（前端连点两次 fit 即可触发）

### 观察点 A —— 运行中的 job 读到的 `OUT` 被另一个 job 的 finally 改回

| 时点 | `bm_real.OUT` |
|---|---|
| A enter out | `D:\bmdrt_fit\panel\workspace\results\bmdrt_auto` |
| B enter out | `D:\bmdrt_fit\panel\workspace\results\bmdrt_auto` |
| A exit out | `D:\bmdrt_fit\panel\workspace\results\bmdrt_auto` |
| B exit out | `figures` |

- A、B 各自把 `figures` 与面板目录当成「原值」存下。
- A 先结束，`finally` 把**全局** `OUT` 写回 `figures`，而 B 还在 `run` 里。
- B 走到 `bm_real.py:3218` 读 `OUT` 时拿到的就是 `figures` —— **图与电路图写到项目根 `D:\bmdrt_fit\figures\`，不是面板目录**。
- B 结束再把自己的「原值」（面板目录）写回 → 面板进程的 `OUT` 永久停在 `D:\bmdrt_fit\panel\workspace\results\bmdrt_auto`，此后命令行跑 `bm_real.py` 的产物也落这里。

**已复现：B 的落盘目录错。**
注意 `plot_real` / `draw_circuit` 也在 `run` 里（3221/3228 行），即**两个线程同时在进程内调用 matplotlib**：这既是目录错位，也是另一条并发隐患（记为 F-08，需单独验证 pyplot 全局状态）。

### 观察点 B —— `KW` 还原错位，永久残留

| 时点 | `KW.seed` |
|---|---|
| A enter kw_seed | 11 |
| B enter kw_seed | 22 |
| A exit kw_seed | 22 |
| B exit kw_seed | 0 |
| **两个 job 都结束后** | **11** |

读法：`A enter` 已是 11（A 自己写的），`A exit` 已是 22（**A 运行期间被 B 顶替**），`B exit` 是 0（A 的 `finally` 已还原），**最终却是 11**（B 的 `finally` 把它当「原值」写回）。

此后任何走 `bm_real` 的调用都沿用这个 seed（`bm_real.py:98` 的模块默认是 0）。

触发条件：`server.py:1966` 对 `bmdrt_auto` 只保留 `seed` / `fast_k` 两个字段，而 `panel.html:1266` **无条件**发送 `seed`（默认 0）→ `cfg` 恒非空 → `if cfg:` 恒真 → 这段代码每次执行都进。两个 job 的 seed 相同时残留值恰好等于原值（表面无害），**不同 seed 才会留下错值**，所以这条是「条件性必现」。

### 观察点 C —— `sys.stdout` 被换成已离开上下文的 StringIO

| 时点 | `sys.stdout` 是真 stdout |
|---|---|
| A enter stdout_is_real | False |
| B enter stdout_is_real | False |
| A exit stdout_is_real | False |
| B exit stdout_is_real | True |

`contextlib.redirect_stdout` 交换的是**全局** `sys.stdout`，不是线程局部。
B 进入时把 A 的 StringIO 存成自己的 old；A 先退出、恢复真 stdout（所以 B 结束**前**看到的还是真 stdout）；B 的 `__exit__` 又把 A 的 StringIO 写回去 —— **B 结束之后，进程的 stdout 是 `StringIO`**。

后果：服务此后的所有日志写进一个无人读取的内存缓冲，表现为「跑完第二个 job 之后控制台再无输出」；缓冲只增不减，是内存泄漏。
本脚本第一版就踩了这个坑：报告已算完，`print(text)` 却全进了那个 StringIO，终端一片空白 —— 这正是用户会看到的现象，只是更难归因。

## 判定

**F-05 成立，P0。** 两个 `bmdrt_auto` job 重叠后，进程环境出现**永久性**污染（只有重启进程才清）：

1. 正在运行的 job B 读到 `OUT = figures`，图落到了错误目录（应为 `/d/bmdrt_fit/panel/workspace/results/bmdrt_auto`）；
2. `bm_real.OUT` 残留为 `D:\bmdrt_fit\panel\workspace\results\bmdrt_auto`（原值 `figures`）；
3. `bm_real.KW["seed"]` 残留为 11（原值 0）；
4. `sys.stdout` 残留为 `StringIO`；

所以这不是「偶发串号」，而是**一次重叠之后，该进程后续所有结果都受影响**：图落到 `figures/`、CLI 产物跟着面板跑、日志永久静默。

触发面：用户开两个标签页、或连点两次「全自动拟合」，即可命中。单 job 内多条谱是串行循环（`_run_fit` 遍历 ids），不触发。

## 修复方向（仅记录，不在本次审查内改）

1. **最小改动**：把 `bm_real.KW` / `bm_real.OUT` / stdout 重定向挪到**进程级互斥**下——一个模块级 `threading.Lock()`，整段 `try/finally` 包在锁里。代价：两个 `bmdrt_auto` job 串行化（本来就是 3000×1000×3 的重活，串行不会让单 job 变慢）。
2. **根治**：`bm_real.run` 收 `kw` / `out` 显式参数，而不是读模块全局。但这是改内核接口，属于 §7 不做清单里的"不重构"，需单独立项。
3. **stdout 单独处理**：即便加了锁，`redirect_stdout` 仍会吞掉其它线程的日志。更好的做法是给 `bm_real` 传一个 `verbose` 开关或 logging handler，而不是重定向全局 stdout。
