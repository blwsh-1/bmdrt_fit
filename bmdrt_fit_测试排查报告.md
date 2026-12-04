# bmdrt_fit 代码审核测试排查报告

> 面向代码维护人员｜测试记录 + P0/P1 整改已完成｜T14–T17（P2）见文末遗留清单

## 一、测试环境与基线

| 项 | 值 |
| --- | --- |
| 仓库路径 | D:\bmdrt_fit（测试副本 D:\bmdrt_fit_test，破坏性测试全部在副本进行） |
| 测试基线 commit | `1d0a8d3`（前置发布提交；整改逐 commit 见文末） |
| git 程序 | D:\Git\cmd\git.exe |
| 验证 Python | D:\dmdrt\env\Scripts\python.exe（3.10.7） |
| 依赖版本 | numpy 2.2.6 / scipy / jax / numpyro / matplotlib / pandas（齐全，用 `-I` 隔离运行） |
| 操作系统 | Windows 11 Pro 10.0.26100 |
| 测试数据来源 | 合成基准谱（RC/ZARC 解析式，已知真值）+ EISmeasurements 真实 Gamry 2E xlsx |
| 服务端口 | 集成测试用 8799/8800/8801/8802，与正式 8766 隔离；测试副本 workspace/results 独立 |

说明：结论分五类（已复现 / 未复现 / 源码确认但未复现 / 无法测试 / 已修复并回归通过）。「未复现」不代表无风险，仅表示给定条件未触发；各用例的并发时序与日志见证据位置。

## 整改结果速览

| commit | 项 | 修复一句话 | 回归 |
| --- | --- | --- | --- |
| ff1a557 | T01 相位单位 | 统一到 spectrum_io.phase_unit，列名→值域→报错不猜，支持手动指定 | 弧度谱 Zre 偏差 6.62 Ω → 5e-7 |
| 823afc7 | T02 LS 未收敛 | 逐起点记录 success/status，未收敛标 unconverged、进硬门、导出加列 | mock 未收敛全剔除；真实谱结果逐位不变 |
| 541fe96 | T03 诊断贯通 | rhat/ESS/发散透传到候选/ranking/reason/快照/导出；缺失≠通过 | 低预算链界面即显示「采样未收敛」 |
| 5036503 | T04 bmdrt_auto | 内核全局段互斥锁，仅 bmdrt_auto 之间串行 | 双任务交叉 2 次 → 0 次 |
| ae69f54 | T05-T07 | 结果写回前校验 data_hash/mask，删→丢弃，变→标 stale | 端到端三场景复测通过，重启持久 |
| 7649d5c | T08 保存失败 | _save_state 返回成败，persist_error 透出全部 10 个调用点+前端告警 | 注入不可写目录后明确报失败 |
| a739144 | T09-T10 | 快照先整体校验后改动；merge 冲突另存新 ID 并报数 | 损坏快照 400 零污染；篡改不覆盖原谱 |
| 28b645b | N01 新发现 | 表头窗口 40→400 行（Gamry 表头在 97 行）+ 实现 xlsx_sheet 选表 | **13/13 真实文件导入成功** |

---

## 二、T01–T18 结果表

| 编号 | 主题 | 优先级 | 结论 | 证据位置 |
| --- | --- | --- | --- | --- |
| T01 | 相位单位识别 | P0 | 已复现 | tests_review\unit_report.txt（T01）；server.py:273 |
| T02 | LS 未收敛处理 | P1 | 已复现 | unit_report.txt（T02）；fit_engine.py:449-463 |
| T03 | Bayesian 诊断传递 | P1 | 已复现 | tests_review\bayes_report.txt；fit_engine.py:1555-1557 |
| T04 | bmdrt_auto 并发 | P1 | 已复现 | unit_report.txt（T04）；fit_engine.py:1961-1992 |
| T05 | 拟合期间删除谱 | P1 | 已复现 | tests_review\http_report.txt（T05）；server.py:438-473 |
| T06 | 拟合期间清空全部 | P1 | 已复现 | http_report.txt（T06）；server.py:438-484 |
| T07 | 拟合期间改坏点/换快照 | P1 | 已复现 | http2_report.txt（T07）；server.py:373/2626-2630/438-448 |
| T08 | 状态保存失败 | P1 | 已复现 | unit_report.txt（T08）；server.py:98-107 |
| T09 | 损坏快照 replace | P1 | 已复现 | http_report.txt（T09）；server.py:2771-2791 |
| T10 | merge 快照 ID 冲突 | P1 | 已复现 | http_report.txt（T10）；server.py:2786-2791 |
| T11 | 回收站容量/撤销 | P2 | 已复现 | unit_report.txt（T11）；server.py:164-169，panel.html:1555/1762 |
| T12 | 并发同名导入 | P2 | 已复现 | http_report.txt（T12）；server.py:310-311 |
| T13 | 重复频率输入 | P2 | 已复现 | unit_report.txt（T13）；spectrum_io 无检测，fit_engine.py:1202 |
| T14 | 异常 XLSX 资源保护 | P2 | 源码确认但未复现 | http2_report.txt（T14）；spectrum_io.py:177-202/216-236 |
| T15 | HTTP 请求体超限 | P2 | 源码确认并已验证 | http_report.txt（T15）；server.py:2426-2427 |
| T16 | 动态 HTML 特殊字符 | P2 | 源码确认但未复现 | http2_report.txt（T16）；panel.html:1334/893 vs 1301/2070 |
| T17 | 任务历史记录管理 | P2 | 源码确认（无清理） | res_report.txt（T17）；server.py 全文无 jobs 清理 |
| T18 | 界面/快照/导出一致性 | P1 | 未复现（同版本一致） | http_report.txt（T18）；export_data.py:115/131/153 |
| **N01** | **真实数据导入全部失败（新发现）** | **P0** | **已复现** | tests_review\survey.txt / diag2.txt / zcurve2.txt |

---

## 三、关键用例详情

### T01 相位单位（P0）
同一物理谱生成 degree 版与 radian 版，分别导入：
- deg 版 Zre 与基准最大偏差 **4.9e-7 Ω**（正常）
- rad 版 Zre 与基准最大偏差 **6.62 Ω**（错误）

根因：`server.py:273` 用 `deg = nanmax(|ph|) <= 360` 判单位，弧度谱 `max|ph|=0.69` 被当成度制再次 `deg2rad`。三处判定口径不一致：server 用 `<=360`、`fit_store.py:106` 用 `>7`、`bm_real.py:167` 用 `>π 才判度、判不出报错`。主链路 bm_real 已是安全口径，但面板导入与 fit_store 仍会误判。

### T02 LS 未收敛（P1）
mock `least_squares` 恒返回 `success=False/status=1/message=max_nfev 超限`，`fit_one` 仍产出正常候选（rmse=0.406、参与排名）。返回字典键 = `[bic,corr_top,frac_best,max_corr,model,p,params,q_bound,rel_se,rmse,rs_at_lo,zmodel]`，**不含 success/status/message/nfev/optimality**。`fit_engine.py:449-463` 只按 `sol.cost` 选 best，未收敛解可与正常候选无区别地被采纳。

### T03 Bayes 诊断传递（P1）
低预算采样（warmup=40/sample=40）下：
- 内核 `bm_top.fit_adr` 原生返回 **有** 诊断：`rhat_max=1.60`、`ess_min=4.24`、`divergences=29`，notes 明确判「链未混匀，后验不可用」；
- `fit_engine.fit_spectrum(bayes)` 每候选只剩 `[acf,bic,elpd,model,p,params,rmse,rwp,rwp_w,zmodel,zmodel_plot]`，**rhat/ESS/divergences 被丢弃**（`fit_engine.py:1555-1557` 只透传 elpd）；
- `server._run_fit_inner` 组装结果行字段也不含任何采样诊断。

结果：曲线误差排名与采样可信度无法分开显示，诊断缺失被当作「无诊断」而非「诊断不通过」。

### T04 bmdrt_auto 并发（P1）
两任务并发（cfg.seed 分别 11/22）：进入时各自看到自己的 seed，退出时 `bm_real.KW.seed` 已被另一任务改写，**交叉污染成立**。根因：`fit_engine.py:1961-1992` 用模块级 `bm_real.KW / bm_real.OUT` 传配置，并用 `contextlib.redirect_stdout` 改写进程级 `sys.stdout`——均非线程局部状态。

### T05/T06/T07 拟合期间数据变更（P1）
- T05：拟合中删除谱，任务结束后 `results` 仍含该 id、`spectra` 已无 → **孤立结果**。
- T06：运行中清空全部，结束后且**重启后** `results` 仍含旧结果、`spectra=0` → 清空被旧任务写回污染并持久化。
- T07：运行中把 mask 改成 [3,4]，结束后 `spectra.mask` 长度=2 但 `result.nmask=0`，无过期标记 → 结果由旧输入算出却显示新 mask。

共性：`server.py:438` 任务完成时无条件 `STATE['results'][sid]=...`，不校验谱是否已删/清空/mask 版本变化。

### T08 保存失败（P1）
故障注入把 `_STATE_FILE` 指向不存在目录：导入仍返回 `ok=True`。旧 state 文件在失败前后字节一致（原子替换保护旧档 OK），但 `server.py:98-107` 只 `print` 不返回成败，调用方照常报「持久化成功」。

### T09/T10 快照校验与冲突（P1）
- T09：构造「f 长度 3 vs zre 长度 2 + 含 NaN + results 引用不存在 ghost」的坏快照，replace 加载仍 `ok=True`，且**先清空原状态再灌入损坏数据**。
- T10：merge 加载时同 ID 谱被静默覆盖（内容清零、改名均被接受），无冲突提示。

`server.py:2771-2791` 只校验 payload 顶层是 dict、spectra/results 是 dict，不校验数组长度/有限性/引用完整性。

### T11–T13 数据管理边界（P2）
- T11：连删 60 条，回收站 `_trash_put` 上限 50，sp000–sp009 被永久丢弃；前端文案却称「可一次放回全部」。
- T12：两并发同名不同内容导入，后到者覆盖先到者，只剩 1 份无提示（`server.py:310-311` key 计算在 LOCK 外）。
- T13：重复频率点原样保留、拟合未报错未提示（`fit_engine.py:1202` 只 argsort 不 unique，而 bm_real/fit_store 会取平均——口径不一致）。

### T14/T15 资源保护（P2）
- T14：openpyxl 生成真实大 xlsx（压缩 12 MB / 解压 50 MB / 30 万单元格×3 表），`spectrum_io.parse` 耗时 13.4 s、Python 堆峰值 496 MB，全量 `ET.fromstring` 读入、无解压体积/单元格/行数预算；极端 zip bomb 构造件在 XML 建树阶段被解析器拒绝未失控。服务进程未失去响应。
- T15：发送 30 MB 非法请求体，状态 400 / 耗时 0.07 s，服务后续健康检查 200 正常。`server.py:2426` `self.rfile.read(Content-Length)` 无上限，先整包读进内存再报 JSON 错误，未出现 413 提前拒绝。

### T16 前端 HTML 安全（P2）
`session/load` merge 可原样入库谱名 `<img src=x onerror=alert(1)>`（导入路径有 `_safe_name` 白名单，但快照加载不经此校验）。渲染层静态核对：谱列表用 `esc(s.name)` 安全（panel.html:1301/2070），但结果列表 `${r.name}`（1334）与 styleid `${r.name}`（893）直接拼进 innerHTML **未转义**。浏览器动态点击验证未执行（结论按源码路径判定）。

### T17 任务历史（P2）
连续 15 个短任务，`STATE['jobs']` 无清理逻辑（全文 grep 无 prune/MAX_JOBS），单调增长；jobs 不落盘、重启即清空。增长可预测，无「误清运行中任务」风险（因为根本没有清理）。

### T18 导出一致性（P1）
同一结果版本下，界面/快照/导出的 chosen 模型与参数 hash 完全一致（`54ba498ddf`）。三载体均取自 `STATE['results']`。风险不在导出本身，而在 T05–T07：旧任务写回后导出会指向旧结果，但导出不校验版本。

---

## 四、N01（新发现，P0 阻断）：真实数据当前无法导入

`EISmeasurements` 的 13 个 Gamry 2E xlsx（每文件 9 sheet）**面板导入全部失败**，报「频率/阻抗含非有限值或频点不足 4 个」。

根因链（diag2.txt / zcurve2.txt 证据）：
1. `spectrum_io` 能解析（n=96），但走的是**无表头「取前三数值列」**启发式；
2. Gamry 的 ZCURVE 数据段表头是 `Pt | Freq | ... | Zreal | Zimag`，启发式抓到 **Pt 序号列（B:0,1,2…55）当频率**，首点为 0 Hz，被 `server.py:298` 的 `f>0` 校验拒绝；
3. 接口文档提到的 `xlsx_sheet` 选表参数在 `server._parse_upload` **未实现**，无法手动指定 sheet；
4. 仓库已有的 `convert_2e.py` 能正确按 Freq/Zreal/Zimag 抽数并过滤 `f<=0`，但其产物目录 `csv_2e/` 只有 README，未生成。

影响：用户真实主数据当前进不了面板。此项超出任务书 T01–T18 范围，修法涉及数据口径，需与你确认。

---

## 五、复现脚本清单（测试副本内，可重复运行）

| 脚本 | 覆盖 | 运行方式 |
| --- | --- | --- |
| tests_review\test_unit.py | T01/T02/T04/T08/T11/T13 | `python -I test_unit.py` → unit_report.txt |
| tests_review\test_bayes.py | T03 | → bayes_report.txt |
| tests_review\test_http.py | T05/T06/T09/T10/T12/T15/T18 | 起 8799 服务 → http_report.txt |
| tests_review\test_http2.py | T07/T16/T14 | 起 8800 服务 → http2_report.txt |
| tests_review\survey_real.py | N01 普查 | → survey.txt |
| tests_review\diag_parse2.py / zcurve*.txt | N01 定位 | → diag2.txt |

---

## 六、整改清单执行状态

第一轮（P0+P1，已完成 8 个 commit）：见「整改结果速览」。每项均按任务书约束：先测试记录、单独 commit、注明测试编号、保留修复前后真实数据拟合结果用于回归。

约束遵守情况：
- 未调整 HN/DRT 数学模型、先验、K 选择阈值、BIC/LOO 规则
- 未全局串行化所有拟合——仅 bmdrt_auto 的内核全局段加专属锁（LS/普通贝叶斯不受影响）
- 未更换框架/数据库
- 真实科研数据的自动处理（去重、mask、单位换算）全部可追溯（notes/stale 标注）

## 七、未修复项（P2 遗留）与剩余风险

| 项 | 状态 | 说明 |
| --- | --- | --- |
| T11 回收站 50 上限 | 未修（P2，用户选择第一轮只做 P0+P1） | 建议：文案改为「保留最近 50 条」或提高上限 |
| T12 同名导入竞态 | 未修 | key 计算仍在 LOCK 外；建议把 stem 冲突判断并入锁内 |
| T13 重复频率 | 未修 | LS 链仍不去重；建议与 bm_real 同口径取平均并写 notes |
| T14 xlsx 资源预算 | 未修 | 建议加解压体积/单元格数上限（实测 50 MB 解压需 496 MB 堆/13 s，尚可承受，非紧急） |
| T15 请求体上限 | 未修 | 建议 `Content-Length > 64 MB` 直接 413；30 MB 实测 0.07 s 拒绝，风险可控 |
| T16 前端 r.name 未转义 | 未修（panel.html:893/1334） | 一行改动（`${r.name}`→`${esc(r.name)}`），下轮随 P2 处理 |
| T17 jobs 无清理 | 未修 | 无正确性风险，仅内存单调增长 |
| T01 遗留 | 「判不出单位」的无标记弧度/近纯阻谱现在会明确拒绝并要求选择单位——若希望面板导入时给下拉选择（而不是 CSV 表头改名），需要前端加一步交互 |

回归对比说明：任务书要求「保留修改前后真实数据拟合结果」——但测试时真实数据受 N01 阻断根本导不进来，`regression_ls.py` 尝试用真实 xlsx 建基线时直接崩（见 survey.txt），因此**修复前无法取到真实数据基线**。修复后真实数据已能走完整链路：首个 2E 文件导入 56 点 → LS 拟合 chosen=V-K1-ZARC、rmse=0.199、Rwp=19.9%，并带「不可引用」采纳门槛告警（单弧拟合多时间常数谱欠拟合属预期判定，非回归异常，见 final_e2e.txt）；合成谱的真值回归显示修复后 LS 结果与解析真值逐位命中（Rs=10/R1=50/Q1=1e-4/n1=0.9，见 t02_fix.txt），相位回归 Zre 偏差从 6.62 Ω 降到 5e-7（t01_fix.txt）。

## 八、测试完成后的交付物清单

1. 本报告（含环境与 commit、T01–T18+N01 结果表、复现脚本位置、每修复的 commit 与原因、回归结果、遗留项）
2. 复现与验证脚本：D:\bmdrt_fit_test\tests_review\（test_unit / test_bayes / test_http / test_http2 / test_res / survey_real / _t01fix / _t02fix / _t03fix / _t04fix / _t08fix / _t0910 / _n01fix / _finale2c 等，均可重复运行）
3. 整改 commit 链：`ff1a557 → 823afc7 → 541fe96 → 5036503 → ae69f54 → 7649d5c → a739144 → 28b645b`（main 分支，基于 1d0a8d3）
