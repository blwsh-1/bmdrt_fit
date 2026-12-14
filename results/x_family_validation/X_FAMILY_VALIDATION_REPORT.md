# X 族正式注册与端到端验证报告
本报告只汇总已实际运行的结果；合成谱恢复不等于真实机理成立。
## 1. 总览
- 注册/结构测试：56/56 通过
- 合成谱行数：144（clean / noise1pct / overlap / boundary 全覆盖 36 模型）
- V/X 同观测竞争对数：72；X 按 RWP 更低 47、按 BIC 更低 47（**不据此宣布 X 胜出**）
- 真实谱：8 条；VX 决策选中 X 的次数 7；V 零回归差异 0
- 端到端：10/10 通过

## 2. 36 模型状态清单
| 模型 | 未通过 | 可辨识性告警 | 待验证 |
|---|---|---|---|
| X-PALL-K1-ZARC-W | - | - | - |
| X-PALL-K1-ZARC-Wo | 无噪声恢复残差偏大 | clean:标准误>50%(Rw1) | - |
| X-PALL-K1-ZARC-Ws | - | noise1pct:标准误>50%(R1) | - |
| X-PALL-K2-ZARC-W | - | noise1pct:标准误>50%(Q1,R2,Q2) | - |
| X-PALL-K2-ZARC-Wo | - | clean:标准误>50%(Rw1);noise1pct:标准误>50%(Rw1) | - |
| X-PALL-K2-ZARC-Ws | - | clean:标准误>50%(Rws1);noise1pct:标准误>50%(R1,Rws1,R2) | - |
| X-PALL-K3-ZARC-W | - | clean:标准误>50%(R3,Q3);noise1pct:标准误>50%(Q1,R2,Q2) | - |
| X-PALL-K3-ZARC-Wo | - | noise1pct:标准误>50%(R2,Q2,R3) | - |
| X-PALL-K3-ZARC-Ws | - | clean:标准误>50%(R3,Q3);noise1pct:标准误>50%(Q1,n1,Rws1) | - |
| X-PALL-K4-ZARC-W | - | clean:标准误>50%(R2);noise1pct:标准误>50%(Q1,R2,Q2) | - |
| X-PALL-K4-ZARC-Wo | - | clean:标准误>50%(R1,Q1,Rw1);noise1pct:标准误>50%(Rs,Rw1,R2) | - |
| X-PALL-K4-ZARC-Ws | - | noise1pct:标准误>50%(Q1,Rws1,R2);noise1pct:多起点簇≥2 | boundary参数相对误差>10× |
| X-QSER-K1-ZARC-W | - | - | - |
| X-QSER-K1-ZARC-Wo | - | clean:标准误>50%(Rw1) | boundary参数相对误差>10× |
| X-QSER-K1-ZARC-Ws | - | - | boundary参数相对误差>10× |
| X-QSER-K2-ZARC-W | - | - | - |
| X-QSER-K2-ZARC-Wo | - | noise1pct:标准误>50%(R1,Q1) | boundary参数相对误差>10× |
| X-QSER-K2-ZARC-Ws | - | noise1pct:多起点簇≥2 | - |
| X-QSER-K3-ZARC-W | - | clean:标准误>50%(R3,Q3,n3);clean:多起点簇≥2;noise1pct:标准误>50%(R1,Q1,n1) | - |
| X-QSER-K3-ZARC-Wo | - | noise1pct:标准误>50%(R1,Rw1,R2) | - |
| X-QSER-K3-ZARC-Ws | - | noise1pct:标准误>50%(R1,Q1,Rws1) | overlap参数相对误差>10× |
| X-QSER-K4-ZARC-W | - | noise1pct:标准误>50%(R1,Q1,n1) | - |
| X-QSER-K4-ZARC-Wo | - | noise1pct:标准误>50%(R1,Rw1,R2) | - |
| X-QSER-K4-ZARC-Ws | - | noise1pct:标准误>50%(n1,Rws1,R2) | overlap参数相对误差>10× |
| X-RSER-K1-ZARC-W | - | - | - |
| X-RSER-K1-ZARC-Wo | - | - | - |
| X-RSER-K1-ZARC-Ws | - | - | - |
| X-RSER-K2-ZARC-W | - | noise1pct:标准误>50%(R2) | - |
| X-RSER-K2-ZARC-Wo | - | noise1pct:标准误>50%(Rs,R1,Rw1) | - |
| X-RSER-K2-ZARC-Ws | - | noise1pct:标准误>50%(R2,Q2) | - |
| X-RSER-K3-ZARC-W | - | clean:标准误>50%(R2,Q2);noise1pct:标准误>50%(R1,Q1,n1);noise1pct:多起点簇≥2 | - |
| X-RSER-K3-ZARC-Wo | - | clean:标准误>50%(R1,Rw1,R3);noise1pct:标准误>50%(R2,R3) | boundary参数相对误差>10× |
| X-RSER-K3-ZARC-Ws | - | noise1pct:标准误>50%(R1,Rws1,Q1) | - |
| X-RSER-K4-ZARC-W | - | noise1pct:标准误>50%(Rs,R1,n1) | - |
| X-RSER-K4-ZARC-Wo | - | noise1pct:标准误>50%(R1,R2,Q2) | - |
| X-RSER-K4-ZARC-Ws | - | noise1pct:标准误>50%(R1,Rws1,Q1) | - |

判定口径：clean RWP_w>1% 或 1% 噪声 RWP_w>5% 为未通过；标准误>50%、多起点簇≥2 或贴边≥半数为可辨识性告警；overlap/boundary 挑战残差>5% 或单参数误差>10× 为待验证。这些标记只用于诚实列出局限，不修改任何冻结阈值。
