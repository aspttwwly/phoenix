"""Built-in general-purpose research templates & read-only Inverse_Designed_Platform memory importer."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

INVERSE_PLATFORM_ROOT = Path(r"D:\AI_APP\Inverse_Designed_Platform")
INVERSE_FACTORY_DB = INVERSE_PLATFORM_ROOT / "data" / "factory.sqlite3"
INVERSE_OSC_DATA = INVERSE_PLATFORM_ROOT / "data" / "osc_integration" / "osc-research-202608-v2.json"
# Extended 2020-01..2026-08 rebuild of the same 13 symbols (scripts/build_osc_extended_dataset.py)
EXTENDED_OSC_DATA = Path(__file__).resolve().parents[1] / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-extended-2020-202608.json"
WFO_UNIVERSE120_DATA = Path(__file__).resolve().parents[1] / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-wfo-universe120-2020-202608.json"
SEALED_POOL3_DATA = Path(__file__).resolve().parents[1] / ".quant_v1" / "collaboration_data" / "osc_datasets" / "osc-b2-sealed60-2020-202608.json"

DEFAULT_STRATEGY_TEMPLATE_ID = "wfo_monthly_adaptive"

DEFAULT_INDICATOR_PERIODS: dict[str, str] = {
    "sma_ema_medium_freq": "短 10 日（超短 5 日）/ 中 20 日 / 长 60 日、90 日（中频弃用偏钝化的 120 日；常用快慢对 10/20、20/60、60/90）",
    "rolling_vwap_vwma": "短 10 日 / 默认主力 20 日（月度筹码成本）/ 长 60 日、90 日（常用配对 10/20 或 20/60；含成交额优先用 Rolling VWAP）",
    "atr_volatility": "ATR 默认 14 日；收益标准差 std20（20 日）；波动压缩比 ATR(10)/ATR(40) 或 std10/std40",
    "bollinger_bands": "中轨 20 日 · ±2.0 倍标准差",
    "momentum_channel": "动量/通道突破 20 / 60 / 90 日；RSI 默认 14 日（70/30）；量比 Vol / MA_Vol(20) 或 5/20",
}

STRATEGY_MONTHLY_WFO_PROTOCOL: tuple[str, ...] = (
    "【三窗 Walk-Forward · 步长 3 个月 · 逐股重训】数据起点 2023-01-01，分别以回看 12 / 18 / 24 个月三个窗口、步长 3 个月向前滑动（首个对齐验证期 2025-01-01..2025-03-31 使用 2023-01-01..2024-12-31 两年训练窗）；每 3 个月重新训练一次且每只股票生成各自最优参数，锁定用于下一期（次季度/次月）交易信号计算；近端不足一个完整步长（如不足 3 个月）默认保留计算不中断，直到最新可用数据。",
    "【三大寻优评判标准（默认夏普优先）】最优参数评判标准仅限三类：sharpe（夏普优先，除非特殊说明一律默认）、return（收益优先）、drawdown（控回撤优先）；逐股寻优推荐配贝叶斯收缩（per_stock_shrunk, λ≈0.45~0.55）并取密集区高原中位数防过拟合。",
    "【严防未来数据泄露（6 条铁律）】每期训练与选股严格只读切分日前最后交易日（<= cut_day）历史；日线收盘出信号次日开盘成交（T-1/T+1）；窗口内局部复权与标准化；强制中点截断验证（期池 + 逐股参数锁 + 日线信号 100% 比特级一致）；封存终审池 Pool 3 与 2026-09+ 严禁碰触。",
    "【中频理论论证默认指标周期（10 / 20 / 60 / 90 日）】理论论证阶段固定行业默认周期防过拟合：均线/VWAP/VWMA 分档采用 10 / 20 / 60 / 90 日（弃用 120 日，VWAP/VWMA 单指标默认 20 日，长短对 10/20 或 20/60），ATR 14 日，布林带 20 日 ±2σ，RSI 14 日。",
    "【禁止一套参数打天下与国债基准考核】除显式标注为 WFO-0 静态对照组外，严禁使用 pool_mode=static_all + opt_mode=static 跨年测试；空仓休眠可泊入真实 511260.SH（计 1.5x 成本），但必须跑赢同期纯持 511260.SH 以证明真股票 Alpha。",
)


STUDIO_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "template_id": "wfo_monthly_adaptive",
        "domain": "strategy",
        "is_default_strategy_protocol": True,
        "label": "Walk-Forward 滚动寻优（默认策略协议 · 12/18/24月三窗 · 步长3月）",
        "short_desc": "中频策略默认协议：数据起 2023-01-01，12/18/24月三窗步长3月逐股重训（默认夏普优先、接受近端不足步长尾期），指标默认 10/20/60/90 日。",
        "title": "Walk-Forward 滚动前向寻优（12/18/24月三窗 · 步长3月 · 默认夏普优先）",
        "objective": (
            "遵循平台固定中频策略论证规则：数据起点 2023-01-01，在 12 / 18 / 24 个月三个回看窗口上以步长 3 个月滑动推进"
            "（首验证期 2025-01-01..2025-03-31，近端不足 3 个月尾期默认接受不中断），每期为每只股票独立重训最优参数"
            "（评判标准支持夏普优先/收益优先/控回撤优先，默认夏普优先），理论论证统一采用 10/20/60/90 日中频默认周期体系并严防未来数据泄露。"
        ),
        "acceptance_criteria": [
            "100% 通过 T-1 滚动因果截断校验（截断日前每期股票池 + 每股锁定参数 + 全部日线信号比特级一致，零未来泄露）",
            "12 / 18 / 24 个月三窗对齐验证（2025-01-01..最新可用，步长 3 月含近端尾期）至少 2/3 窗口 1.5x 净利 > 0，主窗（24M）夏普与净利达标",
            "最大回撤 <= 18%，单股 Top1 占比 <= 45% 且剔除 Top1 后仍正收益，显著跑赢静态对照 WFO-0",
            "若启用 511260.SH 空仓休眠，须跑赢同期纯持有 511260 基准以证明真实股票超额 Alpha",
        ],
        "hard_constraints": [
            "【平台固定协议】数据起点 2023-01-01，12/18/24 月回看、步长 3 个月逐股滚动重训（近端不足步长继续计算），默认夏普优先（可选 return/drawdown）；除显式 WFO-0 对照外禁止一套固定参数跨期测试",
            "【防未来泄露 & 中频默认周期】严格 <= 切分日前历史，T-1 信号 T+1 开盘执行；理论论证指标固定采用 10/20/60/90 日（均线/VWAP/VWMA，弃用 120 日）、ATR 14 日、布林带 20 日 ±2σ",
            "遵循真实 A 股涨跌停、停牌沿用上日收盘估值、科创板 200 股起买与 1.5x 成本压力；封存池 Pool 3 (osc-b2-sealed60) 严禁碰触",
        ],
        "freedom_space": [
            "逐股重训自由度与收缩结构（opt_mode: per_stock_shrunk 推荐 / per_stock_free / pool_level；opt_objective: sharpe 默认 / return / drawdown）",
            "多指数正交合成权重（w_mom / w_ma / w_vwap / w_quiet）与中频周期集合（10 / 20 / 60 / 90 日）",
            "组合广度闸门与 511260.SH 空仓休眠（breadth_entry_min / breadth_exit_min / shrinkage / dropoff_policy / idle_etf_511260）",
        ],
        "cross_domain_lenses": ["贝叶斯经验收缩 / Empirical Bayes", "控制论 / 自适应增益调度", "信息论 / 多指标正交合成", "资产配置 / 股债休眠轮动"],
        "verifier_id": "walk_forward_v1",
        "verifier_config": {
            "dataset_path": str(WFO_UNIVERSE120_DATA),
            "data_start": "2023-01-01",
            "eval_start": "2025-01-01",
            "allow_latest_data": True,
            "lookback_windows_months": [12, 18, 24],
            "primary_lookback_months": 24,
            "reopt_step_months": 3,
            "allow_partial_tail_step": True,
            "opt_objective": "sharpe",
            "cycle_candidates": [10, 20, 60, 90],
            "sealed_pool_path": str(SEALED_POOL3_DATA),
        },
        "gates": {
            "min_closed_trades": 20,
            "max_drawdown": 0.18,
            "min_positive_years": 1,
            "min_positive_windows": 2,
            "max_top1_profit_share": 0.45,
            "max_champion_corr": 0.60,
            "same_family_replace_margin": 5.0,
            "min_deflated_sharpe": 0.20,
            "max_blind_decay": 0.35,
            "min_blind_sharpe": 0.45,
        },
        "budget": {
            "max_rounds": 4,
            "max_candidates": 20,
            "max_model_calls": 8,
            "wall_seconds": 480,
            "trial_soft_cap": 20,
            "trial_hard_cap": 40,
        },
        "spec_schema_hint": {
            "pool_mode": "str ('monthly_balanced' | 'monthly_top' | 仅WFO-0对照允许 'static_all')",
            "opt_mode": "str ('per_stock_shrunk' 推荐 | 'per_stock_free' | 'pool_level' | 仅WFO-0对照允许 'static')",
            "opt_objective": "str ('sharpe' 默认夏普优先 | 'return' 收益优先 | 'drawdown' 控回撤优先)",
            "lookback_months": "int (主回看月数：12 | 18 | 24，默认 24；验证器同时并评 12/18/24 三窗)",
            "reopt_step_months": "int (重训推进步长月数，默认 3；近端不足步长自动保留)",
            "allow_partial_tail_step": "bool (近端数据不足一个步长时是否继续计算，默认 true)",
            "cycle_candidates": "list[int] (中频默认周期集合，默认 [10, 20, 60, 90]，弃用 120 日)",
            "strategy_style": "str ('momentum' | 'oscillation')",
            "pool_size": "int (6~60，每期精选股池大小，默认 21 = 主板7/创业7/科创7)",
            "selector_window": "int (60~360，选股回看交易日数，默认 180)",
            "train_window_days": "int (兼容字段；当 lookback_months 生效时以精确自然月回看为准)",
            "train_window_candidates": "list[int] | null (兼容字段)",
            "shrinkage": "float (0.0~1.0，逐股参数向全池共识收缩系数，默认 0.45)",
            "dropoff_policy": "str ('keep_until_exit' | 'force_exit'，落选股旧持仓处理方式)",
            "w_mom": "float (风险调整动量指数权重)",
            "w_ma": "float (均线趋势排列指数权重)",
            "w_vwap": "float (VWAP 偏离指数权重)",
            "w_quiet": "float (缩量安静度/波动压缩指数权重)",
            "cycle_window": "int (10 | 20 | 60 | 90，默认 20)",
            "entry_threshold": "float (复合指数入场门槛)",
            "trail_stop_pct": "float (移动止盈或目标止盈比例)",
            "stop_loss_pct": "float (初始硬止损比例)",
            "breadth_entry_min": "float (全市场广度入场总闸)",
            "breadth_exit_min": "float | null (可选全市场广度清仓线)",
            "dd_throttle_pct": "float | null (可选离散回撤节流阈值；建议 null 并改用连续阻尼 dd_smooth_span 防阶跃悬崖)",
            "dd_smooth_span": "float | null (可选连续线性回撤阻尼跨度，如 0.12~0.16：按 T-1 组合回撤线性平滑降仓，消除 1.0x→1.5x 离散悬崖)",
            "dd_smooth_floor": "float (连续回撤阻尼最低仓位下限，0.15~0.95，默认 0.50)",
            "vol_target_pos": "float (单槽波动率风险预算)",
            "max_positions": "int (2~12，最大持仓槽位)",
            "cooldown_days": "int (0~30，触发止损后单股冷却交易日数，默认 5)",
            "max_hold_days": "int | null (可选最大持仓时间止损交易日数，如 15~25，防止震荡策略资金僵死)",
            "idle_etf_511260": "bool (是否在整腿完全空仓休眠期泊入真实 511260.SH 国债 ETF)",
        },
    },
    {
        "template_id": "osc_inverse_design",
        "domain": "strategy",
        "label": "震荡策略逆向设计（历史专项 · 固定池 e2a2b1c）",
        "short_desc": "锁死 T-1 因果、两段止盈与成本红线，释放入场状态鉴别与跨界滤波自由度。",
        "title": "1 号实战：震荡策略 e2a2b1c 逆向突破（入场鉴别与期望转正）",
        "objective": (
            "基于 Inverse_Designed_Platform 既有震荡策略半成品 e2a2b1c（R1.5 盈亏比约束 + MA20 趋势护栏 + "
            "vr1.2 缩量过滤 + 1c 拐点入场，2026 OOS 胜率 51.7%、年化 +1.03%、已平仓期望 -73、实现盈亏比 0.84），"
            "在严格保住两段止盈和 T-1 因果前提下，逆向设计新的入场状态鉴别或跨界滤波机制，把已平仓期望推正并提升多窗稳健性。"
        ),
        "acceptance_criteria": [
            "严格通过 25 个月全研究期（2024-08..2026-08，505 交易日）T-1 因果截断与参数敏感性防错",
            "大样本平仓 >= 25 笔，已平仓期望 > 0，胜率 >= 50%，1.5x 成本压力下相对基线不劣化",
            "4 段半年子窗中至少 3 段盈利且至少 2 段胜过基线，单股盈利集中度 <= 55% 且剔除 Top1 后仍正收益",
            "候选机制文字与可执行 spec 逐项一致，保留完整失败记忆与重开条件（2026-09+ 持续封存）",
        ],
        "hard_constraints": [
            "严格 T-1 因果，收盘信号次日开盘执行，遵循真实 A 股涨跌停与未知开盘阻断、复权因子归一化",
            "保留均值回归两段止盈结构（已证伪：取消 TP1 让利润奔跑虽盈亏比 1.46 但胜率崩至 36.4%）",
            "计入真实佣金、印花税、滑点及 1.5x 成本压力，严禁碰触 2026-09 及之后封存数据",
            "只读参照 D:\\AI_APP\\Inverse_Designed_Platform 与正式量化库，不修改生产或 M600",
        ],
        "freedom_space": [
            "主线 A（入场结构鉴别）：2c 偏离收敛（z_convergence_min）、2d 波动率/自相关状态门控（regime_vol_ratio_max / regime_autocorr_max）、滞回防飞刀（hysteresis_down_days_max）、止损冷却期（cooldown_days）、跨截面广度门控（market_breadth_min）",
            "主线 B（成本中性组合排序叠加）：rank_mode（corr_composite / low_vol_oversold / z_convergence）及权重（rank_w_dev / rank_w_quiet / rank_w_repair）",
            "跨界方法迁移：控制论滞回阻尼、统计物理相变识别、信息论信噪比与仓位槽位（max_positions）",
        ],
        "cross_domain_lenses": ["控制论 / 阻尼反馈", "信号处理 / 滤波", "统计物理 / 状态切换", "信息论 / 信噪比"],
        "verifier_id": "osc_e2a2b1c_lab",
        "verifier_config": {
            "dataset_path": str(INVERSE_OSC_DATA),
            "evaluation_mode": "full_research",
            "eval_start": "2024-08-01",
            "eval_end": "2026-08-31",
            "require_two_stage_tp": True,
            "oos_validation": {
                "label": "拟合窗外复核（2020-09..2024-07，基线参数拟合窗 2025-04-23 之前）",
                "dataset_path": str(EXTENDED_OSC_DATA),
                "eval_start": "2020-09-01",
                "eval_end": "2024-07-31",
                "fit_start": "2025-04-23",
                "min_positive_subwindows": 2,
            },
            "baseline_spec": {
                "entry_scale": 1.0,
                "payoff_r": 1.5,
                "trend_ma_window": 20,
                "trend_slope_min": -0.02,
                "vol_ratio_max": 1.2,
                "use_inflection": True,
                "two_stage_tp": True,
                "max_positions": 5,
                "rank_mode": "deviation",
            },
        },
        "gates": {
            "min_closed_trades": 25,
            "min_closed_expectancy": 0.0,
            "min_win_rate": 0.50,
            "max_drawdown": 0.12,
            "min_positive_subwindows": 3,
            "max_top1_profit_share": 0.55,
        },
        "budget": {
            "max_rounds": 4,
            "max_candidates": 24,
            "max_model_calls": 10,
            "wall_seconds": 480,
        },
        "spec_schema_hint": {
            "entry_scale": "float (0.6~1.8，缩放偏离入场阈值)",
            "payoff_r": "float (1.2~2.2，盈亏比约束 R)",
            "trend_ma_window": "int (10~40，趋势护栏均线窗)",
            "trend_slope_min": "float (-0.05~0.01，趋势斜率下限)",
            "vol_ratio_max": "float (0.8~1.5，缩量上限)",
            "use_inflection": "bool (1c 拐点过滤)",
            "z_convergence_min": "float | null (2c 偏离收敛下限，如 0.03~0.3)",
            "regime_vol_ratio_max": "float | null (2d 短/长波动率比上限，如 1.0~1.4)",
            "regime_autocorr_max": "float | null (跨界均值回归态：收益一阶自相关上限，如 0.0~0.25)",
            "hysteresis_down_days_max": "int | null (控制论滞回防飞刀：屏蔽连续阴跌超过 K 天)",
            "cooldown_days": "int (0~30，触发止损后单股冷却交易日数)",
            "market_breadth_min": "float | null (0.2~0.8，池内站上 MA20 标的占比下限)",
            "rank_mode": "str ('deviation' | 'corr_composite' | 'osc_screen_composite' | 'low_vol_oversold' | 'z_convergence')",
            "rank_w_dev": "float (corr_composite 偏离权重，默认 0.5)",
            "rank_w_quiet": "float (corr_composite 缩量安静度权重，默认 0.3)",
            "rank_w_repair": "float (corr_composite 修复动量权重，默认 0.2)",
            "screen_window": "int (20~180，因果滚动震荡选股回看窗口，默认 60)",
            "er_max": "float | null (Kaufman 效率比上限，如 0.18~0.38，越低越震荡)",
            "vr_max": "float | null (Lo-MacKinlay 方差比 VR(5) 上限，如 0.80~1.05，<1 代表均值回归)",
            "hurst_max": "float | null (多滞后方差标度 Hurst 指数上限，如 0.45~0.55，<0.5 代表反持续震荡)",
            "cross_rate_min": "float | null (MA20 均线穿越频率下限，如 0.08~0.20，越高越横盘震荡)",
            "drift_abs_max": "float | null (滚动窗口绝对漂移幅度上限，如 0.18~0.35)",
            "ma_long_floor_win": "int | null (长期结构防阴跌均线窗，如 60 或 120)",
            "ma_long_slope_min": "float | null (长期均线 10 日斜率下限，如 -0.02~0.0)",
            "price_above_ma_long_min": "float | null (收盘价相对长期均线偏离下限，如 -0.10 防退市崩盘股)",
            "screen_top_k": "int | null (每日截面因果选出震荡得分 Top-K 标的池，如 12~25)",
            "max_positions": "int (2~8，组合最大持仓槽位)",
            "two_stage_tp": "true (必须为 true，硬约束)",
        },
    },
    {
        "template_id": "network_layout",
        "domain": "network",
        "label": "网络布局逆向规划",
        "short_desc": "锁死延迟 SLA、N-1 单点容错、安全域隔离与成本预算，让多模型自由博弈最优拓扑。",
        "title": "多区低延迟容错网络拓扑逆向设计",
        "objective": "在既定延迟上限、单链路 N-1 容错、安全域隔离和总链路成本预算约束下，逆向设计兼顾鲁棒性与低成本的混合网络拓扑。",
        "acceptance_criteria": [
            "全网连通且任意单条链路断开后（N-1）仍全网连通",
            "任意节点对最差端到端延迟 <= 25ms",
            "总链路成本 <= 110 且零违规安全域直连",
        ],
        "hard_constraints": [
            "dmz 区与 db 区禁止直接相连（必须经过 app 或 core 转发）",
            "必须满足 N-1 单链路容错（不得存在桥边/单点故障）",
            "总链路成本不得超过预算上限 110",
        ],
        "freedom_space": [
            "环形 / 双核星型 / Spine-Leaf / 小世界捷径等任意拓扑组合",
            "跨界迁移：生物血管分形冗余、电网 N-1 调度、图论 2-边连通最小割优化",
        ],
        "cross_domain_lenses": ["图论 / 2-边连通", "电力系统 / N-1 容错", "生物网络 / 冗余路径", "排队论 / 拥塞"],
        "verifier_id": "network_topology_v1",
        "verifier_config": {
            "forbidden_zone_pairs": [["dmz", "db"]],
        },
        "gates": {
            "max_latency_ms": 25.0,
            "max_cost": 110.0,
            "require_n_minus_1": True,
        },
        "budget": {
            "max_rounds": 3,
            "max_candidates": 8,
            "max_model_calls": 6,
            "wall_seconds": 300,
        },
        "spec_schema_hint": {
            "nodes": [{"id": "gw1", "zone": "dmz"}, {"id": "app1", "zone": "app"}, {"id": "db1", "zone": "db"}],
            "links": [{"src": "gw1", "dst": "app1", "latency_ms": 4.0, "cost": 15.0}],
        },
    },
    {
        "template_id": "math_method",
        "domain": "math",
        "label": "数学方法论证与反例实验室",
        "short_desc": "先锁定命题与定义域边界，多模型跨分支构造解法，自动扫描边界与随机反例证伪。",
        "title": "不等式与收敛性构造的跨分支论证与反例检验",
        "objective": "围绕给定目标不等式或方法性质，尝试不同数学分支的构造路径，先用自动反例扫描器淘汰脆弱猜想，再收敛出严密证明思路。",
        "acceptance_criteria": [
            "通过边界端点、中点及 400+ 随机点扫描且零反例",
            "明确给出适用定义域与等号成立/失效边界",
            "说明至少一种跨分支视角（如变分、凸优化、信息论或几何直观）",
        ],
        "hard_constraints": [
            "数值零反例仅代表未证伪，不得冒充形式化证明",
            "所有变量定义域与分母非零前提必须显式写出",
        ],
        "freedom_space": [
            "尝试不同等价变形、辅助函数、紧界构造或跨分支工具（Jensen / KL 散度 / 变分 / 控制李雅普诺夫函数）",
        ],
        "cross_domain_lenses": ["凸分析 / 变分法", "信息几何 / KL 散度", "控制论 / 李雅普诺夫函数", "概率论 / 集中不等式"],
        "verifier_id": "math_counterexample_v1",
        "verifier_config": {},
        "gates": {"min_samples": 20},
        "budget": {
            "max_rounds": 3,
            "max_candidates": 8,
            "max_model_calls": 6,
            "wall_seconds": 300,
        },
        "spec_schema_hint": {
            "lhs": "str (安全数学表达式，如 'log(1 + x)')",
            "rhs": "str (安全数学表达式，如 'x - x**2 / (2 * (1 + x))')",
            "relation": "str ('<=' | '<' | '>=' | '>' | '==')",
            "variables": {"x": [0.0, 5.0]},
            "samples": 400,
        },
    },
    {
        "template_id": "cross_domain_learning",
        "domain": "learning",
        "label": "新型学习模式与跨界迁移",
        "short_desc": "先定学习目标与验收标准，强制建立跨学科同构映射，经多模型反诘考官验收后沉淀知识卡。",
        "title": "跨界同构学习：用控制论与信息论理解均值回归与状态切换",
        "objective": "以具体验收题为导向，突破单一学科教材叙事，通过多模型跨界同构映射与反诘考官压测，掌握底层可迁移规律并沉淀跨界知识卡。",
        "acceptance_criteria": [
            "能用至少两个不同学科的结构同构解释同一现象（不只是表面比喻）",
            "能明确指出该类比在什么条件下会彻底失效（失效边界）",
            "能通过考官模型提出的 2 道边界反例题与 1 道陌生领域迁移题",
        ],
        "hard_constraints": [
            "禁止堆砌教科书定义或空洞类比；每条映射必须对应可证伪的变量关系",
            "未通过反诘迁移测试前，不得标为已掌握",
        ],
        "freedom_space": [
            "自由选取跨界源学科（控制论、热力学、信息论、博弈论、进化论、流体力学等）",
            "用第一性原理推导、反例拆解、费曼讲授或微型数值实验验证直觉",
        ],
        "cross_domain_lenses": ["控制论 / 负反馈与阻尼", "信息论 / 熵与信噪比", "热力学 / 相变临界", "博弈论 / 拥挤均衡"],
        "verifier_id": "learning_rubric_v1",
        "verifier_config": {},
        "gates": {"required_checks": 4},
        "budget": {
            "max_rounds": 2,
            "max_candidates": 6,
            "max_model_calls": 4,
            "wall_seconds": 240,
        },
        "spec_schema_hint": {
            "source_domain": "str (跨界源学科，如 '控制论')",
            "target_domain": "str (目标领域，如 '金融市场均值回归')",
            "isomorphic_mapping": "str (精确变量与结构对应关系)",
            "failure_boundary": "str (该同构在什么边界条件下必然崩塌)",
            "transfer_test": "str (一道可检验是否真正理解的跨界迁移问题)",
        },
    },
    {
        "template_id": "physics_envelope_inverse",
        "domain": "physics",
        "label": "物理 / 工程包络逆向试车（适配百慕大正向互证）",
        "short_desc": "锁定几何/功耗/可测力矩与工艺容差硬边界，接入外部科研平台（如百慕大）的正向物理推导并逐项执行工程包络证伪。",
        "title": "分布式射流蒙皮可控姿态力矩：物理包络逆向试车",
        "origin_platform": "alibaba_bermuda",
        "origin_title": "百慕大科研出发点 · 分布式射流蒙皮机理",
        "origin_summary": "从第一性原理与文献核查出发（大气空气射流单腔/双腔集总模型 + 深空等离子体保留支），沿多条物理主干向凤凰终极工程红线推进。",
        "objective": "在给定的毫米级蒙皮厚度、单位功耗上限与最小可测微力阈值下，逆向证伪并筛选同时满足物理可行性与 ±5% 工艺容差裕度的构型方案，并与正向推导平台形成双向节点互证。",
        "acceptance_criteria": [
            "所有物理硬边界约束（厚度、微力输出、功耗比、低端连续性）全部达标",
            "全部约束项最小安全容差裕度 >= 5.0%，防止边界工艺失稳",
            "外部正向推导模型（如百慕大）的结论必须以可量化 spec 回传并经本验真器复核",
        ],
        "hard_constraints": [
            "蒙皮集成总厚度必须 <= 2.0 mm，严禁超厚外挂",
            "稳态平均推力必须 >= 0.03 uN（高于最低微力测力计分辨率）",
            "单位推力热功耗指数必须 <= 1.00，低端连续调幅评分 >= 0.90",
            "缺项或量纲/口径不明确的参数必须 Fail-Closed 拦截，严禁静默假设",
        ],
        "freedom_space": [
            "自由对比单腔空气射流、串联双腔合成射流、压电微泵及脉冲等离子体构型",
            "自由通过导出至百慕大 shared/ 发起正向机理推导，再将结果导回 Phoenix 证伪",
        ],
        "cross_domain_lenses": ["流体力学 / 零净质量射流", "微机电 MEMS / 压电谐振", "热管理与耗散约束", "控制论 / 低端连续可调性"],
        "verifier_id": "physics_envelope_v1",
        "verifier_config": {
            "min_margin_pct": 5.0,
            "constraints": [
                {"metric": "skin_thickness_mm", "label": "蒙皮集成厚度", "op": "<=", "limit": 2.0, "unit": "mm", "hard": True},
                {"metric": "avg_thrust_uN", "label": "平均可测推力", "op": ">=", "limit": 0.03, "unit": "uN", "hard": True},
                {"metric": "power_thermal_index", "label": "推力热功耗指数", "op": "<=", "limit": 1.0, "unit": "idx", "hard": True},
                {"metric": "low_end_continuity", "label": "低端连续调幅评分", "op": ">=", "limit": 0.90, "unit": "score", "hard": True},
            ],
        },
        "gates": {"min_margin_pct": 5.0},
        "budget": {
            "max_rounds": 3,
            "max_candidates": 10,
            "max_model_calls": 6,
            "wall_seconds": 300,
        },
        "spec_schema_hint": {
            "architecture": "str (构型名称，如 'dual_cavity_air_synthetic_jet')",
            "metrics": {
                "skin_thickness_mm": "float (<= 2.0 mm)",
                "avg_thrust_uN": "float (>= 0.03 uN)",
                "power_thermal_index": "float (<= 1.0)",
                "low_end_continuity": "float (0.0~1.0, >= 0.90)",
            },
        },
    },
)


def get_template(template_id: str) -> dict[str, Any] | None:
    for tpl in STUDIO_TEMPLATES:
        if tpl["template_id"] == template_id:
            return tpl
    return None


def load_inverse_platform_memories(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Strictly read-only import of research/failure memories from Inverse_Designed_Platform."""
    target = (db_path or INVERSE_FACTORY_DB).resolve()
    if not target.is_file():
        return []
    uri = f"file:///{str(target).replace(chr(92), '/')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        rows = connection.execute(
            "SELECT id, data_json FROM records WHERE kind = 'memory' ORDER BY id"
        ).fetchall()
    finally:
        connection.close()

    memories: list[dict[str, Any]] = []
    for rec_id, raw_json in rows:
        try:
            payload = json.loads(raw_json)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        category = str(payload.get("category") or "").strip().lower()
        conclusion = str(payload.get("conclusion") or "").strip()
        is_failure = category == "failure" or conclusion in {
            "rejected",
            "failed_validation",
            "NO_EFFECT",
            "recent_oos_negative",
            "real_pipeline_oos_negative",
            "corrected_negative_bug_retracted",
            "conditional_harms_adopted_pack",
        }
        kind = "failure" if is_failure else "finding"
        content = payload.get("content")
        if isinstance(content, list):
            content_text = "\n".join(str(item) for item in content)
        else:
            content_text = str(content or payload.get("summary") or conclusion or "")
        memories.append(
            {
                "source_record_id": f"inverse_platform:{rec_id}",
                "kind": kind,
                "domain": "strategy",
                "title": str(payload.get("name") or rec_id),
                "conclusion": conclusion or kind,
                "summary": content_text[:4000],
                "scope": str(payload.get("scope") or "Inverse_Designed_Platform 震荡策略研究"),
                "reopen_conditions": str(payload.get("reopen_conditions") or ""),
                "source_domain": "量化震荡策略",
                "target_domain": "逆向设计研究",
                "isomorphic_mapping": "",
                "tags": list(payload.get("tags") or []) + ["OSC", "Inverse导入"],
                "evidence_ref": str(payload.get("reference") or f"Inverse_Designed_Platform/data/factory.sqlite3#{rec_id}"),
                "origin_updated_at": str(payload.get("updated_at") or payload.get("created_at") or ""),
            }
        )
    return memories
