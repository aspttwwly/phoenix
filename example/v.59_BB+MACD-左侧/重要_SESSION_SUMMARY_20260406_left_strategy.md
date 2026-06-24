# 左侧策略阶段总结

记录日期: 2026-04-06
适用目录: `C:\Users\roywa\Desktop\股票量化应用\2026\20260329\v.59_BB+MACD-左侧`
目的: 供未来再次回看时快速恢复上下文，避免遗忘本轮做了什么、当前怎么理解、后续该观察什么。

## 1. 本轮核心结论

- 当前策略主逻辑没有被推翻，仍然是原有左侧策略主链。
- 这轮工作的重点不是改 alpha，而是:
  - 修执行层与研究层一致性
  - 补状态机、许可层、横截面、日志和报告
  - 让策略可以稳定运行并持续积累真实样本
- 当前版本更适合趋势环境，不擅长震荡环境。
- 在辅助信号尚未完全成熟之前，不应过早根据少样本下的收益数字做强结论。
- 现阶段最正确的目标不是“立刻优化到最好”，而是“稳定运行一年，积累真实样本，再评估”。

## 2. 本轮具体做了什么

### 2.1 目录与版本确认

- 确认当前有效工作目录是:
  - `C:\Users\roywa\Desktop\股票量化应用\2026\20260329\v.59_BB+MACD-左侧`
- 没有继续在旧目录 `20260228` 上工作。

### 2.2 核心代码链确认

确认当前主链文件为:

- [02 daily_execution v.7.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/02%20daily_execution%20v.7.py)
- [left_strategy_core.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/left_strategy_core.py)
- [state_machine.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine.py)
- [cross_section_module.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/cross_section_module.py)
- [permission_layer_left.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/permission_layer_left.py)
- [permission_layer_left.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/permission_layer_left.json)

### 2.3 行业映射补齐并验证

- 已新增 [industry_map.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/industry_map.csv)
- 成功被代码识别，映射数量为 37
- 横截面报告中行业映射覆盖率从原先的 0% 修复到约 95%

### 2.4 正式运行已完成

- 在确认节假日后，按 **2026-04-07** 作为执行日完成一次正式运行
- 原因:
  - 2026-04-04 到 2026-04-06 属于清明休市区间
  - 2026-04-07 为下一个交易日
- 运行后更新了:
  - [positions.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/positions.json)
  - [左侧策略超跌反弹交易记录.xlsx](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/左侧策略超跌反弹交易记录.xlsx)
  - [state_machine_latest.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine_latest.json)
  - [state_machine_history.jsonl](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine_history.jsonl)

### 2.5 报告链修复

发现并修复的问题:

- [04 permission_history_tools_left.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/04%20permission_history_tools_left.py) 的历史回放临时目录原先没有复制 `industry_map.csv`
- 导致 [05 left_strategy_reports.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/05%20left_strategy_reports.py) 生成的横截面报告一直误判为行业覆盖率 0%
- 现已修复，回放研究链和正式运行链对行业映射的理解一致

### 2.6 消融报告重构

不再把 `ablation_report` 作为单一收益表使用，而是改造成三层结论:

- 一级结论: 完整闭环
- 二级结论: 开仓后过程质量
- 三级结论: 风险路径与状态约束

相关文件:

- [05 left_strategy_reports.py](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/05%20left_strategy_reports.py)
- [ablation_report.md](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/ablation_report.md)
- [ablation_summary.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/ablation_summary.csv)

### 2.7 报告窗口上限调整

- 已把主报告窗口上限从 40 个报告日改到 250 个报告日
- 但当前实际历史报表内只有 71 个报告日
- 所以代码已支持更长窗口，但目前真实可用样本仍只有 71 个报告日

### 2.8 清理不参与运行的文件

已清理第一批不参与当前运行的文件，包括:

- 缓存
- 临时目录
- 旧报告产物
- 交接文档
- 研究说明文档
- 多轮评分输出文件

保留下来的，是当前仍参与:

- 日常运行
- 状态机持续积累
- 后续研究/回放
- 当前寻优

## 3. 当前观察到的关键事实

### 3.1 样本问题仍然客观存在

- 当前长周期策略的一级结论样本仍然偏少
- 最新三层消融报告显示:
  - 多个版本 `real_closed_trades = 0`
  - 收益口径主要仍是 `forward_5d_proxy`
- 这不是脚本 bug，而是当前窗口内真实完整闭环就是不够多

### 3.2 当前策略更依赖趋势环境

- 原策略本身依赖超跌后的可持续反弹
- 如果市场只是震荡反复，不给延续性:
  - 会开得少
  - 或开了也容易来回拉扯
  - 样本会积累得很慢
  - 辅助指标只能帮助少做错，不能把震荡市变成策略强项

### 3.3 当前最重要的是稳定运行，而不是抢结论

- 在没有足够完整交易样本前，不适合下“绝对收益结论”
- 更应该观察:
  - 开仓后早期质量
  - 风险路径
  - 状态机是否解释得通

## 4. 当前对策略的正确理解

以下理解，未来回看时默认继续成立，除非之后有新证据推翻。

### 4.1 没有改变的部分

- 原来的左侧策略主逻辑没有被重写
- 主趋势判断和交易骨架没有被颠覆
- 这轮不是换策略，而是加“外层管控与研究框架”

### 4.2 新增但不应误解的部分

- 五针状态机
- 横截面模块
- 组合许可
- 状态日志与报告

这些模块的定位是:

- 限制差环境下的错误交易
- 帮助识别环境
- 帮助解释“为什么今天不该做”

不是:

- 立即把策略改造成全市场全环境都适用

## 5. 为什么没有继续做“长期补历史交易链”

讨论后明确了一个关键事实:

- 如果要严格补历史上的真实交易链
- 就必须用当月真实生效参数
- 这意味着要么仓库里本来就保留完整月度参数历史
- 要么就要模拟逐月重新寻优

考虑到当前目标是“先稳定运行，再慢慢积累一年真实样本”，本轮没有继续往“逐月历史重寻优”方向展开。

这不是不能做，而是暂时不值得作为当前优先级。

## 6. 接下来一段时间应该重点观察什么

日常执行请按:

- [DAILY_OPERATION_CHECKLIST_left_strategy.md](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/DAILY_OPERATION_CHECKLIST_left_strategy.md)

重点观察项:

- 最新报告日是否正确
- `每日指令` 是否合理
- `positions.json` 是否与真实持仓一致
- `state_machine_latest.json` 中组合状态是否能被盘面解释
- `state_switch_log.csv` 是否出现频繁来回切换

如果盘面偏震荡，额外重点观察:

- `wait` 占比是否上升
- `BUY_OPEN` 是否明显减少
- 开仓后 5 日胜率是否下降
- 开仓后 5 日 `<= -3%` 比例是否抬升
- 当前组合状态是否更多停留在 `wait / selective`

## 7. 年底或以后再次回看时，优先回答这几个问题

### 7.1 样本有没有自然积累起来

- 完整平仓数是否已明显增加
- 一级结论是否终于有足够样本
- 过程质量和完整闭环是否一致

### 7.2 状态机是否真的有帮助

- 它是在帮忙减少错误交易，还是只是在减少交易
- `wait / selective` 与后续真实结果是否一致
- AQI、EFR、RFR 是否真的能提前识别坏环境

### 7.3 横截面模块是否值得继续强化

- 在行业映射补齐后，横截面状态是否更有信息量
- `normal / wait` 的切换是否能解释市场结构变化
- 是否适合逐步进入更正式的联动

### 7.4 当前策略是否仍偏趋势单一环境

- 一年后如果震荡样本很多，策略是否暴露出结构性弱点
- 如果趋势样本多，策略是否能自然体现优势
- 是否需要单独为震荡环境补环境过滤模块

## 8. 到年底前，暂时不要做的事

- 不要因为少样本收益夸张就轻信年化和卡玛
- 不要因为短期没信号就急着改 alpha
- 不要把震荡市下的表现直接等同于策略彻底失效
- 不要把 `forward_5d_proxy` 的结果当真实长期收益结论

## 9. 当前最重要的工作目标

到再次全面回看前，最重要的目标只有 4 个:

- 稳定运行
- 状态同步正确
- 日常检查到位
- 累积真实样本

如果这 4 个目标都做到，一年后再回来看，很多现在答不清的问题会自然变得清楚。

## 10. 未来回看时的建议顺序

再次全面回看时，建议按这个顺序恢复上下文:

1. 先看本文件
2. 再看 [DAILY_OPERATION_CHECKLIST_left_strategy.md](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/DAILY_OPERATION_CHECKLIST_left_strategy.md)
3. 再看 [state_machine_latest.json](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_machine_latest.json) 和 [state_switch_log.csv](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/state_switch_log.csv)
4. 再看 [ablation_report.md](C:/Users/roywa/Desktop/股票量化应用/2026/20260329/v.59_BB+MACD-左侧/ablation_report.md)
5. 最后再决定是否需要继续做:
   - 更长历史重建
   - 震荡环境增强
   - 横截面深化

## 11. 一句话总括

这次工作的真正成果，不是把策略“优化完成”，而是把它推进到了一个可以稳定运行、可持续观察、能逐步累积真实样本的状态。
