# 清理候选审计

更新日期: 2026-04-05
审计目录: `C:\Users\roywa\Desktop\股票量化应用\2026\20260329\v.59_BB+MACD-左侧`

## 1. 判定基准

本次按两个主链判断:

- 日常运行链: `02 daily_execution v.7.py`
- 策略寻优链: `寻优专用\bb_macd_atr_GPU_v.19_float32.py`、`寻优专用\multi_round_runner_v59_left.py`、`寻优专用\weighted_multi_objective_scoring_v59_left.py`

关键引用依据:

- `02 daily_execution v.7.py` 直接读取/写入:
  - `permission_layer_left.json`
  - `state_machine_history.jsonl`
  - `state_machine_latest.json`
  - `state_switch_log.csv`
  - `PRODUCTION_PARAMS_ACCU.json`
  - `PRODUCTION_PARAMS_REVIEW_ACCU.xlsx` / `PRODUCTION_PARAMS_REVIEW.xlsx`
  - `positions.json`
  - `左侧策略超跌反弹交易记录.xlsx`
  - `trades_history_archive.csv`
  - `人工实际持仓.csv/xlsx`
  - `Strategy_Data\*.xlsx`
- `寻优专用\bb_macd_atr_GPU_v.19_float32.py` 直接读取/生成:
  - 根目录 `*.xlsx`
  - 根目录 `*.feather`
  - `PRODUCTION_PARAMS.json`
  - `PRODUCTION_PARAMS_REVIEW.xlsx`
  - `本次寻优结果_*.xlsx`
- `寻优专用\weighted_multi_objective_scoring_v59_left.py` 直接读取:
  - `roundX\PRODUCTION_PARAMS_REVIEW.xlsx`
  - `roundX\PRODUCTION_PARAMS.json`
  - 并生成 `PRODUCTION_PARAMS_MULTI_ROUND.*`、`左侧多轮寻优_*.csv`

## 2. 可直接删除

这些文件/目录当前不参与日常运行，也不参与当前寻优主链。

### 2.1 缓存与临时目录

- `__pycache__\`
- `寻优专用\__pycache__\`
- `tests\__pycache__\`
- `.pytest_cache\`
- `.replay_tmp\`
- `tests\._tmp_check\`
- `tests\._tmp_check2\`

### 2.2 明显副本与备份

- `运行前备份\`
- `Strategy_Data - 副本\`
- `寻优专用\.multi_round_stash\`

目录体积参考:

- `运行前备份\` 约 6.92 MB
- `Strategy_Data - 副本\` 约 3.44 MB
- `.replay_tmp\` 约 1.73 MB

### 2.3 报告与研究输出

这些都是 `05 left_strategy_reports.py` 或研究比对生成物，不是运行/寻优输入。

- `ablation_report.md`
- `ablation_summary.csv`
- `calibration_indicator_table.csv`
- `calibration_report.md`
- `cross_section_daily.csv`
- `cross_section_report.md`
- `tier_monitor_report.md`
- `tier_monitor_summary.csv`
- `code_change_list.md`
- `parity_diff_report.md`
- `permission_compare_left_summary_*.csv`
- `permission_compare_left_summary_*.xlsx`

### 2.4 纯文档资料

这些不参与脚本执行。

- `HANDOFF_20260405_left_strategy.md`
- `文件参与度审计_20260315.md`
- `版本说明.xlsx`
- `左侧寻优脚本重构记录 20260316.docx`
- `左侧寻优脚本重构记录 20260403.docx`
- `寻优专用\寻优参数调整.txt`

### 2.5 多轮评分输出文件

这些是多轮评分结果，不是评分输入，可以随时重生成。

- `寻优专用\左侧多轮寻优_加权综合评分表.csv`
- `寻优专用\左侧多轮寻优_最终详细报告.csv`
- `寻优专用\PRODUCTION_PARAMS_MULTI_ROUND.json`
- `寻优专用\PRODUCTION_PARAMS_MULTI_ROUND_REVIEW.xlsx`

## 3. 建议先归档再删

这些文件不属于“日常运行”或“策略寻优主链”的必需输入，但它们属于修复、回放、验证工具。删掉不会影响你今天跑 `02` 或 `寻优专用` 主寻优脚本，但会削弱排错和复盘能力。

- `03 replay_month_fix.py`
  - 月度区间重放修复工具
  - 会生成并使用 `.replay_tmp\`
- `04 permission_history_tools_left.py`
  - 历史回放与许可配置切换工具
- `05 left_strategy_reports.py`
  - 消融/校准/横截面/分层报告生成工具
- `tests\`
  - 不参与运行与寻优
  - 但用于回归验证，建议最后再删

## 4. 当前仍参与日常运行，不建议删

下面这些属于 `02 daily_execution v.7.py` 的现行运行链。

### 4.1 代码与配置

- `02 daily_execution v.7.py`
- `left_strategy_core.py`
- `cross_section_module.py`
- `state_machine.py`
- `permission_layer_left.py`
- `permission_layer_left.json`

### 4.2 运行输入/状态/输出

- `PRODUCTION_PARAMS_ACCU.json`
- `PRODUCTION_PARAMS_REVIEW_ACCU.xlsx`
- `positions.json`
- `trades_history_archive.csv`
- `左侧策略超跌反弹交易记录.xlsx`
- `人工实际持仓.csv`
- `Strategy_Data\`
- `state_machine_history.jsonl`
- `state_machine_latest.json`
- `state_switch_log.csv`

说明:

- `PRODUCTION_PARAMS_REVIEW_ACCU.xlsx` 虽然不是绝对硬依赖，但 `02` 会主动读取它补充分层指标，建议保留。
- `state_machine_*` 和 `state_switch_log.csv` 虽然是产物，但下一次运行会继续读取历史状态，不建议按普通报告删掉。

## 5. 当前仍参与策略寻优，不建议删

下面这些属于 `寻优专用` 的现行寻优链。

### 5.1 寻优脚本

- `寻优专用\bb_macd_atr_GPU_v.19_float32.py`
- `寻优专用\multi_round_runner_v59_left.py`
- `寻优专用\weighted_multi_objective_scoring_v59_left.py`

### 5.2 寻优输入与当前正式产物

- `寻优专用\PRODUCTION_PARAMS.json`
- `寻优专用\PRODUCTION_PARAMS_REVIEW.xlsx`
- `寻优专用\PRODUCTION_PARAMS_REVIEW_ACCU.xlsx`
- `寻优专用\A_创_科\`
- `寻优专用\*.xlsx`
- `寻优专用\*.feather`
- `寻优专用\*.feather.meta.json`

### 5.3 多轮评分输入

这些目录会被 `weighted_multi_objective_scoring_v59_left.py` 读取，属于评分输入而不是废文件。

- `寻优专用\round15\`
- `寻优专用\round16\`
- `寻优专用\round17\`
- `寻优专用\round18\`
- `寻优专用\round19\`
- `寻优专用\round20\`
- `寻优专用\round21\`
- `寻优专用\round22\`

如果你明确不再做多轮评分复现，可以先整包归档这些 `roundX\` 目录，再删除。

## 6. 推荐清理顺序

### 第一批: 安全清理

- `__pycache__\`
- `寻优专用\__pycache__\`
- `tests\__pycache__\`
- `.pytest_cache\`
- `.replay_tmp\`
- `tests\._tmp_check\`
- `tests\._tmp_check2\`
- `运行前备份\`
- `Strategy_Data - 副本\`
- 顶层报告文件
- 顶层文档文件
- `寻优专用\.multi_round_stash\`
- `寻优专用\PRODUCTION_PARAMS_MULTI_ROUND.*`
- `寻优专用\左侧多轮寻优_*.csv`

### 第二批: 视你是否还要验证

- `03 replay_month_fix.py`
- `04 permission_history_tools_left.py`
- `05 left_strategy_reports.py`
- `tests\`

### 第三批: 仅在明确不再复现多轮寻优时

- `寻优专用\round15\` 到 `寻优专用\round22\`

## 7. 当前结论

如果你的目标是“保留日常运行 + 保留当前寻优能力”，可以先删掉第 2 节全部内容。

如果你的目标是“只保留日常运行，不再做研究和寻优”，则在第 2 节基础上，还可以继续处理第 3 节与第 5 节中的寻优链文件，但这已经属于第二阶段收缩，不建议和第一批混删。
