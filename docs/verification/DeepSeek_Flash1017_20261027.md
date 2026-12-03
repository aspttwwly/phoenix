# DeepSeek API 切换为 V4.1 Flash 1017

用户要求：使用最新 V4.1 Flash 1017，后续不调用旧 Pro。

已根据 [DeepSeek 官方 2026-10-17 更新说明](https://api-docs.deepseek.com/updates/) 和 [模型说明](https://api-docs.deepseek.com/quick_start/pricing/) 核实：正确 API 模型 ID 是 **`deepseek-flash`**，当前对应 **DeepSeek-V4.1-Flash-1017**。这是供应商的最新版本别名，不虚构带日期的接口模型 ID，也不声称该别名未来始终锁定 1017。

## 已更新

- 活跃配置、示例配置、内置默认值和 Autopilot 选型改为 `deepseek-flash`；活跃模型别名改为 `deepseek_flash_remote`。
- 直接 API 方案为 `api-deepseek_flash_remote`；Qwen Code 方案为 `qwen-deepseek-flash-committee`，命令指定同一个 `deepseek-flash`。
- P3 人工步骤脚本与 Patch Lab 默认选型同步更新。
- 集中派发政策禁止远程 DeepSeek Pro，包括旧配置、冻结快照和本地兼容转发代理；委员会、连接测试、API runner、Qwen argv、OpenAI/Anthropic 最终请求均有检查。请求额外参数不能将模型改回 Pro。
- 本地 Ollama 模型和其他厂商模型保持原有行为；旧 Chat/Reasoner 名称未被误标为 Pro，也不作为新 Flash 路由的备用模型。
- 旧 Pro 会话不自动冒充 Flash 会话；需显式建立替代会话并交接。历史调用、审批、报告和 P3 验收材料保留原样。

## 验证

- 一次真实官方 API 最小请求：请求 `deepseek-flash`，响应模型 `deepseek-flash`，答复 `FLASH_OK`，输入 11 / 输出 3 / 合计 **14 token**。未调用 Pro；[真实调用记录](../../.model_committee_backups/deepseek_flash_verification/live.json)。
- 新 Qwen Code Flash 路由通过本机假服务核验：工具列表为空，强制工具调用被拒，进程树退出确认；没有把此离线探测冒称真实供应商调用。[探测证据](../../collaboration_data/runner_probes/qwen-deepseek-flash-committee.json)。
- 完整回归 **514 项：513 通过，1 项因 Windows 创建符号链接权限跳过**，无失败或错误；[完整结果](../../.model_committee_backups/deepseek_flash_verification/deepseek-flash-final.json)。Ruff 通过。
- 8767、8768、8769 三个本机服务已刷新并逐一读取当前方案，均确认 API Flash 可用、Qwen Code Flash 可用、没有已启用的 DeepSeek Pro。[运行服务核查](../../.model_committee_backups/deepseek_flash_verification/running-services.json)。
- 凭据和服务地址未改变，Git HEAD / 分支 / 暂存内容未变，110 个 P3 历史验证文件哈希未变。[改动核查](../../.model_committee_backups/deepseek_flash_verification/change-audit.json)。

变更前文件保存在 `.model_committee_backups/deepseek_flash_20261027_171055/`。所有源码、脚本、备份和新验证材料均在 `D:\AI_APP\model_committee_v291` 内。未创建提交或发布版本。

可使用 `scripts/verify_deepseek_flash.py` 只读核对配置；增加 `--live` 会明确发出一次最多 16 个输出 token、20 秒超时的官方 Flash 请求，不自动重试或换模型。
