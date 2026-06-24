# Code Change List

- 新增 `left_strategy_core.py`: 研究/执行共享特征与参考持仓状态机。
- 新增 `state_machine.py`: 五针状态机、平滑、阈值校准与状态历史工具。
- 新增 `cross_section_module.py`: 横截面机会集、行业广度与拥挤度监控。
- 重写 `permission_layer_left.py`: 改为状态机兼容包装层。
- 更新 `permission_layer_left.json`: 补 AQI、权重、控制参数、平滑与校准配置。
- 更新 `02 daily_execution v.7.py`: 接入共享核心、全池扫描、状态快照与切换日志、评分元数据补齐。
- 更新 `04 permission_history_tools_left.py`: 历史回放支持配置切换，便于消融。
- 更新测试: `tests/test_daily_execution_v7_regression.py`、`tests/test_optimizer_state_machine.py`。
- 新增测试: `tests/test_left_state_machine.py`。
- 新增研究脚本 `05 left_strategy_reports.py` 生成本轮报告。