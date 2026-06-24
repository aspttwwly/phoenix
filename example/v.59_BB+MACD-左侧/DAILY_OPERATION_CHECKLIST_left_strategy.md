# 左侧策略日常运行检查清单

更新日期: 2026-04-06
适用目录: `C:\Users\roywa\Desktop\股票量化应用\2026\20260329\v.59_BB+MACD-左侧`

## 1. 当前策略认知

当前版本更适合:

- 趋势向上或趋势修复阶段
- 左侧超跌后出现可持续反弹的环境
- 个股分化中仍存在清晰主线的环境

当前版本暂不擅长:

- 高频来回震荡
- 反弹持续性差、假突破多的环境
- 开仓后短期反复拉回、难形成持续 follow-through 的环境

结论:

- 在辅助信号还未完全成熟前，震荡市仍是当前策略的主要不利环境。
- 现有五针状态机和横截面模块可以帮助“少做错”，但还不能彻底把震荡市损伤压平。
- 所以现阶段目标应是“稳定运行 + 累积真实样本 + 记录环境变化”，而不是过早追求绝对收益结论。

## 2. 每次运行前检查

### 2.1 数据完整性

- 确认 `TDX` 行情已更新到最近交易日。
- 确认 [人工实际持仓.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/人工实际持仓.csv) 已更新。
- 确认 [industry_map.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/industry_map.csv) 未被误删。
- 确认 [PRODUCTION_PARAMS_ACCU.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/PRODUCTION_PARAMS_ACCU.json) 存在。

### 2.2 关键文件存在

- [02 daily_execution v.7.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/02%20daily_execution%20v.7.py)
- [left_strategy_core.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/left_strategy_core.py)
- [state_machine.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine.py)
- [cross_section_module.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/cross_section_module.py)
- [permission_layer_left.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/permission_layer_left.py)
- [permission_layer_left.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/permission_layer_left.json)

### 2.3 基线验证

- 运行: `python -m pytest tests -q`
- 若测试未过，不做正式日常执行。

## 3. 正式运行命令

推荐口径:

- `python "02 daily_execution v.7.py" --run-date YYYY-MM-DD --param-pool-mode monthly_cycle`

说明:

- `monthly_cycle` 是当前正式运行口径。
- 如果脚本未指定 `run-date`，要额外确认它推断的执行日是否跨节假日正确。

## 4. 每次运行后必须检查的 5 项

### 4.1 指令结果

查看 [左侧策略超跌反弹交易记录.xlsx](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/左侧策略超跌反弹交易记录.xlsx) 的 `每日指令` sheet:

- 最新报告日是否正确
- 是否出现异常空白行
- 是否出现不符合预期的 `BUY_OPEN / BUY_ADD / SELL_CLOSE`
- 若无指令，是否与组合状态一致

### 4.2 持仓状态

查看 [左侧策略超跌反弹交易记录.xlsx](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/左侧策略超跌反弹交易记录.xlsx) 的 `持仓记录` sheet:

- 持仓数量是否与真实持仓一致
- 浮盈估和持仓天数是否明显异常
- 是否有应在持仓中的股票被错误移除

### 4.3 内部状态真相

查看 [positions.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/positions.json):

- 当前持仓只数
- `entry_date`
- `stage`
- `pending_action`
- 是否有不合理的状态跳变

### 4.4 组合许可状态

查看 [state_machine_latest.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine_latest.json):

- `global.final_state`
- `global.pointer_signal`
- `global.comment`
- `global.cross_section`

重点问 2 个问题:

- 当前为什么是 `normal / selective / wait`
- 这个状态是否符合当下盘面体感

### 4.5 状态切换日志

查看 [state_switch_log.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_switch_log.csv):

- 当天是否发生组合状态切换
- 切换原因是否能被解释
- 是否出现频繁来回切换

## 5. 震荡市专项观察

如果盘面明显进入震荡环境，每次运行后额外盯这 6 项:

- `wait` 占比是否快速上升
- `BUY_OPEN` 样本是否显著减少
- 开仓后 5 日胜率是否下降
- 开仓后 5 日 `<= -3%` 占比是否上升
- 持仓中亏损仓比例是否持续升高
- `global.comment` 是否反复提示机会稀缺、拥挤或 AQI 转红

震荡市下的实务判断:

- 如果状态机更多进入 `wait / selective`，不一定是坏事，往往是在帮你少做错。
- 真正危险的情况不是“没交易”，而是“还能频繁开仓，但开仓后没有持续性”。

## 6. 何时需要人工复核

出现以下任一情况，建议暂停直接相信当天结果，先人工复核:

- 最新报告日不对
- 真实持仓与 `positions.json` 不一致
- 明明应有卖出/买入，却完全没有对应指令
- 突然出现大量新开仓，但盘面并不支持趋势延续
- 组合状态与盘面体感严重背离
- 多只持仓的持有天数、收益率、状态同时异常

## 7. 每周复盘一次

每周至少做一次简复盘，重点不是收益，而是结构:

- 本周新增开仓数
- 本周完整平仓数
- 本周等待期占比
- 本周持仓亏损占比
- 本周是否更像趋势市还是震荡市
- 当前一级结论样本是否有自然积累

## 8. 当前阶段的正确目标

未来一段时间，正确目标是:

- 保证脚本稳定运行
- 保证持仓同步正确
- 保证状态机解释得通
- 累积真实完整交易样本
- 区分“策略失效”与“市场环境不适配”

不应过早追求:

- 用少样本得出绝对收益承诺
- 在震荡市里强行让趋势型策略频繁交易
- 因短期无交易就否定状态机
