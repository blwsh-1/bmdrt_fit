# worker 进程方案 · 可行性验证

- 环境：py3.10，spawn 模式（Windows 无 fork）
- 谱：32 点，1e-2–1e5 Hz，1% 白噪声；引擎 `bayes`，模型 `V`
- 小预算 {'n_warmup': 100, 'n_samples': 160, 'num_chains': 2, 'seed': 1}，长任务 {'n_warmup': 4000, 'n_samples': 4000, 'num_chains': 3, 'seed': 1}

## 1. 启动、复用、杀死

| 阶段 | 耗时 | 结果 |
|---|---|---|
| spawn → import 完成 | 2.4 s | `import 自计 2.10 s` |
| 首拟合（含 jax 编译） | 14.8 s | `BAYES_V_K1` |
| 二次复用（已编译） | 4.8 s | `BAYES_V_K1` |
| `terminate()` → 进程消失 | 0.06 s | alive=False，exitcode=-15 |

- 长任务在收到 `start` 后 1.0 s 被杀（预算 {'n_warmup': 4000, 'n_samples': 4000, 'num_chains': 3, 'seed': 1}），进程 已死，无残留线程。

## 2. 被杀后重建

### 被杀后重建

| 阶段 | 耗时 | 结果 |
|---|---|---|
| 重建 worker（import jax） | 2.0 s | ready=True |
| 重建后首拟合（重新编译） | 11.8 s | `BAYES_V_K1` |

- 「杀掉重来」端到端成本 ≈ **14 s**（用户从点下到新任务开始计算）。

## 3. 并发

### 两 worker 真并行（对照 F-05a）

| 进程 | 结果 |
|---|---|
| worker A | `BAYES_V_K1`（14.8 s） |
| worker B | `BAYES_V_K1`（14.6 s） |
| 墙钟总耗时 | 14.8 s（单条 14.8 s） |

- 两条**都成功**：进程边界把 `numpyro._PYRO_STACK` 隔开了，F-05a 的 `R_inf duplicated` 不再出现。

