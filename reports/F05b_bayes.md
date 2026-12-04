# F-05b · `bayes` 引擎并发（numpyro trace 栈冲突）

`numpyro.primitives._PYRO_STACK` 是**模块级全局 list**（已核实），所有 `seed` / `trace` / `substitute` 上下文都往里压。面板的 job 是 `threading.Thread`，因此两个 job 同时进入 numpyro 建模时，栈会交错 —— 报错形式就是 trace 校验：`all sites must have unique names`。

预算 100/160/2 链（面板默认值）。

| 场景 | job | 结果 | 谱 |
|---|---|---|---|
| 同线程先后（对照） | #1 | ok `BAYES_V_K1` | `R + (R|Q) + (R|Q)` |
| 同线程先后（对照） | #2 | ok `BAYES_V_K1` | `R + (R|Q) + (R|Q) + (R|Q)` |
| 两线程同时·同谱参数族 | #2 | ERR `RuntimeError: 贝叶斯全部失败：K1: AssertionError: all sites must have unique names but got `R_inf` duplicated` | `R + (R|Q) + (R|Q) + (R|Q)` |
| 两线程同时·同谱参数族 | #1 | ERR `RuntimeError: 贝叶斯全部失败：K1: AssertionError: ` | `R + (R|Q) + (R|Q)` |
| 两线程同时·不同电路 | #1 | ERR `RuntimeError: 贝叶斯全部失败：K1: AssertionError: all sites must have unique names but got `R_inf` duplicated` | `R + (R|Q) + (R|Q)` |
| 两线程同时·不同电路 | #2 | ERR `RuntimeError: 贝叶斯全部失败：K1: TypeError: unexpected PRNG key type <class 'NoneType'>` | `R + (R|Q) + W` |

## 判定

**并发导致崩溃，串行正常。** 同一份代码、同一组预算，差别只在「是否同时进入 numpyro」，因此根因是线程共享 trace 栈，不是模型或数据问题。

这只影响 `bayes` 与 `bmdrt_auto`（都走 `bm_core.fit`）；`ls` 引擎是纯 numpy/scipy，不受影响。

## 对面板的含义

- 现状：**两个用户/两个标签页同时做贝叶斯或全自动拟合，后进入者大概率直接报错**，而且报的是 numpyro 内部断言，用户无法归因。
- `ls` 引擎可并发。
- 修复方向同 F-05：进程级互斥（把 numpyro 调用串行化），或用 `multiprocessing` 隔离每个 job。后者更彻底，且能顺带解决 F-05 的全局量污染。
