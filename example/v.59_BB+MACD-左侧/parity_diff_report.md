# Parity Diff Report

已完成研究层到执行层的一致性补齐，并把执行层接到共享核心口径。

已核对并纳入执行层的关键约束:
- recent_touch
- forbid
- dd_pct_disable_addon
- fast_days
- max_hold_days
- addon_allowed / add_used
- 组合级交易许可接口预留

验证结果:
- `python -m pytest tests/test_daily_execution_v7_regression.py -q` 通过。
- `python -m pytest tests/test_optimizer_state_machine.py tests/test_left_state_machine.py -q` 通过。
- 新增共享模块 `left_strategy_core.py`，执行层特征与参考持仓状态机改为复用共享实现。

风险说明:
- 未改动 alpha 定义，仅补执行约束、许可状态机与监控输出。
- 所有新增状态切换均落到 `state_machine_latest.json / state_machine_history.jsonl / state_switch_log.csv`。