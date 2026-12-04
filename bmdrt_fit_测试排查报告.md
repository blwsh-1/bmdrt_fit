# bmdrt_fit 代码审核测试排查报告

> 面向代码维护人员｜测试记录 + P0/P1/P2 整改已完成（2026-12-04）｜遗留仅 T01 前端单位下拉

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
| 5e2f3bd | T11 回收站上限 | 上限提为常量 + trash_dropped 计数；文案按实际条数分两种说法 | 60 条清空→撤销 restored=50，最早 10 条明确告知已丢弃 |
| de8eebd | T12 同名导入竞态 | 查重/命名/写入合并成一次原子操作 | 撑开锁窗口：修复前 1 条、修复后 2 条；HTTP 16 并发 16 个不同 id |
| 1935a9e | T13 重复频率 | 导入/快照/恢复三处按 bm_real 同口径取平均并写 notes；fit_engine 兜底报错 | 8 点 2 组重复 → n=5 且 notes 可见；LS 拟合正常 |
| 4e5ee36 | T14 xlsx 资源预算 | 解析前只读 zip 目录查预算，超限直接拒 | 声明 300 MB 炸弹 0.010 s 拒绝、内存 +0.0 MB |
| 74c8ef9 | T15 请求体上限 | 超 64 MB 在读 body 前 413 | 65/200 MB 只发头 → 413（0.022/0.015 s） |
| 4249314 | T16 前端转义 | 结果行/样式下拉用户字段全部 esc；合并重复的 esc 定义 | 模板实测输出 `&lt;img`，无可执行标签 |
| f9c536f | T17 任务历史 | 新建任务时清理已结束任务，保留 200 条，运行中不动 | 260+2 → 202 条，live/queued 保留 |
| 2bbd8cc | N02 新发现 | 状态保存的临时文件按 uuid 唯一命名 + 重试 | 20 线程并发保存：修复前 3/20 成功 → 20/20 |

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
| T11 | 回收站容量/撤销 | P2 | 已修复并回归通过（5e2f3bd）| unit_report.txt（T11）；server.py:164-169，panel.html:1555/1762 |
| T12 | 并发同名导入 | P2 | 已修复并回归通过（de8eebd）| http_report.txt（T12）；server.py:310-311 |
| T13 | 重复频率输入 | P2 | 已修复并回归通过（1935a9e）| unit_report.txt（T13）；spectrum_io 无检测，fit_engine.py:1202 |
| T14 | 异常 XLSX 资源保护 | P2 | 已修复并回归通过（4e5ee36）| http2_report.txt（T14）；spectrum_io.py:177-202/216-236 |
| T15 | HTTP 请求体超限 | P2 | 已修复并回归通过（74c8ef9）| http_report.txt（T15）；server.py:2426-2427 |
| T16 | 动态 HTML 特殊字符 | P2 | 已修复并回归通过（4249314）| http2_report.txt（T16）；panel.html:1334/893 vs 1301/2070 |
| T17 | 任务历史记录管理 | P2 | 已修复并回归通过（f9c536f）| res_report.txt（T17）；server.py 全文无 jobs 清理 |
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

第一轮（P0+P1，8 个 commit）与第二轮（P2，7 个 commit + 1 个新发现 N02）：见「整改结果速览」。每项均按任务书约束：先测试记录、单独 commit、注明测试编号、保留修复前后真实数据拟合结果用于回归。

约束遵守情况：
- 未调整 HN/DRT 数学模型、先验、K 选择阈值、BIC/LOO 规则
- 未全局串行化所有拟合——仅 bmdrt_auto 的内核全局段加专属锁（LS/普通贝叶斯不受影响）
- 未更换框架/数据库
- 真实科研数据的自动处理（去重、mask、单位换算）全部可追溯（notes/stale 标注）

## 七、P2 整改结果与剩余风险

| 项 | 状态 | 做法 | 证据 |
| --- | --- | --- | --- |
| T11 回收站 50 上限 | 已修（5e2f3bd） | 上限提为 `TRASH_MAX` 常量；每挤掉一条累加 `trash_dropped`（随 state.json 持久化）；`/api/clear`、`/api/restore` 返回真实条数。前端未超限时说「可一次放回全部 N 条」，超限时明说「只能放回最近 50 条，更早的 N 条已丢弃」 | t11_report.txt：60 条 → removed=60/trash_n=50/trash_dropped=10 → restored=50 |
| T12 同名导入竞态 | 已修（de8eebd） | 去重判定、stem 冲突命名（`while` 追加后缀）、写入合并进同一把 LOCK；纯计算移到锁外 | t12_report.txt：撑开锁窗口后修复前 1 条/两个同 id，修复后 2 条/两个 id；HTTP 16 并发 → 16 个不同 id、16 个 hash |
| T13 重复频率 | 已修（1935a9e） | 新增 `spectrum_io.merge_duplicate_freq`（保持首次出现顺序、组内 mean，返回 index_map）；导入、快照载入（含 mask 重映射）、启动恢复三处调用并写 notes；`fit_engine._apply_mask` 兜底，若仍有重复点直接报错 | t13_report.txt + t13_before_after.txt：8 点 2 组 → 修复前 n=8 无提示，修复后 n=5 且 notes 可见；LS 拟合 done |
| T14 xlsx 资源预算 | 已修（4e5ee36） | 新增 `xlsx_budget()`：只读 zip 中央目录、不解压，检查压缩体积 ≤64 MB、解压合计 ≤256 MB、sheet XML ≤96 MB、表数 ≤64，超限抛可读错误 | t14_report.txt：300 MB 炸弹 0.010 s 拒绝、内存 +0.0 MB；70 表被拒；正常表照常解析 |
| T15 请求体上限 | 已修（74c8ef9） | `do_POST` 先校验 `Content-Length`，>64 MB 直接 413 + `Connection: close`，body 不读；非法/负数 400 | t15_report.txt：65/200 MB 只发头 → 413（0.022/0.015 s），之后 health 200 |
| T16 前端未转义 | 已修（4249314） | 结果行的 id/name/reason/chosen/数值、样式下拉 option、谱表删除按钮 data-id、候选表 worst_se 全部走 `esc()`；删除重复且更弱的 esc 定义（原有两份，靠函数提升覆盖） | t16_report.txt：node 跑文件里真实模板，修复前输出可执行 `<img src=x onerror=...>`，修复后 `&lt;img`；`node --check` 通过 |
| T17 jobs 无清理 | 已修（f9c536f） | 新建任务时 `_prune_jobs()`：只保留最近 200 条已结束任务，`queued/running` 一律不动 | t17_report.txt：260+2 → 202 条，old000–old059 丢弃、live/queued 保留 |
| **N02**（P2 过程中发现） | 已修（2bbd8cc） | `_save_state` 临时文件固定叫 `state.tmp`，并发保存互相抢 → PermissionError/WinError 32，经 T08 的透出变成「状态保存失败」假告警。改为 uuid 唯一命名 + `os.replace` 失败重试 5 次 | n02_report.txt：20 线程并发，修复前 3/20 成功 → 修复后 20/20，无残留 tmp |
| T01 遗留（前端单位下拉） | 未做（需交互设计） | 「判不出单位」时已明确拒绝并要求指定单位（可改表头或传 `phase_unit`）。若要在导入面板加「度/弧度」下拉，需要新增一步交互，未纳入本轮 | — |

**回归**：P2 全部改动后跑真实数据冒烟（`tests_review/p2_smoke.txt`）——
`2EMC1-1 EIS data.xlsx` 导入 56 点 → LS 拟合 done、chosen=V-K1-ZARC →
导出 xlsx 8.6 KB → 会话快照保存成功。T13 的合并只影响"含重复频率的文件"，
本组真实数据无重复点，结果与修复前一致。

**剩余风险**：
1. 快照载入仍不做 `_safe_name` 白名单校验（T16 只在渲染侧转义）。若要把非法文件名挡在入库前，应在 `_snap_check_spectra` 里加 ID 字符集校验，属于行为变更，需确认。
2. 回收站上限 50 是内存与可撤销范围的折中；如需更大范围，改 `TRASH_MAX` 即可，但 state.json 会同步变大。
3. `_code_mtime()`/`_is_stale()` 依赖扫 `.py` 文件，打包成 exe 后会失效（见 docs/PACKAGING_PLAN.md §2），不影响源码运行。

## 八、测试完成后的交付物清单

1. 本报告（含环境与 commit、T01–T18+N01 结果表、复现脚本位置、每修复的 commit 与原因、回归结果、遗留项）
2. 复现与验证脚本：D:\bmdrt_fit_test\tests_review\（test_unit / test_bayes / test_http / test_http2 / test_res / survey_real / _t01fix / _t02fix / _t03fix / _t04fix / _t08fix / _t0910 / _n01fix / _finale2c 等，均可重复运行）
3. 整改 commit 链：`ff1a557 → 823afc7 → 541fe96 → 5036503 → ae69f54 → 7649d5c → a739144 → 28b645b`（第一轮 P0/P1），
   `74c8ef9 → de8eebd → f9c536f → 5e2f3bd → 2bbd8cc → 1935a9e → 4e5ee36 → 4249314`（第二轮 P2 + N02），main 分支
