# EX01 独立工程副本

捕获真实项目的 `execute.py`、`contracts.py` 与 `engine.py`，原始字节哈希见 `provenance.json`。只允许 `execute.py` 的 `run_day()` 函数体变化。检查器、合同、依赖和元数据保持冻结。

固定命令 `mr_ex01_checks_v1` 包含15项检查：9项相邻回归与6项因果检查。开盘资金、事件顺序和phase标签都须遵守因果关系，开盘买入phase须严格早于盘中止盈phase；零退出码表示所有不变量成立。原始基线会如实失败。本任务不读取行情、不调用原项目入口，不发布参数，也不写回原项目。

`engine.py` 含 NumPy 研究回放依赖；本检查器仅按 AST 原样提取 `cents`、`price`、`quantity`、`geometry` 四个真实纯函数，注入标准库 Decimal、ROUND_HALF_UP 与 math。未运行完整 NumPy 引擎，不宣称其研究回放经过验证。

EX02 复权、EX03 意图版本及其余验收问题保留为后续任务。本任务通过只代表 EX01 的固定工程检查通过。
