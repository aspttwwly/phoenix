# P5 A 真实工程试点约定

日期：2026-10-27。A1–A5 准备验收已完成，A6 由用户后续逐阶段操作。本轮没有启用其余 P5 扩展。

## 试点范围

试点需求为加固真实研究工程模块 `relative_hashes()` 的证据清单路径校验：保留合法 Windows 与 POSIX 相对路径，拒绝绝对、驱动器、UNC、向上穿越、空路径、歧义和重复路径及非法输入类型，并保持输入不被修改。

真实来源为 `D:\00_quant_test\01_Stock\02_Inverse_Designed_Oscillation` 的 `osc_optimizer/scripts/research_evidence_integrity.py` 及配套工程测试。只捕获这两份代码和固定检查资料，保存在当前项目 `fixtures/research_integrity_pilot_v1`，来源哈希固定于 `collaboration/pilot_registry.py`。不复制凭据、行情或研究结果，不执行原模块会审计研究数据并写 LATEST 的主入口。

唯一可改文件为 `osc_optimizer/scripts/research_evidence_integrity.py`，且仅允许 `relative_hashes()` 的纯数据校验函数体变化。其余 AST、函数签名、导入、测试、运行器、配置和来源记录保持固定；不支持任意 Python 改码。修改仍由服务在准确补丁获得人工批准后应用，代理直接写模式关闭。

这是纯工程任务，研究与回测均为“不适用”。固定命令 `research_integrity_checks_v1` 执行原 7 项工程测试与 23 项独立规范检查，共 30 项；不能删除失败检查、改检查器或把缺失证据当通过。它不构成策略收益或真实研究的新验证。

## 进入试用

打开 [试点任务](http://127.0.0.1:8782/tasks?project_id=prj_0cf7bbfb9fb148df9dda0c9d34b77585&task_id=task_9f62840ebdac45049dfb5a8e3e6a88d1)。数据独立保存在 `.model_committee_backups/p5_preview`；日常入口仍为 `start_phoenix.bat` 与 8000。

试用服务未运行时，在项目根目录执行：

```powershell
start_phoenix.bat --pilot
```

试点目标已通过显式准备命令登记并批准；任务计划保持待批准，当前没有工作区、模型会话或执行作业。先核对页面下方“计划版本与审批”，再按顺序操作：

1. 明确批准计划，然后单独点击“准备真实项目独立副本”。批准计划不会自动创建副本。
2. 单独请求模型提议或登记人工补丁。核对实际补丁，再单独批准和应用；应用不会自动检查。
3. 单独运行当前交付检查。原基线有新规范缺口，显示失败是正常的真实结果。每次修改建立新交付，旧验证随之过期。
4. 检查通过后分别请求独立复核、处理问题、返工重测及逐项验收。模型调用成功、人工状态或文本自述均不能代替实际匹配的结果证据。

开发用 `reference.patch` 仅用于 A5 验证，不在受管文件清单中，也没有导入或应用到试用任务。A6 不会沿用准备测试里的角色报告；需要用户真实调用和操作生成自己的证据。

## 独立执行与恢复

副本和执行输出均位于当前 D 盘项目。Windows 使用官方临时 AppContainer 身份、零 capabilities 和实际原生身份核验；工作区只读，独立输出可写。固定运行器在启动前绑定持久作业与进程身份，受管整树用于取消、超时及父进程退出处理。清理身份属于 Windows 临时运行设施，项目 runtime、TEMP、源码、日志、journal 和证据均保存在当前项目内。

仅使用未经变换的本机 Python runtime 副本，记录完整文件指纹；恢复副本通过字节核验后重新建立其执行读权限，不依赖备份带回 ACL。检测到链接、硬链接、runtime 篡改或原生能力不可用时关闭执行，不能退回普通用户进程运行。

任务继续使用 P4 的累计次数和时间预算、写租约及未知结果核查。批准变化会中断旧受管动作，保留日志；未知结果不自动重派。Windows AppContainer 临时身份正常结束后由系统 API 删除；停止未确认时保留身份和 `collaboration_data/pilot_isolation_journal`，核实原执行者及子进程退出后才能明确维护清理。维护接口为 `PilotIsolation.inspect_profile()` 与 `cleanup_owned_profile(..., reason=...)`，不清理其他身份。

长路径备份使用 Windows 扩展文件 I/O，数据库和清单仍保留可重定位的逻辑路径。恢复仍先只读核验，再单独启用；启用不自动派发作业。原 4173 作业保持 `legacy_4173` 所有权，试点副本为 Phoenix 独占的新工程实例，不接管原作业，不写回原源码。

本轮实际证明与适用边界见 [A1–A5 验证记录](verification/P5A_20261027.md)。
