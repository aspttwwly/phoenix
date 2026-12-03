# Phoenix 研发协作看板

当前工作版包含 P0–P4、P5 A1–A5 及震荡策略 EX01–EX03 独立工程接入。DeepSeek 远程调用使用 V4.1 Flash 1017（API 模型 ID：`deepseek-flash`），旧 Pro 请求已禁用。实例显式使用 GPT-6 Sol 设计、复核和验收；原全局模型设置保留。

## 日常只用这个入口

**双击根目录的 `start_phoenix.bat`。**

它现在会自动启动并打开量化任务卡与四客户端派发看板：<http://127.0.0.1:8788/tasks>。默认入口由根目录 `phoenix_board.json` 指定，当前数据在 `.quant_v1`（启用本地任务派发后台）。如果本机 `8788` 端口已经运行同一实例，双击会直接复用并打开浏览器，不会按端口结束其它进程；未启动时会在新窗口拉起服务并自动打开浏览器（保持窗口开启即可，关闭窗口即停止服务）。

原已汇总 EX01、EX02、EX03 的历史统一看板（`.ex03/u`，端口 `8786`）和原空日常区继续完整保留，分别可显式运行 `start_phoenix.bat --data-root .ex03/u --port 8786` 或 `start_phoenix.bat --data-root . --port 8000` 打开。[导入核验记录](docs/verification/history_import.md)。

模型讨论、补丁批准、应用、测试、回测、复核和验收仍按各自按钮触发；打开看板不会替你创建任务或批准补丁。

右上角“动态”旁的 `EN / 中文` 按钮可即时切换整个界面的中英文，并记住选择。导航、标签、说明与表格文字已统一放大；任务原文、输入草稿、模型回复、代码和证据保留原文。已打开的旧页面刷新后生效。[界面验证及效果图](docs/verification/README.md#2026-10-28中英文与字号)。

顶端全局滚动字幕显示任务、下一步、关注和经验短句，切页时保留。图形按各页信息布局分配位置和大小，支持整体及四角局部取景，模式和分类选择也会改变构图；动态开关、系统减少动画和离屏暂停均可减少负载。[字幕与几何验证](docs/verification/README.md#2026-10-28全局字幕与数学几何) · [按页构图与局部取景](docs/verification/README.md#2026-10-28按页面构图与四角局部)。

## P4：运行、恢复和项目接入

日常工作区的 [运行与恢复](http://127.0.0.1:8000/operations) 也可从“研发协作”页面右上角进入。这里可以查看任务累计预算、创建和核验备份、恢复到新目录，并连接已登记的真实研究来源。

本轮 [P4 验收工作区](http://127.0.0.1:8780/operations?task_id=task_b97d56ae3f604903839f4212c40e0147) 单独保存真实项目来源和 15 项历史运行证据，关闭执行后台，不与日常任务混用。服务未启动时，在根目录运行：

```powershell
python -B scripts/launch_phoenix.py --data-root .model_committee_backups/p4_project_adapter_proof --port 8780 --no-workers --no-browser
```

4173 项目当前由原控制器负责执行，Phoenix 只观察和关联已有证据；不会从这里启动、停止或修改其研究。恢复副本初始只读，核验并明确启用后才允许写入；启用不会自动启动后台或重派旧作业。操作流程见 [P4 恢复与接入约定](docs/P4_恢复与接入约定.md)，结果见 [P4 验证记录](docs/verification/P4_20261027.md) 和 [A01–A26 验收矩阵](docs/verification/P4_20261027_acceptance_matrix.md)。

## 想看已经验证完成的 P3 样例

打开独立样例入口：<http://127.0.0.1:8769/tasks?project_id=prj_d44fe126febd4ebd9d5343de28d17ff3&task_id=task_144fcfe85f5146ceb04bdd1a0af0d0fd>。

如果样例服务未启动，在当前文件夹运行 `start_phoenix.bat --demo`。样例和正常工作区分别保存，不合并数据。样例结果是“工程通过、研究结果否定、生产发布未授权”。

## 当前震荡策略 EX03 实例

打开 [EX03 意图与参数版本独立修复任务](http://127.0.0.1:8786/tasks?project_id=prj_c4ee5aae618d4c4aa75070fd2fd78556&task_id=task_312cd086d34b46b1a8bcb046181e3820)。服务未启动时，在根目录运行：

```powershell
.\start_phoenix.bat --data-root .ex03/u --port 8786
```

已承接 EX02 验收版本，修复交易意图与参数包/参数身份/参数内容混用，保留 EX01、EX02 全部回归。当前交付 **63/63 原生检查、独立 Sol 复核、4/4 逐项验收通过**；源文件及历史库由实际只读指纹校验核对。源码七个运行文件仍平铺保存，任务、会话和证据在 `.ex03/u`。中间恢复副本和未通过验收保留，不覆盖原工程或历史结果。[查看完整记录](docs/verification/EX03_20261028.md)。生产特征 CSV 接线、真实公司行动账本及历史策略研究仍需另行处理。

## 震荡策略 EX02 实例

在 [统一看板查看 EX02](http://127.0.0.1:8786/tasks?project_id=prj_07bedc3084534cdea8427aa31f5d6179&task_id=task_de06ac5f3af5401a82cc5c9a337a4f45)。以下原独立入口及启动方式保留供核对：

```powershell
.\start_phoenix.bat --data-root .ex02 --port 8785
```

EX02 继承已验收的 EX01 源码，七个运行文件平铺保存；任务、会话、补丁备份和结果集中在一个短目录 `.ex02`。实施使用独立的 Flash 限额方案，采用低强度思考，单次思考和输出合计最多 32768 tokens；Sol 设计、独立复核和逐项验收分别留痕，各阶段单独触发。[查看验证记录](docs/verification/EX02_20261028.md)。修复范围是按入场因子统一旧仓价格记账单位；真实送转股、分红现金及历史策略研究仍需单独处理。EX03 在上述新的独立副本中承接，EX02 原交付和 EX01 结果保留。

## 震荡策略 EX01 实例

在 [统一看板查看 EX01](http://127.0.0.1:8786/tasks?project_id=prj_22ce649923d04b7684c37756b67adbde&task_id=task_e923f29dbff94d11bc437b2e89f94ced)。以下原独立入口及启动方式保留供核对：

```powershell
start_phoenix.bat --data-root .model_committee_backups/ex01 --port 8784
```

这里只处理“开盘买入误用稍后盘中止盈收入”的 EX01 缺陷。已完成独立副本修复，固定15项检查、独立复核及逐项验收均通过，任务只读归档。[查看验证结果](docs/verification/EX01_20261028.md)。原研究工程、历史结果及 4173 控制器保留；仅修改独立副本 `execute.py` 的 `run_day` 函数体，使用固定合成检查，不运行历史收益回测。其余缺陷仍按原 `ACCEPT.md` 退回状态保留。新任务阶段通过页面各自按钮或单步入口触发，打开页面不派发任务；没有定时续跑。

## P5 A 真实工程试点

打开 [待人工试用的真实工程任务](http://127.0.0.1:8782/tasks?project_id=prj_0cf7bbfb9fb148df9dda0c9d34b77585&task_id=task_9f62840ebdac45049dfb5a8e3e6a88d1)。当前计划待批准、执行作业为零；没有提前开始 A6。服务未启动时，在根目录运行：

```powershell
start_phoenix.bat --pilot
```

该试点只加固真实研究工程模块的证据清单路径校验，使用独立副本、原 7 项工程测试和 23 项固定规范检查；研究回测不适用。先核对并批准页面中的计划，再分别准备副本、请求提议、批准补丁、应用、检查、复核与验收。参考补丁仅用于开发准备验收，没有导入试用任务。原 4173 项目仍由原控制器负责执行。

见 [试点操作与边界](docs/P5A_真实工程试点约定.md)、[A1–A5 验证记录](docs/verification/P5A_20261027.md)。其余 P5 扩展仍待选择。

## 文件夹里哪些东西需要保留

| 位置 | 用途 |
| --- | --- |
| `start_phoenix.bat`、`使用说明.txt` | 日常启动和简明说明 |
| `phoenix_board.json` | 默认打开当前看板的数据目录和端口（当前为 `.quant_v1` / `8788`）；不包含模型或执行权限 |
| `.quant_v1/` | 量化任务卡与四客户端派发独立工作区、隔离测试库和验收回执；当前 `start_phoenix.bat` 默认入口 |
| `.hm/` | 本轮导入前的三份完整备份、合并凭据、逐行核验及合并后备份，不能当缓存删除 |
| `collaboration/`、`runners/`、`providers/`、`web/` | 当前协作、模型调用和网页界面代码 |
| 根目录的 Python 文件、`gui/`、`assets/` | 当前后端、桌面备用功能及其依赖；保留现有路径 |
| `committee_config.json`、`autopilot_config.json` | 本机模型与工作设置 |
| `deepseek_api_key.txt` | 本机凭据，不公开、不删除 |
| `collaboration_data/` | 正常工作区的任务、会话、证据和模型权限核验 |
| `.model_committee_backups/p3_preview/` | 独立 P3 样例的实际数据，包含恢复备份；不是可以随手删的缓存 |
| `.model_committee_backups/p4_project_adapter_proof/`、`p4_verification/`、`p4_backup_restore/`、`p4_restored_demo/`、`r/` | P4 独立验收、备份与恢复演练；保留原目录关系 |
| `.model_committee_backups/p5_preview/`、`p5_verification/` | P5 独立试用数据与准备验收证据，不能当缓存删除 |
| `.model_committee_backups/ex01/`、`ex01_verification/` | 当前 EX01 任务、独立副本、真实模型会话、补丁与验收证据；不能当缓存删除 |
| `.ex02/`、`fixtures/ex02/` | EX02 独立任务与结果、平铺固定来源和检查；不能当缓存删除 |
| `.ex03/`、`fixtures/ex03/`、`.b3/`、`.b4/`、`.b5/` | EX03 当前副本、保留的恢复过程、固定来源和一致性备份；当前只使用 `.ex03/u` |
| `fixtures/mr_ex01_v1/` | EX01 固定真实源码、来源指纹与不可修改的合成检查器 |
| `fixtures/research_integrity_pilot_v1/` | 固定真实工程代码副本、来源与不可修改的检查器 |
| `docs/verification/` | P0–P5 A、界面和 Flash 的正式验证记录 |
| `fixtures/`、`tests/`、`scripts/` | 固定测试样例、回归检查和维护工具 |

根目录的程序文件仍由当前功能或测试使用。使用看板时无需逐个运行它们。

## 已整理的历史内容

独立策略样例、旧截图、早期阶段工具、旧版本文档、重复的中间导出和冷备份已按清单归档。缓存也一并清理。归档保留原路径和校验信息，方便恢复；不会重建此前已经删除的数据。

[查看本次归档及恢复说明](.model_committee_backups/cleanup_20261027_185001/README.txt)。当前 v2.9.8 / v2.9.9 的引擎发布资料、P0–P3 正式证据和最终导出继续保留原位；版本沿革见 [VERSION_LOG.md](VERSION_LOG.md)。

## 开发与维护

- 启动前只检查环境：`start_phoenix.bat --check`。
- 桌面界面备用入口：`start_phoenix.bat --desktop`。
- 当前离线回归工具：`python -B scripts/p0_run_verification.py --label local --allow-owned-fixtures --output .model_committee_backups/local_verification`。
- 前端构建：进入 `web/frontend`，运行 `npm run build`。
- 协作规则：[P3 工程闭环约定](docs/P3_工程闭环约定.md)。
- 恢复与真实项目接入：[P4 约定](docs/P4_恢复与接入约定.md)；指定工程试点：[P5 A 约定](docs/P5A_真实工程试点约定.md)。
- 实例前收尾与当前限制：[夜间试用准备记录](docs/verification/Phoenix_夜间试用准备_20261027.md)。
- 历史引擎设计和发布流程：[AUTONOMOUS_PROTOCOL.md](AUTONOMOUS_PROTOCOL.md)、[ROADMAP.md](ROADMAP.md)。

源码和所有工作数据均保存在当前 `D:\AI_APP\model_committee_v291` 文件夹内。不要移动正在使用的工作数据目录或把它们当作历史副本删除。
