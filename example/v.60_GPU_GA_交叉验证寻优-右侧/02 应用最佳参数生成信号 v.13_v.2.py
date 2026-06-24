# -*- coding: utf-8 -*-
# 02 应用最佳参数生成信号 v.13_v.2.py

import pandas as pd
import numpy as np
from pathlib import Path
import logging
import json
import uuid
import re
from pandas.tseries.offsets import BDay
import sys, os
from datetime import datetime

def _prepare_console_stream(stream):
    """
    优先尝试把控制台切到 UTF-8；失败则保持原样，由安全 handler 做降级输出。
    """
    try:
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    return stream

class SafeConsoleHandler(logging.StreamHandler):
    """
    Windows 控制台若仍使用 gbk/cp936，遇到 emoji 可能在 emit 时抛 UnicodeEncodeError。
    文件日志继续保留完整 UTF-8；控制台日志则在必要时降级替换。
    """
    def emit(self, record):
        try:
            super().emit(record)
        except UnicodeEncodeError:
            try:
                msg = self.format(record)
                stream = self.stream
                encoding = getattr(stream, 'encoding', None) or 'utf-8'
                safe_msg = msg.encode(encoding, errors='replace').decode(encoding, errors='replace')
                stream.write(safe_msg + self.terminator)
                self.flush()
            except Exception:
                self.handleError(record)

# 日志配置 (输出到文件 + 控制台)
log_filename = f"run_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
console_stream = _prepare_console_stream(sys.stdout)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - [%(levelname)s] - %(message)s',
    handlers=[
        logging.FileHandler(log_filename, encoding='utf-8'), # 写入文件
        SafeConsoleHandler(console_stream)                  # 输出到屏幕
    ]
)

# =========================
# 调试开关（用环境变量控制，批量跑时不改代码也能开关）
# =========================
DEBUG_STOCKS = {s.strip() for s in os.getenv("DEBUG_STOCKS", "").split(",") if s.strip()}  # 例：sh688313,sh603699
DEBUG_VERBOSE_ALL = os.getenv("DEBUG_VERBOSE_ALL", "0") == "1"   # 1=所有股票每日都打点（日志会很大）
DEBUG_AUDIT_MISMATCH = os.getenv("DEBUG_AUDIT_MISMATCH", "1") == "1"  # 1=对回放历史做“应触发但没信号”的告警

# 与“智能写入”保持一致：只修复/审计最近窗口（默认45天）
SAFE_WINDOW_DAYS = int(os.getenv("SAFE_WINDOW_DAYS", "45"))
# 在安全窗口内：发现应卖出但策略文件没信号时，自动补齐卖出信号并排队 T+1（默认开启）
PATCH_MISSING_EXIT = os.getenv("PATCH_MISSING_EXIT", "1") == "1"

# 可控“抓捕现场”：默认关闭，避免遗留硬编码日期/股票污染输出
# 用法：
#   set DEBUG_TRAP=1
#   set DEBUG_TRAP_STOCKS=sh688313,sh603699   (可选，空=所有)
#   set DEBUG_TRAP_DATE=2026-01-08            (可选，空=所有)
DEBUG_TRAP_ENABLED = os.getenv("DEBUG_TRAP", "0") == "1"
DEBUG_TRAP_STOCKS = {s.strip() for s in os.getenv("DEBUG_TRAP_STOCKS", "").split(",") if s.strip()}
DEBUG_TRAP_DATE = os.getenv("DEBUG_TRAP_DATE", "").strip()

# A股休市日基于上交所年度休市通知维护；超出这些年份时自动退化为“仅跳过周末”。
# 官方来源：
# 2024: https://www.sse.com.cn/disclosure/announcement/general/c/c_20231226_5733939.shtml
# 2025: https://www.sse.com.cn/disclosure/announcement/general/c/c_20241223_10767108.shtml
# 2026: https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml
A_SHARE_HOLIDAY_RANGES = {
    2024: [
        ("2023-12-30", "2024-01-01"),
        ("2024-02-09", "2024-02-17"),
        ("2024-04-04", "2024-04-06"),
        ("2024-05-01", "2024-05-05"),
        ("2024-06-10", "2024-06-10"),
        ("2024-09-15", "2024-09-17"),
        ("2024-10-01", "2024-10-07"),
    ],
    2025: [
        ("2025-01-01", "2025-01-01"),
        ("2025-01-28", "2025-02-04"),
        ("2025-04-04", "2025-04-06"),
        ("2025-05-01", "2025-05-05"),
        ("2025-05-31", "2025-06-02"),
        ("2025-10-01", "2025-10-08"),
    ],
    2026: [
        ("2026-01-01", "2026-01-03"),
        ("2026-02-15", "2026-02-23"),
        ("2026-04-04", "2026-04-06"),
        ("2026-05-01", "2026-05-05"),
        ("2026-06-19", "2026-06-21"),
        ("2026-09-25", "2026-09-27"),
        ("2026-10-01", "2026-10-07"),
    ],
}

def _构建A股休市日期集():
    closed = set()
    for ranges in A_SHARE_HOLIDAY_RANGES.values():
        for start, end in ranges:
            closed.update(ts.date() for ts in pd.date_range(start=start, end=end, freq='D'))
    return frozenset(closed)

A_SHARE_CLOSED_DATES = _构建A股休市日期集()

def log_ctx(level, stock, d, **kv):
    """结构化日志：一行 JSON，方便你全文搜索/过滤。"""
    payload = {"stock": str(stock), "date": pd.to_datetime(d).strftime("%Y-%m-%d")}
    payload.update(kv)
    logging.log(level, json.dumps(payload, ensure_ascii=False, default=str))


# === 交易日/基准日工具 ===
from pandas.tseries.offsets import BDay

def 是A股交易日(dt) -> bool:
    dt = pd.to_datetime(dt).normalize()
    return dt.weekday() < 5 and dt.date() not in A_SHARE_CLOSED_DATES

def 推进到下一个A股交易日(dt) -> pd.Timestamp:
    cur = pd.to_datetime(dt).normalize()
    while True:
        cur += pd.Timedelta(days=1)
        if 是A股交易日(cur):
            return cur

def 推进N个A股交易日(dt, n: int) -> pd.Timestamp:
    cur = pd.to_datetime(dt).normalize()
    for _ in range(max(0, int(n))):
        cur = 推进到下一个A股交易日(cur)
    return cur

def 下一个交易日(idx: pd.DatetimeIndex, dt) -> pd.Timestamp | None:
    dt = pd.to_datetime(dt).normalize()
    idx = pd.DatetimeIndex(idx).normalize().unique().sort_values()
    pos = idx.searchsorted(dt, side="right")

    # 1) idx 里能找到下一天（历史回放场景）
    if pos < len(idx):
        return pd.to_datetime(idx[pos]).normalize()

    # 2) 当天是样本尾部时，按A股休市安排推算下一交易日，避免节假日把信号推错到假工作日。
    return 推进N个A股交易日(dt, 1)

def 解析基准日期(idx: pd.DatetimeIndex) -> pd.Timestamp:
    if len(idx) == 0: return pd.NaT
    arg_asof = None
    for a in sys.argv[1:]:
        if a.lower().startswith('--asof='):
            arg_asof = a.split('=',1)[1].strip(); break
    env_asof = os.getenv('ASOF_DATE', '').strip()
    asof_raw = arg_asof or env_asof
    if asof_raw:
        try:
            asof = pd.to_datetime(asof_raw).normalize()
            pos = idx.searchsorted(asof, side="right") - 1
            if pos >= 0: return pd.to_datetime(idx[pos]).normalize()
            else: return pd.to_datetime(idx[0]).normalize()
        except Exception: pass
    return pd.to_datetime(idx[-1]).normalize()

# =========================
# 运行参数
# =========================
RUN_MODE = 'live'     # 'live' 或 'backtest'
COLLECT_SIGNALS = True

BASE = Path(__file__).resolve().parent
ROOT = Path(os.getenv('PROJECT_ROOT', BASE))
STRATEGY_DIR   = Path(os.getenv('STRATEGY_DIR', ROOT))
TDX_DIR        = Path(os.getenv('TDX_DIR',        BASE.parent / "TDX"))
TDX_ALL_DIR    = Path(os.getenv('TDX_ALL_DIR',    BASE.parent / "TDX_ALL"))
PARAM_HIST_XLSX    = Path(os.getenv('PARAM_HIST_XLSX',    BASE / "signal_params_history.xlsx"))
PARAM_SUMMARY_XLSX = Path(os.getenv('PARAM_SUMMARY_XLSX', BASE / "signal summary.xlsx"))
LEDGER_CSV   = Path(os.getenv('LEDGER_CSV',  ROOT / "右侧仓位_positions_ledger.csv"))
ARCHIVE_CSV  = Path(os.getenv('ARCHIVE_CSV', ROOT / "positions_archive.csv"))
ORDERS_LIVE  = Path(os.getenv('ORDERS_LIVE', ROOT / "orders_Tplus1.csv"))
ORDERS_BT    = Path(os.getenv('ORDERS_BT',   ROOT / "orders_Tplus1_backtest.csv"))
SIGNALS_OUT_DIR = Path(os.getenv('SIGNALS_OUT_DIR', ROOT))
MANUAL_HOLDINGS_CSV = Path(os.getenv('MANUAL_HOLDINGS_CSV', BASE / "人工实际持仓右侧.csv"))

MAX_HOLDING_DAYS = 42
# 即使有报错，这里也不建议改小，保持 250 可以确保如果有老持仓能被正确还原
LOOKBACK_BARS_FOR_STATE = 250
DEFAULT_COOLDOWN_DAYS = int(os.getenv('COOLDOWN_DAYS', '2'))

AUX_V2_ENABLED = os.getenv("AUX_V2_ENABLED", "1") == "1"
AUX_FOLLOWTHROUGH_DAYS = int(os.getenv("AUX_FOLLOWTHROUGH_DAYS", "5"))
AUX_EVENT_LOOKBACK = int(os.getenv("AUX_EVENT_LOOKBACK", "8"))
AUX_AQI_LOOKBACK = int(os.getenv("AUX_AQI_LOOKBACK", "20"))
AUX_SUCCESS_ATR_MULT = float(os.getenv("AUX_SUCCESS_ATR_MULT", "1.0"))
AUX_FAILURE_ATR_MULT = float(os.getenv("AUX_FAILURE_ATR_MULT", "1.0"))
AUX_EFR_THRESHOLDS = {"yellow_floor": 0.45, "green_floor": 0.65}
AUX_RFR_THRESHOLDS = {"green_ceiling": 0.20, "yellow_ceiling": 0.35}
AUX_AQI_THRESHOLDS = {"yellow_floor": 0.45, "green_floor": 0.60}
AUX_SCORE_WEIGHTS = {"followthrough_rate": 0.45, "false_rebound_rate": 0.35, "action_quality_index": 0.20}
AUX_STATE_FLOORS = {"normal": 72.0, "selective": 50.0}
AUX_STATE_SCORES = {"green": 100.0, "yellow": 60.0, "red": 20.0}
AUX_POLICY_VERSION = "aqi_red_relaxed_dual_red_hard_block_v1"


def 规范冷却天数(value, default: int = DEFAULT_COOLDOWN_DAYS) -> int:
    try:
        return max(2, min(4, int(round(float(value)))))
    except Exception:
        return max(2, min(4, int(round(float(default)))))


def 计算冷却截止日(trading_index, exec_date, cooldown_days: int):
    cooldown_days = 规范冷却天数(cooldown_days)
    if cooldown_days <= 0:
        return pd.NaT
    exec_dt = pd.to_datetime(exec_date).normalize()
    idx = pd.DatetimeIndex(trading_index).normalize().unique().sort_values()
    try:
        pos = idx.get_loc(exec_dt)
        if isinstance(pos, slice):
            pos = pos.stop - 1
        elif isinstance(pos, (np.ndarray, list, tuple)):
            pos = int(np.asarray(pos).ravel()[-1])
    except KeyError:
        return 推进N个A股交易日(exec_dt, cooldown_days)
    target_pos = pos + cooldown_days
    if target_pos < len(idx):
        return pd.Timestamp(idx[target_pos])
    return 推进N个A股交易日(exec_dt, cooldown_days)


def _标准化策略数据(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if 'Date' in out.columns:
        out['Date'] = pd.to_datetime(out['Date'], errors='coerce')
        out = out[out['Date'].notna()].copy()
        out.set_index('Date', inplace=True)
    else:
        out.index = pd.to_datetime(out.index, errors='coerce')
        out = out[out.index.notna()].copy()
    out.sort_index(inplace=True)
    return out


def _读取策略数据缓存(strategy_path: Path) -> pd.DataFrame:
    if not strategy_path.exists():
        return pd.DataFrame()
    try:
        return _标准化策略数据(pd.read_excel(strategy_path))
    except Exception as e:
        logging.warning(f"读取策略缓存失败: {strategy_path.name} | {e}")
        return pd.DataFrame()


def _合并策略缓存(old_df: pd.DataFrame | None, new_df: pd.DataFrame | None) -> pd.DataFrame:
    old_norm = _标准化策略数据(old_df)
    new_norm = _标准化策略数据(new_df)
    if old_norm.empty:
        return new_norm
    if new_norm.empty:
        return old_norm
    combined_cols = list(old_norm.columns)
    for c in new_norm.columns:
        if c not in combined_cols:
            combined_cols.append(c)
    out = pd.concat(
        [
            old_norm.reindex(columns=combined_cols),
            new_norm.reindex(columns=combined_cols),
        ],
        axis=0,
    )
    out = out[~out.index.duplicated(keep='last')].sort_index()
    return out


def 计算持仓最高收盘(df_price: pd.DataFrame | None, entry_dt, end_dt,
             entry_price: float = 0.0, prior_highest: float = 0.0) -> float:
    candidates: list[float] = []
    for value in (entry_price, prior_highest):
        try:
            v = float(pd.to_numeric(value, errors='coerce'))
            if np.isfinite(v) and v > 0:
                candidates.append(v)
        except Exception:
            pass

    if df_price is not None and (not df_price.empty) and ('Close' in df_price.columns):
        start_dt = pd.to_datetime(entry_dt, errors='coerce')
        stop_dt = pd.to_datetime(end_dt, errors='coerce')
        if pd.notna(start_dt) and pd.notna(stop_dt):
            try:
                idx = pd.to_datetime(df_price.index, errors='coerce')
                close = pd.to_numeric(df_price['Close'], errors='coerce')
                mask = (idx >= start_dt.normalize()) & (idx <= stop_dt.normalize())
                max_close = close[mask].max()
                if pd.notna(max_close):
                    v = float(max_close)
                    if np.isfinite(v) and v > 0:
                        candidates.append(v)
            except Exception:
                pass

    return max(candidates) if candidates else 0.0


def normalize_code(s: str) -> str:
    if s is None:
        return ""
    s = str(s).strip()
    m = re.fullmatch(r'(\d+)(?:\.0+)?', s)
    if m:
        return m.group(1).zfill(6)
    s2 = s.lower().replace('-', '').replace(' ', '')
    if '.' in s2:
        num, suf = s2.split('.', 1)
        if num.isdigit():
            if suf.upper() in ('SH', 'SS'):
                return f"sh{num.zfill(6)}"
            if suf.upper() == 'SZ':
                return f"sz{num.zfill(6)}"
    if s2.startswith(('sh', 'sz')) and s2[2:].isdigit():
        return s2[:2] + s2[2:].zfill(6)
    m2 = re.fullmatch(r'(\d{1,6})(sh|sz)', s2)
    if m2:
        return f"{m2.group(2)}{m2.group(1).zfill(6)}"
    num_only = re.sub(r'\D', '', s2)
    if num_only.isdigit() and 1 <= len(num_only) <= 6:
        return num_only.zfill(6)
    return s2


def 读取人工实际持仓(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        df = pd.read_csv(path, dtype={'代码': str})
    except Exception as e:
        logging.warning(f"读取人工实际持仓失败: {path.name} | {e}")
        return {}
    if df.empty or '代码' not in df.columns:
        return {}
    df = df.copy()
    df['代码'] = df['代码'].map(normalize_code)
    df['实际持仓'] = pd.to_numeric(df.get('实际持仓'), errors='coerce').fillna(0.0)
    df['成本价'] = pd.to_numeric(df.get('成本价'), errors='coerce')
    df['建仓日期'] = pd.to_datetime(df.get('建仓日期'), errors='coerce')
    out = {}
    for _, row in df.iterrows():
        code = str(row.get('代码', '') or '').strip()
        if not code:
            continue
        actual_ratio = float(row.get('实际持仓', 0.0) or 0.0)
        out[code] = {
            '代码': code,
            '名称': row.get('名称'),
            '实际持仓': actual_ratio,
            '实际持仓手数': int(round(actual_ratio * 100)),
            '成本价': None if pd.isna(row.get('成本价')) else float(row.get('成本价')),
            '建仓日期': None if pd.isna(row.get('建仓日期')) else pd.to_datetime(row.get('建仓日期')).strftime('%Y-%m-%d'),
            '备注': None if pd.isna(row.get('备注')) else str(row.get('备注')),
        }
    return out


def 构建持仓校准信息(stock_code: str, strategy_qty: float, strategy_entry_price: float, strategy_entry_date, actual_holdings_map: dict[str, dict]) -> dict:
    actual = (actual_holdings_map or {}).get(normalize_code(stock_code), {})
    strategy_qty = float(pd.to_numeric(strategy_qty, errors='coerce') or 0.0)
    strategy_ratio = round(strategy_qty / 100.0, 4) if strategy_qty > 0 else 0.0
    actual_ratio = float(actual.get('实际持仓', 0.0) or 0.0)
    qty_diff = round(strategy_ratio - actual_ratio, 4)

    if strategy_ratio == 0 and actual_ratio == 0:
        calibration_status = "空仓一致"
    elif abs(qty_diff) < 1e-9:
        calibration_status = "一致"
    elif strategy_ratio > actual_ratio:
        calibration_status = "策略多于实际"
    else:
        calibration_status = "实际多于策略"

    strategy_entry_dt = pd.to_datetime(strategy_entry_date, errors='coerce')
    return {
        '名称': actual.get('名称'),
        '策略持仓': strategy_ratio,
        '实际持仓': actual_ratio,
        '实际持仓手数': actual.get('实际持仓手数', 0),
        '策略成本价': None if not np.isfinite(pd.to_numeric(strategy_entry_price, errors='coerce')) or float(strategy_entry_price) <= 0 else round(float(strategy_entry_price), 4),
        '实际成本价': actual.get('成本价'),
        '策略建仓日期': None if pd.isna(strategy_entry_dt) else strategy_entry_dt.strftime('%Y-%m-%d'),
        '实际建仓日期': actual.get('建仓日期'),
        '实际持仓备注': actual.get('备注'),
        '持仓校准状态': calibration_status,
        '持仓差值': qty_diff,
    }


def _信号包含(sig, keywords) -> bool:
    text = "" if pd.isna(sig) else str(sig)
    return any(k in text for k in keywords)


def _高优状态(raw_value: float, thresholds: dict) -> str:
    if not np.isfinite(raw_value):
        return "yellow"
    if raw_value >= float(thresholds.get("green_floor", 0.6)):
        return "green"
    if raw_value >= float(thresholds.get("yellow_floor", 0.45)):
        return "yellow"
    return "red"


def _低优状态(raw_value: float, thresholds: dict) -> str:
    if not np.isfinite(raw_value):
        return "yellow"
    if raw_value <= float(thresholds.get("green_ceiling", 0.2)):
        return "green"
    if raw_value <= float(thresholds.get("yellow_ceiling", 0.35)):
        return "yellow"
    return "red"


def _构建辅助指标结果(indicator_key: str, raw_value: float, sample_size: int, higher_is_better: bool, thresholds: dict) -> dict:
    if higher_is_better:
        state = _高优状态(raw_value, thresholds)
    else:
        state = _低优状态(raw_value, thresholds)
    return {
        "indicator_key": indicator_key,
        "raw_value": None if not np.isfinite(raw_value) else round(float(raw_value), 6),
        "sample_size": int(sample_size),
        "state": state,
        "score": float(AUX_STATE_SCORES.get(state, 60.0)),
    }


def _重建完整交易结果(strategy_df: pd.DataFrame, asof_date) -> pd.DataFrame:
    df = _标准化策略数据(strategy_df)
    if df.empty:
        return pd.DataFrame(columns=["signal_date", "entry_date", "exit_date", "return_pct"])
    asof_ts = pd.to_datetime(asof_date).normalize()
    df = df[df.index <= asof_ts].copy()
    if df.empty:
        return pd.DataFrame(columns=["signal_date", "entry_date", "exit_date", "return_pct"])

    completed = []
    qty = 0
    entry_price = np.nan
    entry_date = pd.NaT
    signal_date = pd.NaT
    realized_pnl = 0.0
    cost_basis = 0.0

    for i in range(len(df)):
        sig = df["交易信号"].iloc[i] if "交易信号" in df.columns else None
        if i + 1 >= len(df):
            continue
        next_open = pd.to_numeric(df["Open"].iloc[i + 1], errors="coerce")
        if not np.isfinite(next_open):
            continue
        next_date = pd.to_datetime(df.index[i + 1]).normalize()

        if _信号包含(sig, ["买入100"]) and qty == 0:
            qty = 100
            entry_price = float(next_open)
            entry_date = next_date
            signal_date = pd.to_datetime(df.index[i]).normalize()
            realized_pnl = 0.0
            cost_basis = entry_price * 100.0
            continue

        if qty <= 0 or not np.isfinite(entry_price) or cost_basis <= 0:
            continue

        if _信号包含(sig, ["第一次", "止损50%", "止盈50%", "移动止损50%", "爆发止盈", "卖出50%"]) and qty >= 100:
            realized_pnl += (float(next_open) - entry_price) * 50.0
            qty -= 50
            continue

        if _信号包含(sig, ["第二次", "全平", "超期", "移动止损全平", "清仓"]) and qty > 0:
            realized_pnl += (float(next_open) - entry_price) * float(qty)
            completed.append(
                {
                    "signal_date": signal_date,
                    "entry_date": entry_date,
                    "exit_date": next_date,
                    "return_pct": realized_pnl / cost_basis,
                }
            )
            qty = 0
            entry_price = np.nan
            entry_date = pd.NaT
            signal_date = pd.NaT
            realized_pnl = 0.0
            cost_basis = 0.0

    return pd.DataFrame(completed)


def _收集右侧入场事件(strategy_df: pd.DataFrame, asof_date) -> list[dict]:
    df = _标准化策略数据(strategy_df)
    if df.empty:
        return []
    asof_ts = pd.to_datetime(asof_date).normalize()
    df = df[df.index <= asof_ts].copy()
    if df.empty:
        return []

    events = []
    for i in range(len(df)):
        sig = df["交易信号"].iloc[i] if "交易信号" in df.columns else None
        if not _信号包含(sig, ["买入100"]):
            continue
        entry_idx = i + 1
        if entry_idx >= len(df):
            continue
        follow_end = entry_idx + AUX_FOLLOWTHROUGH_DAYS - 1
        if follow_end >= len(df):
            continue

        entry_open = pd.to_numeric(df["Open"].iloc[entry_idx], errors="coerce")
        entry_atr = pd.to_numeric(df["ATR_14"].iloc[entry_idx], errors="coerce") if "ATR_14" in df.columns else np.nan
        if not np.isfinite(entry_open) or not np.isfinite(entry_atr) or entry_atr <= 0:
            continue

        seg = df.iloc[entry_idx:follow_end + 1]
        max_high = pd.to_numeric(seg["High"], errors="coerce").max()
        min_low = pd.to_numeric(seg["Low"], errors="coerce").min()
        end_close = pd.to_numeric(seg["Close"].iloc[-1], errors="coerce")

        success = bool(
            np.isfinite(max_high) and np.isfinite(end_close)
            and max_high >= float(entry_open) + AUX_SUCCESS_ATR_MULT * float(entry_atr)
            and end_close >= float(entry_open)
        )
        fail = bool(
            np.isfinite(max_high) and np.isfinite(min_low) and np.isfinite(end_close)
            and max_high < float(entry_open) + 0.5 * float(entry_atr)
            and (min_low <= float(entry_open) - AUX_FAILURE_ATR_MULT * float(entry_atr) or end_close < float(entry_open))
        )
        events.append(
            {
                "signal_date": pd.to_datetime(df.index[i]).normalize(),
                "entry_date": pd.to_datetime(df.index[entry_idx]).normalize(),
                "success": success,
                "fail": fail,
            }
        )
    return events


def _计算右侧单票辅助指标(strategy_df: pd.DataFrame, asof_date) -> dict:
    events = _收集右侧入场事件(strategy_df, asof_date)
    recent = events[-AUX_EVENT_LOOKBACK:]
    efr_raw = float(np.mean([float(e["success"]) for e in recent])) if recent else np.nan
    rfr_raw = float(np.mean([float(e["fail"]) for e in recent])) if recent else np.nan
    return {
        "followthrough_rate": _构建辅助指标结果(
            indicator_key="followthrough_rate",
            raw_value=efr_raw,
            sample_size=len(recent),
            higher_is_better=True,
            thresholds=AUX_EFR_THRESHOLDS,
        ),
        "false_rebound_rate": _构建辅助指标结果(
            indicator_key="false_rebound_rate",
            raw_value=rfr_raw,
            sample_size=len(recent),
            higher_is_better=False,
            thresholds=AUX_RFR_THRESHOLDS,
        ),
    }


def _计算全局AQI(asof_date, strategy_cache: dict[str, pd.DataFrame], aux_runtime_cache: dict) -> dict:
    cache_bucket = aux_runtime_cache.setdefault("global_aqi", {})
    asof_ts = pd.to_datetime(asof_date).normalize()
    cache_key = asof_ts.strftime("%Y-%m-%d")
    if cache_key in cache_bucket:
        return cache_bucket[cache_key]

    trades = []
    for stock_code, strategy_df in strategy_cache.items():
        completed = _重建完整交易结果(strategy_df, asof_ts)
        if completed.empty:
            continue
        completed = completed.copy()
        completed["stock"] = stock_code
        trades.append(completed)

    if trades:
        all_trades = pd.concat(trades, ignore_index=True)
        all_trades["exit_date"] = pd.to_datetime(all_trades["exit_date"], errors="coerce")
        all_trades = all_trades[all_trades["exit_date"].notna()].sort_values("exit_date")
        recent = all_trades.tail(AUX_AQI_LOOKBACK).copy()
        raw_value = float((pd.to_numeric(recent["return_pct"], errors="coerce") > 0).mean()) if not recent.empty else np.nan
        avg_return = float(pd.to_numeric(recent["return_pct"], errors="coerce").mean()) if not recent.empty else np.nan
        loss_count = int((pd.to_numeric(recent["return_pct"], errors="coerce") <= 0).sum()) if not recent.empty else 0
    else:
        recent = pd.DataFrame()
        raw_value = np.nan
        avg_return = np.nan
        loss_count = 0

    result = _构建辅助指标结果(
        indicator_key="action_quality_index",
        raw_value=raw_value,
        sample_size=len(recent),
        higher_is_better=True,
        thresholds=AUX_AQI_THRESHOLDS,
    )
    result["avg_return_pct"] = None if not np.isfinite(avg_return) else round(float(avg_return), 6)
    result["loss_count"] = int(loss_count)
    cache_bucket[cache_key] = result
    return result


def _评估右侧辅助许可(stock_code: str, strategy_df: pd.DataFrame, asof_date, strategy_cache: dict[str, pd.DataFrame], aux_runtime_cache: dict) -> dict:
    efr_rfr = _计算右侧单票辅助指标(strategy_df, asof_date)
    aqi = _计算全局AQI(asof_date, strategy_cache, aux_runtime_cache)
    indicators = {
        "followthrough_rate": efr_rfr["followthrough_rate"],
        "false_rebound_rate": efr_rfr["false_rebound_rate"],
        "action_quality_index": aqi,
    }

    score_sum = 0.0
    weight_sum = 0.0
    for key, weight in AUX_SCORE_WEIGHTS.items():
        score_sum += float(weight) * float(indicators[key]["score"])
        weight_sum += float(weight)
    weighted_score = score_sum / weight_sum if weight_sum > 0 else 60.0

    final_state = "normal"
    reasons = []
    if weighted_score < AUX_STATE_FLOORS["selective"]:
        final_state = "wait"
    elif weighted_score < AUX_STATE_FLOORS["normal"]:
        final_state = "selective"

    aqi_red = indicators["action_quality_index"]["state"] == "red"
    dual_red = (
        indicators["followthrough_rate"]["state"] == "red"
        and indicators["false_rebound_rate"]["state"] == "red"
    )

    if dual_red:
        final_state = "wait"
        reasons.append("EFR与RFR同时转红")
    elif aqi_red:
        reasons.append("AQI转红")

    allow_new_open = (final_state != "wait") and (not dual_red)
    aqi_red_relaxed_open = bool(aqi_red and allow_new_open)

    if dual_red:
        block_reason_code = "dual_red_hard_block"
        decision_label = "双红硬拦截"
        comment = "EFR与RFR同时转红（硬拦截）"
    elif final_state == "wait":
        block_reason_code = "score_wait"
        decision_label = "综合分等待"
        comment = "辅助分过低，暂不开新仓"
        if aqi_red:
            comment += "；AQI转红"
    elif final_state == "selective":
        block_reason_code = ""
        decision_label = "谨慎放行"
        comment = "辅助层偏谨慎"
        if aqi_red_relaxed_open:
            comment += "；AQI转红但放宽新开仓"
    else:
        block_reason_code = ""
        decision_label = "正常放行"
        comment = "辅助层正常"
        if aqi_red_relaxed_open:
            comment += "；AQI转红但放宽新开仓"

    result = {
        "stock": stock_code,
        "date": pd.to_datetime(asof_date).strftime("%Y-%m-%d"),
        "enabled": bool(AUX_V2_ENABLED),
        "final_state": final_state,
        "allow_new_open": allow_new_open,
        "weighted_score": round(float(weighted_score), 4),
        "comment": comment,
        "policy_version": AUX_POLICY_VERSION,
        "aqi_red": bool(aqi_red),
        "efr_rfr_dual_red": bool(dual_red),
        "hard_block_triggered": bool(dual_red),
        "aqi_red_relaxed_open": bool(aqi_red_relaxed_open),
        "block_reason_code": block_reason_code,
        "decision_label": decision_label,
        "indicators": indicators,
    }
    return result

# =========================
# 修复核心 1：自动同步参数管道
# =========================
def 自动同步参数_Summary_to_History():
    """
    检查 signal summary.xlsx 中的新参数版本，如果 history 中不存在，则自动追加。
    """
    if not PARAM_SUMMARY_XLSX.exists():
        # logging.warning("⚠️ 未找到 signal summary.xlsx，跳过参数同步。")
        return

    try:
        df_summary = pd.read_excel(PARAM_SUMMARY_XLSX)
        if df_summary.empty: return

        if not PARAM_HIST_XLSX.exists():
            df_hist = pd.DataFrame(columns=df_summary.columns)
        else:
            df_hist = pd.read_excel(PARAM_HIST_XLSX)
        
        if 'param_version_id' not in df_summary.columns:
            return
            
        existing_ids = set(df_hist['param_version_id'].astype(str)) if 'param_version_id' in df_hist.columns else set()
        
        # 找出新记录
        new_rows = df_summary[~df_summary['param_version_id'].astype(str).isin(existing_ids)].copy()
        
        if not new_rows.empty:
            logging.info(f"🔄 检测到 {len(new_rows)} 条新参数记录，正在同步至 History...")
            if 'effective_from' in new_rows.columns:
                new_rows['effective_from'] = pd.to_datetime(new_rows['effective_from'])
            combined = pd.concat([df_hist, new_rows], ignore_index=True)
            combined.to_excel(PARAM_HIST_XLSX, index=False)
            logging.info(f"✅ 参数同步完成。")
            
    except Exception as e:
        logging.error(f"❌ 参数同步失败: {e}")

# =========================
# 技术指标
# =========================
def 预计算ATR(df, period=14):
    df = df.copy(); df['Close_prev'] = df['Close'].shift(1)
    df['High_Low'] = df['High'] - df['Low']; df['High_PC'] = (df['High'] - df['Close_prev']).abs()
    df['Low_PC'] = (df['Low'] - df['Close_prev']).abs(); df['TR'] = df[['High_Low', 'High_PC', 'Low_PC']].max(axis=1)
    df['ATR_14'] = df['TR'].rolling(window=period, min_periods=period).mean()
    df.drop(['Close_prev','High_Low','High_PC','Low_PC','TR'], axis=1, inplace=True)
    return df

def 预计算移动平均线(df, 均线周期列表):
    if not 均线周期列表: return df
    ma_data = {f'{int(p)}日均线': df['Close'].rolling(window=int(p), min_periods=int(p)).mean() for p in 均线周期列表}
    return pd.concat([df, pd.DataFrame(ma_data, index=df.index)], axis=1)

def 预计算VWAP(df, VWAP周期列表):
    if not VWAP周期列表: return df
    vwap_data = {}; tp = (df['High'] + df['Low'] + df['Close']) / 3.0
    for p in sorted({int(p) for p in VWAP周期列表}):
        num = (tp * df['Volume']).rolling(window=p, min_periods=p).sum()
        den = df['Volume'].rolling(window=p, min_periods=p).sum()
        vwap_data[f'{p}日VWAP'] = num.divide(den.replace(0, np.nan))
    return pd.concat([df, pd.DataFrame(vwap_data, index=df.index)], axis=1)

# =========================
# 价格路径辅助
# =========================
def 计算第一次触发日_按昨收(df_with_atr, entry_date, params):
    try: sN1, tP1 = float(params.get('stop_loss_N1', 1.0)), float(params.get('take_profit_N1', 3.0))
    except: return None
    if df_with_atr is None or df_with_atr.empty: return None
    sub = df_with_atr.sort_index()
    if 'ATR_14' not in sub.columns: return None
    entry_date = pd.to_datetime(entry_date, errors='coerce')
    if pd.isna(entry_date): return None
    sub = sub[sub.index >= entry_date]
    if len(sub) < 2: return None
    for i in range(1, len(sub)):
        prev, curr, atr = float(sub['Close'].iloc[i-1]), float(sub['Close'].iloc[i]), float(sub['ATR_14'].iloc[i])
        if (curr < prev - sN1 * atr) or (curr > prev + tP1 * atr): return sub.index[i]
    return None

def 计算第二次触发日_按昨收(df_with_atr, first_hit_date, params):
    try: sN2 = float(params.get('stop_loss_N2', 1.0))
    except: return None
    if df_with_atr is None or df_with_atr.empty: return None
    sub = df_with_atr.sort_index()
    if 'ATR_14' not in sub.columns: return None
    first_hit_date = pd.to_datetime(first_hit_date, errors='coerce')
    if pd.isna(first_hit_date): return None
    sub = sub[sub.index > first_hit_date]
    if len(sub) < 2: return None
    for i in range(1, len(sub)):
        prev, curr, atr = float(sub['Close'].iloc[i-1]), float(sub['Close'].iloc[i]), float(sub['ATR_14'].iloc[i])
        if curr < prev - sN2 * atr: return sub.index[i]
    return None

def _mtm_pnl(prev_close, open_today, close_today, pos_before, pos_after, fee_bps_total=0.0):
    if any(pd.isna(x) for x in [prev_close, open_today, close_today]): return 0.0
    pnl_gap = (open_today - prev_close) * pos_before
    pnl_intra = (close_today - open_today) * pos_after
    fees = abs(pos_after - pos_before) * open_today * (fee_bps_total * 1e-4)
    return float(pnl_gap + pnl_intra - fees)

# =========================
# 参数读取
# =========================
def 读取参数历史表(path_params_hist: Path) -> pd.DataFrame:
    if not path_params_hist.exists(): return pd.DataFrame()
    df = pd.read_excel(path_params_hist)
    for c in ['short_ma','long_ma','short_vwap','long_vwap','threshold','stop_loss_N1','stop_loss_N2','take_profit_N1','take_profit_N2','cooldown_days']:
        if c in df.columns: df[c] = pd.to_numeric(df[c], errors='coerce')
    if 'effective_from' in df.columns: df['effective_from'] = pd.to_datetime(df['effective_from'], errors='coerce')
    df['threshold'] = df.get('threshold', 0.0).fillna(0.0)
    df['stop_loss_N1'] = df.get('stop_loss_N1', 1.0).fillna(1.0)
    df['stop_loss_N2'] = df.get('stop_loss_N2', 1.0).fillna(1.0)
    df['take_profit_N1'] = df.get('take_profit_N1', 3.0).fillna(3.0)
    df['take_profit_N2'] = df.get('take_profit_N2', 3.0).fillna(3.0)
    if 'cooldown_days' in df.columns:
        df['cooldown_days'] = df['cooldown_days'].fillna(DEFAULT_COOLDOWN_DAYS).round().clip(lower=2, upper=4).astype(int)
    else:
        df['cooldown_days'] = DEFAULT_COOLDOWN_DAYS
    return df

# =========================
# 修复核心 2：优化参数检索，消除“未开始”的报错
# =========================
def 取最新生效参数(df_hist, stock, asof_date):
    sub = df_hist[df_hist['stock'] == stock]
    if sub.empty:
        # 无参数记录，直接跳过
        return None

    # 筛选生效日期
    valid_params = sub[sub['effective_from'] <= asof_date]
    
    if valid_params.empty:
        # ★★★ 修复逻辑：检查是“未开始”还是“真正缺失” ★★★
        earliest = sub['effective_from'].min()
        
        # 如果当前计算日期早于参数库中最早的生效日期（例如 2025 < 2026）,说明这是策略启动前的回溯期，属于正常现象，直接返回 None (静默)
        if asof_date < earliest:
            return None
            
        # 只有当 asof_date 晚于 earliest 却还找不到参数时，才报 Error
        logging.error(f"[{stock}] 🛑 严重错误：当前计算日期 {asof_date.date()} 参数加载失败。")
        return None
        
    return valid_params.sort_values('effective_from').iloc[-1].to_dict()

def 取最近参数_允许向后找(df_hist, stock, asof_date):
    sub = df_hist[df_hist['stock']==stock].sort_values('effective_from')
    if sub.empty: return None
    prev = sub[sub['effective_from']<=asof_date]
    return (prev.iloc[-1] if not prev.empty else sub.iloc[0]).to_dict()

def 取指定版本参数(df_hist, stock, vid):
    sub = df_hist[(df_hist['stock']==stock) & (df_hist['param_version_id']==vid)]
    return sub.iloc[0].to_dict() if not sub.empty else None

# =========================
# 参数审计信息（复用函数）
# =========================
def _audit_from(p: dict | None) -> dict:
    if not p:
        return {}
    return {
        'active_param_version': p.get('param_version_id', ''),
        'active_short_ma': int(round(p.get('short_ma', 0))),
        'active_long_ma': int(round(p.get('long_ma', 0))),
        'active_short_vwap': int(round(p.get('short_vwap', 0))),
        'active_long_vwap' : int(round(p.get('long_vwap', 0))),
        'active_threshold' : float(p.get('threshold', 0.0)),
        'active_stop_loss_N1': round(float(p.get('stop_loss_N1', 1.0)), 1),
        'active_stop_loss_N2': round(float(p.get('stop_loss_N2', 1.0)), 1),
        'active_take_profit_N1': round(float(p.get('take_profit_N1', 3.0)), 1),
        'active_cooldown_days': 规范冷却天数(p.get('cooldown_days', DEFAULT_COOLDOWN_DAYS)),
    }

# =========================
# 账本与辅助
# =========================
LEDGER_COLS = ['position_id','stock','名称','策略','side','signal_date','entry_date','entry_price','qty',
               'param_version_id','param_snapshot_json','partial1_done','status','notes',
               'highest_close',
               'floating_pnl','floating_pnl_pct',
               '策略持仓','实际持仓','实际持仓手数','策略成本价','实际成本价',
               '策略建仓日期','实际建仓日期','实际持仓备注','持仓校准状态','持仓差值',
               'aux_permission_state','aux_permission_score','aux_permission_comment',
               'aux_aqi_state','aux_efr_state','aux_rfr_state',
               'aux_policy_version','aux_aqi_red','aux_efr_rfr_dual_red',
               'aux_hard_block_triggered','aux_aqi_red_relaxed_open','aux_block_reason_code']
def safe_json_dumps(obj, ensure_ascii=False):
    def convert(obj):
        if isinstance(obj, pd.Timestamp): return obj.strftime('%Y-%m-%d')
        return obj
    return json.dumps(obj, default=convert, ensure_ascii=ensure_ascii)

def 读取或新建账本(path):
    if path.exists():
        df = pd.read_csv(path, dtype={'stock':str})
        for c in ['entry_date','signal_date']: 
            if c in df.columns: df[c] = pd.to_datetime(df[c], errors='coerce')
        if 'partial1_done' in df.columns: df['partial1_done'] = df['partial1_done'].fillna(False).astype(bool)
        df['entry_price'] = pd.to_numeric(df['entry_price'], errors='coerce').fillna(0.0)
        df['param_snapshot_json'] = df.get('param_snapshot_json', '').astype('object').fillna("")
        for c in LEDGER_COLS: 
            if c not in df.columns: df[c] = pd.Series(dtype=object)
        return df
    return pd.DataFrame(columns=LEDGER_COLS)

def 保存账本(df, path): df.to_csv(path, index=False, encoding='utf-8-sig')

def 归档已平仓(df, path):
    if df.empty: return pd.DataFrame(columns=LEDGER_COLS)
    cl = df[df['status']=='CLOSED'].copy(); op = df[df['status']!='CLOSED'].copy()
    if not cl.empty:
        hist = pd.read_csv(path, dtype={'stock':str}) if path.exists() else pd.DataFrame(columns=LEDGER_COLS)
        if hist.empty: out = cl[LEDGER_COLS]
        else: out = pd.concat([hist[LEDGER_COLS], cl[LEDGER_COLS]], ignore_index=True)
        out.drop_duplicates('position_id', keep='last', inplace=True)
        out.to_csv(path, index=False, encoding='utf-8-sig')
    return op

def 新建持仓(df, stock, signal_date, entry_date, entry_price, qty, version_id, params_snapshot=None):
    pid = str(uuid.uuid4())[:8]; snap = {}
    if params_snapshot: snap = {k:v for k,v in params_snapshot.items() if k in ['stop_loss_N1','take_profit_N1']} 
    row = {'position_id':pid, 'stock':stock, 'side':'LONG', 'signal_date':signal_date, 'entry_date':entry_date, 
           'entry_price':entry_price, 'qty':qty, 'param_version_id':version_id, 'param_snapshot_json':safe_json_dumps(snap),
           'partial1_done':False, 'status':'OPEN', 'notes':'', 'floating_pnl': 0.0, 'floating_pnl_pct': 0.0}
    new_row = pd.DataFrame([row])
    if df.empty: return new_row
    return pd.concat([df, new_row], ignore_index=True)

def 更新持仓数量(df, pid, new_qty, mark_close=False, notes=''):
    idx = df[df['position_id']==pid].index
    if len(idx)>0:
        df.at[idx[0],'qty']=new_qty; 
        if notes: df.at[idx[0],'notes']=str(notes)
        if mark_close or new_qty==0: df.at[idx[0],'status']='CLOSED'
    return df

def 获取未平仓记录(df, stock):
    # 筛选该股票的所有非关闭记录
    sub = df[(df['stock']==stock) & (df['status']!='CLOSED')]
    # 因为是累积追加写入，最后一行才是最新的状态，所以改用 iloc[-1]
    return sub.iloc[-1].to_dict() if not sub.empty else None

def 从账本快照取参数(row, df_hist):
    try: return json.loads(row.get('param_snapshot_json',''))
    except: return 取最近参数_允许向后找(df_hist, row['stock'], pd.Timestamp.max)

def 推断当下持仓_from_策略数据(df):
    if 'Date' not in df.columns: df = df.rename(columns={df.columns[0]:'Date'})
    df['Date'] = pd.to_datetime(df['Date'], errors='coerce'); df=df.dropna(subset=['Date']).sort_values('Date')
    qty, p1, last = 0, False, None
    def has(s, k): return any(x in str(s) for x in k)
    for _, r in df.iterrows():
        s = r.get('交易信号',''); d = r['Date']
        if has(s, ['买入100']): qty, p1, last = 100, False, d
        # 宽容读取：兼容旧版“第一次”和新版“移动止损50%”
        elif has(s, ['第一次','止损50%','止盈50%','移动止损50%','卖出50%','爆发止盈']): 
            if qty==100: qty, p1 = 50, True
        # 宽容读取：兼容旧版“全平”和新版“超期(僵尸)”
        elif has(s, ['第二次','全平','超期','移动止损全平','清仓']): qty, p1 = 0, True
    return qty, p1, last

def 取T加1开盘价(df, dt):
    idx = df.index[df.index > pd.to_datetime(dt)]
    return (idx[0], float(df.loc[idx[0],'Open'])) if len(idx)>0 else (None,None)

def 存在未执行买单(stock, path):
    if not path.exists(): return False
    df = pd.read_csv(path, dtype={'stock':str})
    if df.empty: return False
    return ((df['stock']==str(stock)) & (df['action']=='BUY') & (df.get('executed',False)==False)).any()

def 回溯补建持仓_if_needed(stock, df_l, df_h, path, df_t, df_k=None):
    if not df_l.empty and ((df_l['stock']==stock)&(df_l['status']!='CLOSED')).any(): return df_l
    if not path.exists(): return df_l
    try: s = pd.read_excel(path)
    except: return df_l
    qty, p1, last = 推断当下持仓_from_策略数据(s)
    if qty<=0 or last is None: return df_l
    pv = 取最近参数_允许向后找(df_h, stock, pd.to_datetime(last))
    vid = pv['param_version_id'] if pv else 'unknown'
    t1_dt, t1_px = 取T加1开盘价(df_t.sort_index(), last)
    if t1_dt is None and df_k is not None: t1_dt, t1_px = 取T加1开盘价(df_k.sort_index(), last)
    if t1_dt is None: t1_dt, t1_px = pd.to_datetime(last), 0.0
    df_new = 新建持仓(df_l, stock, pd.to_datetime(last), t1_dt, t1_px, 100, vid)
    if qty==50:
        pid = df_new.iloc[-1]['position_id']
        df_new.loc[df_new['position_id']==pid, 'partial1_done']=True
        df_new = 更新持仓数量(df_new, pid, 50, notes='回溯补建')
    return df_new

def 执行到期委托并更新账本(stock, df_l, df_t, today, path):
    if not path.exists(): return df_l
    
    # 读取订单文件
    df_o = pd.read_csv(path, dtype={'stock':str})
    
    if 'executed' not in df_o.columns:
        df_o['executed'] = False
    else:
        df_o['executed'] = df_o['executed'].fillna(False).astype(bool)

    df_o['exec_date'] = pd.to_datetime(df_o['exec_date'], errors='coerce')
    df_o['trade_date'] = pd.to_datetime(df_o.get('trade_date', pd.NaT), errors='coerce')

    if 'comment' not in df_o.columns:
        df_o['comment'] = ''
    df_o['comment'] = df_o['comment'].fillna('').astype(str)

    cond_stock   = (df_o['stock'] == str(stock))
    cond_unexec  = (~df_o['executed'])
    cond_exec_le = (df_o['exec_date'].notna() & (df_o['exec_date'] <= today))
    cond_no_exec = (df_o['exec_date'].isna() & (df_o['trade_date'] < today))
    due = df_o[cond_stock & cond_unexec & (cond_exec_le | cond_no_exec)]
    
    if due.empty or today not in df_t.index: return df_l
    
    # 去重逻辑：若历史遗留了多笔未执行委托，优先保留“最新到期的卖单”；
    # 否则保留“最新到期的非卖单”。较老的记录统一标记为 skipped，避免重复落账。
    _srt = due.sort_values(['exec_date', 'trade_date'])
    sell_mask = _srt['action'].astype(str).str.upper().isin(['SELL', 'SELL50', 'SELLALL'])
    if sell_mask.any():
        keep = _srt[sell_mask].index[-1]
        drops = _srt.index.difference([keep])
        if len(drops) > 0:
            df_o.loc[drops, 'executed'] = True
            df_o.loc[drops, 'comment'] = df_o.loc[drops, 'comment'] + '|skipped'
        due = df_o.loc[[keep]]
    elif len(_srt) > 1:
        keep = _srt.index[-1]
        drops = _srt.index.difference([keep])
        if len(drops) > 0:
            df_o.loc[drops, 'executed'] = True
            df_o.loc[drops, 'comment'] = df_o.loc[drops, 'comment'] + '|skipped'
        due = df_o.loc[[keep]]

    open_px = float(df_t.at[today,'Open'])
    for idx, r in due.iterrows():
        act, qty = str(r['action']).upper(), int(r['qty'] or 0)
        m = (df_l['stock']==stock) & (df_l['status']!='CLOSED')
        
        # 原有的跳过逻辑（针对非BUY的情况）
        if df_l[m].empty and act!='BUY': continue
        
        if act=='BUY':
            cand = df_l[m]
            if cand.empty:
                # logging.warning(f"[{stock}] ⚠️ 发现BUY订单但账本无OPEN记录，跳过执行。")
                continue
            
            tgt = cand.index[-1] 
            old_entry_date = pd.to_datetime(df_l.at[tgt, 'entry_date'], errors='coerce')
            old_entry_price = float(pd.to_numeric(df_l.at[tgt, 'entry_price'], errors='coerce') or 0.0)
            if pd.isna(old_entry_date):
                df_l.at[tgt, 'entry_date'] = today
            if old_entry_price <= 0 and qty > 0:
                df_l.at[tgt, 'entry_price'] = open_px
            if df_l.at[tgt, 'qty']==0 and qty>0:
                df_l.at[tgt, 'qty'] = qty
        
        elif act in ['SELL','SELL50','SELLALL']:
            if df_l[m].empty: continue # 双重保险
            tgt = df_l[m].index[-1]
            cur = int(pd.to_numeric(df_l.at[tgt,'qty'], errors='coerce') or 0)
            if '50' in act or any(k in str(r.get('comment','')) for k in ['第一次','止损50%','止盈50%','移动止损50%']):
                if cur>=100: 
                    df_l.at[tgt,'qty'] = cur-50; df_l.at[tgt,'partial1_done']=True
            elif 'ALL' in act or any(k in str(r.get('comment','')) for k in ['第二次','全平','超期','移动止损全平']):
                df_l.at[tgt,'qty']=0; df_l.at[tgt,'status']='CLOSED'; df_l.at[tgt,'partial1_done']=True
        
        df_o.at[idx, 'executed'] = True
        
    df_o.to_csv(path, index=False, encoding='utf-8-sig')
    return df_l

# =========================
# ★★★ 账本自动矫正 (双向) ★★★
# =========================
def 矫正账本分批一致性(stock_code: str,
                df_ledger: pd.DataFrame,
                df_tdx: pd.DataFrame,
                df_hist: pd.DataFrame,
                strategy_file_path: Path) -> pd.DataFrame:
    try:
        if df_ledger.empty: return df_ledger
        open_mask = (df_ledger['stock']==stock_code) & (df_ledger['status']!='CLOSED')
        if not open_mask.any(): return df_ledger
        ridx = df_ledger[open_mask].index[0]
        row  = df_ledger.loc[ridx].to_dict()
        qty  = int(pd.to_numeric(row.get('qty',0), errors='coerce') or 0)
        p1d  = bool(row.get('partial1_done', False))
        entry_dt = pd.to_datetime(row.get('entry_date'), errors='coerce')
        if pd.isna(entry_dt): return df_ledger

        # 扫描策略Excel
        has_excel_signal = False
        if strategy_file_path.exists():
            try:
                sdf = pd.read_excel(strategy_file_path)
                if 'Date' not in sdf.columns: sdf.rename(columns={sdf.columns[0]:'Date'}, inplace=True)
                sdf['Date'] = pd.to_datetime(sdf['Date'], errors='coerce')
                sdf.set_index('Date', inplace=True)
                sub = sdf[sdf.index >= entry_dt]
                keywords = ['移动止损50%', '第一次止损', '第一次止盈', '止损50%', '止盈50%', '卖出50%', '爆发止盈']
                for sig in sub['交易信号'].astype(str):
                    if any(k in sig for k in keywords):
                        has_excel_signal = True
                        break
            except Exception as e: logging.warning(f"读取Excel辅助矫正失败: {e}")

        # Case 1: 账本100，Excel说卖了 -> 强制改账本为50
        if (qty == 100) and has_excel_signal:
            logging.info(f"🔧 [{stock_code}] 矫正: 账本为100但Excel有分批记录 -> 强制改为50")
            df_ledger.at[ridx, 'qty'] = 50
            df_ledger.at[ridx, 'partial1_done'] = True
            df_ledger.at[ridx, 'notes'] = str(row.get('notes','')) + " | 矫正:依Excel记录修正为50"
            return df_ledger

        # Case 2: 账本50，但Excel没记录 -> 恢复100
        if (qty == 50 and p1d) and not has_excel_signal:
            p = 从账本快照取参数(row, df_hist)
            if p:
                seg = df_tdx.sort_index()
                if 'ATR_14' not in seg.columns: seg = 预计算ATR(seg)
                first_hit = 计算第一次触发日_按昨收(seg, entry_dt, p)
                if first_hit is None:
                    logging.info(f"🔧 [{stock_code}] 矫正: 账本为50但无触发记录 -> 恢复为100")
                    df_ledger.at[ridx, 'qty'] = 100
                    df_ledger.at[ridx, 'partial1_done'] = False
                    df_ledger.at[ridx, 'notes'] = str(row.get('notes','')) + " | 矫正:无触发恢复为100"
        return df_ledger
    except Exception as e:
        logging.warning(f'[{stock_code}] 账本矫正异常: {e}')
        return df_ledger

# =========================
# 交易逻辑 (文案标准化)
# =========================
def 今日入场判断(entry_params: dict, ma_vals: dict, vwap_vals: dict) -> bool:
    short_ma = int(round(entry_params['short_ma'])); long_ma = int(round(entry_params['long_ma']))
    short_v  = int(round(entry_params['short_vwap'])); long_v  = int(round(entry_params['long_vwap']))
    threshold= float(entry_params['threshold'])
    long_ma_val  = ma_vals.get(f'{long_ma}日均线'); short_ma_val = ma_vals.get(f'{short_ma}日均线')
    short_vwap_v = vwap_vals.get(f'{short_v}日VWAP'); long_vwap_v = vwap_vals.get(f'{long_v}日VWAP')
    vals = [long_ma_val, short_ma_val, short_vwap_v, long_vwap_v]
    if any((v is None) or (pd.isna(v)) for v in vals) or (long_ma_val == 0): return False
    ma_diff_ratio = (short_ma_val - long_ma_val) / abs(long_ma_val)
    vwap_ok = (short_vwap_v is not None) and (long_vwap_v is not None) and (short_vwap_v > long_vwap_v)
    return (ma_diff_ratio > threshold) and vwap_ok

def 今日退出判断(exit_params: dict, prev_close_for_phase1: float, highest_close_for_phase2: float,
              qty: int, partial1_done: bool, atr_today: float, close_today: float):
    sN1 = float(exit_params['stop_loss_N1']); sN2 = float(exit_params['stop_loss_N2'])
    tP1 = float(exit_params['take_profit_N1'])

    # 阶段一: 100% -> 50%
    if (not partial1_done) and qty == 100:
        first_stop = highest_close_for_phase2 - sN1 * atr_today
        first_profit = prev_close_for_phase1 + tP1 * atr_today
        
        if close_today < first_stop:
            return ('SELL50', 50, True, '移动止损50%(防阴跌)→次日开盘')  # 标准化
        elif close_today > first_profit:
            return ('SELL50', 50, True, '爆发止盈50%(落袋)→次日开盘')   # 标准化
        return ('NOOP', qty, partial1_done, '')

    # 阶段二: 50% -> 0%
    if (qty == 50) and (partial1_done is True):
        trailing_stop_price = highest_close_for_phase2 - sN2 * atr_today
        if close_today < trailing_stop_price:
            return ('SELLALL', 0, True, '移动止损全平→次日开盘')      # 标准化
    
    return ('NOOP', qty, partial1_done, '')

def 规范化仓位状态(qty, partial1_done):
    """
    统一仓位状态到 {0, 50, 100}，并同步 partial1_done。
    业务约束：一次买入100，对应两次卖出（50+50）。
    """
    try:
        q_raw = int(float(qty))
    except Exception:
        q_raw = 0
    q = q_raw

    if q <= 0:
        q = 0
    elif q <= 50:
        q = 50
    else:
        q = 100

    if q == 0:
        p1 = False
    elif q == 50:
        p1 = True
    else:
        p1 = False

    changed = (q != q_raw) or (p1 != bool(partial1_done))
    return q, p1, changed

# =========================
# 核心：生成数据 + 信号
# =========================
def 生成连贯策略数据_by_账本(stock_code: str, df_tdx: pd.DataFrame, df_hist: pd.DataFrame, df_ledger: pd.DataFrame) -> pd.DataFrame:
    df = df_tdx.copy().sort_index()
    df = 预计算ATR(df, period=14)
    hist_sub = df_hist[df_hist['stock'] == stock_code].copy()
    need_mas = sorted({int(x) for x in pd.concat([hist_sub['short_ma'], hist_sub['long_ma']]).dropna().astype(int)})
    need_vws = sorted({int(x) for x in pd.concat([hist_sub['short_vwap'], hist_sub['long_vwap']]).dropna().astype(int)})
    if need_mas: df = 预计算移动平均线(df, need_mas)
    if need_vws: df = 预计算VWAP(df, need_vws)
    audit_cols = ['active_param_version','active_short_ma','active_long_ma','active_short_vwap','active_long_vwap','active_threshold','active_stop_loss_N1','active_stop_loss_N2','active_take_profit_N1','active_cooldown_days']
    ind_cols = [c for c in df.columns if c.endswith('日均线') or c.endswith('日VWAP')]

    open_pos = 获取未平仓记录(df_ledger, stock_code) or {}
    state = {
        'qty': int(open_pos.get('qty', 0) or 0),
        'entry_price': float(open_pos.get('entry_price', 0.0) or 0.0),
        'partial1_done': bool(open_pos.get('partial1_done', False)),
        'param': None, 'param_version_id': '',
        'signal_date': pd.to_datetime(open_pos.get('signal_date'), errors='coerce') if open_pos else pd.NaT,
        'highest_close': 0.0 
    }
    ledger_entry_dt = pd.to_datetime(open_pos.get('entry_date'), errors='coerce') if open_pos else pd.NaT
    ledger_t1_dt, _ = (None, None)

    def _取执行日冷却天数(exec_date, fallback_value):
        cooldown_days = 规范冷却天数(fallback_value)
        exec_dt = pd.to_datetime(exec_date, errors='coerce')
        if pd.isna(exec_dt):
            return cooldown_days
        p_exec = 取最新生效参数(df_hist, stock_code, exec_dt)
        if p_exec:
            cooldown_days = 规范冷却天数(p_exec.get('cooldown_days', cooldown_days), default=cooldown_days)
        return cooldown_days

    if state['qty'] > 0 and state['entry_price'] == 0.0:
        if pd.notna(ledger_entry_dt) and (ledger_entry_dt in df.index): ledger_t1_dt = ledger_entry_dt
        elif pd.notna(state['signal_date']): ledger_t1_dt, _ = 取T加1开盘价(df, state['signal_date'])
    base_entry_dt = ledger_entry_dt if pd.notna(ledger_entry_dt) else ledger_t1_dt
    if (state['qty'] > 0) and (base_entry_dt is not None) and (base_entry_dt in df.index): state['highest_close'] = state['entry_price']

    out_rows, pending = [], None
    sig_dt   = state['signal_date'] if pd.notna(state['signal_date']) else None
    effective_entry_dt = ledger_entry_dt if pd.notna(ledger_entry_dt) else (ledger_t1_dt if ledger_t1_dt is not None else None)
    cooldown_until = pd.NaT

    prev_close_val = None; prev_view_qty  = 0; idxs = df.index.to_list(); n = len(idxs)

    for i, d in enumerate(idxs):
        row = df.loc[d]
        p_today = 取最新生效参数(df_hist, stock_code, d)

        if pending and pending['exec_date'] is not None and d == pending['exec_date']:
            if pending['action'] == 'BUY':
                state['qty'] += pending['qty']; state['entry_price'] = float(row['Open']); state['partial1_done'] = False; state['highest_close'] = max(float(row['Open']), float(row['Close']))
            elif pending['action'] == 'SELL50': state['qty'] = max(0, state['qty'] - 50); state['partial1_done'] = True
            elif pending['action'] == 'SELLALL':
                state['qty'] = 0; state['partial1_done'] = True; state['param'] = None; state['param_version_id'] = ''; state['entry_price'] = 0.0; state['highest_close'] = 0.0
                cooldown_until = 计算冷却截止日(idxs, d, _取执行日冷却天数(d, pending.get('cooldown_days', DEFAULT_COOLDOWN_DAYS)))
            pending = None

        if (ledger_t1_dt is not None) and (d == ledger_t1_dt) and (state['qty'] > 0) and (state['entry_price'] == 0.0):
            state['entry_price'] = float(row['Open'])
            if state['highest_close'] == 0.0: state['highest_close'] = max(float(row['Open']), float(row['Close']))

        if state['qty'] > 0: state['highest_close'] = max(state['highest_close'], float(row['Close']))
        else: state['highest_close'] = 0.0

        sig_txt, sig_num, active = None, 0.0, {}
        in_cooldown = pd.notna(cooldown_until) and (d < cooldown_until)
        is_before_signal = (sig_dt is not None) and (d < sig_dt)
        is_before_entry = (effective_entry_dt is not None) and (d < effective_entry_dt)
        has_pos_today = (state['qty'] > 0) and (not is_before_signal) and (not is_before_entry)
        effective_qty = int(state['qty'] if has_pos_today else 0)

        if pd.notna(sig_dt) and (d == sig_dt) and (not in_cooldown):
            active = _audit_from(p_today); sig_txt, sig_num = '买入100→次日开盘', 1.0; pending = None

        if (effective_qty > 0) and p_today:
            p = p_today; active = _audit_from(p)
            atr = float(row['ATR_14']); close_today = float(row['Close'])
            prev_close_val_local = float(df['Close'].shift(1).loc[d]) if d in df.index else state['entry_price']
            
            action, _, _, desc = 今日退出判断(
                p, prev_close_val_local, state['highest_close'],
                effective_qty, state['partial1_done'], atr, close_today
            )
            
            if action == 'SELL50':
                sig_txt, sig_num = desc, (0.5 if '止盈' in desc else -0.5)
                pending = {'action':'SELL50','exec_date':idxs[i+1] if (i+1)<n else None,'qty':50}
            elif action == 'SELLALL':
                sig_txt, sig_num = desc, -0.5
                exec_date = idxs[i+1] if (i+1) < n else None
                pending = {
                    'action':'SELLALL','exec_date':exec_date,'qty':50,
                    'cooldown_days': _取执行日冷却天数(exec_date, (p_today.get('cooldown_days', DEFAULT_COOLDOWN_DAYS) if p_today else DEFAULT_COOLDOWN_DAYS))
                }
       
        if (sig_txt is None) and (effective_qty > 0) and (base_entry_dt is not None):
            held_mask = (df.index >= base_entry_dt) & (df.index <= d)
            days_held_view = int(held_mask.sum())
            if days_held_view > MAX_HOLDING_DAYS:
                avg_cost = state['entry_price']
                is_winner = (effective_qty < 100) and (float(row['Close']) > avg_cost)
                if not is_winner:
                    sig_txt = '超期(僵尸/亏损)→次日全平'
                    sig_num = 0.0
                    exec_date = idxs[i+1] if (i+1) < n else None
                    if exec_date is not None:
                        pending = {
                            'action': 'SELLALL', 'exec_date': exec_date, 'qty': effective_qty,
                            'cooldown_days': _取执行日冷却天数(exec_date, (p_today.get('cooldown_days', DEFAULT_COOLDOWN_DAYS) if p_today else DEFAULT_COOLDOWN_DAYS))
                        }

        if not active: active = _audit_from(p_today)
        cur_open = float(row['Open']); cur_close = float(row['Close'])
        pos_after = int(effective_qty); pos_before = int(prev_view_qty); entry_px = float(state['entry_price'])

        daily_profit = 0.0 if ((prev_close_val is None) or np.isnan(prev_close_val)) else _mtm_pnl(prev_close_val, cur_open, cur_close, pos_before, pos_after, 0.0)
        holding_mtm = (cur_close - entry_px) * pos_after if (pos_after > 0 and entry_px > 0) else 0.0
        holding_cost = (entry_px if (pos_after > 0 and entry_px > 0) else np.nan)

        row_out = {'Date': d, 'Open': row['Open'],'Close': row['Close'],'High': row['High'],'Low': row['Low'],'Volume': row['Volume'],
                   'ATR_14': row['ATR_14'], '信号': sig_num, '交易信号': sig_txt,
                   '每日利润': daily_profit, '仓位': pos_after, '持仓成本': holding_cost, '持仓MTM': holding_mtm}
        for c in ind_cols: row_out[c] = row.get(c)
        for c in audit_cols: row_out[c] = active.get(c) if c in active else None
        out_rows.append(row_out)
        prev_close_val = cur_close; prev_view_qty = pos_after

    res = pd.DataFrame(out_rows).set_index('Date')
    for c in ['交易信号','active_param_version']:
        if c in res.columns: res[c] = res[c].where(pd.notna(res[c]), None)
    return res

def 生成最近窗口策略数据_以策略为主(
    stock_code: str,
    df_tdx: pd.DataFrame,
    df_hist: pd.DataFrame,
    strategy_path: Path,
    today: pd.Timestamp,
    df_ledger_input: pd.DataFrame = None,
    lookback_bars: int = 250,
    strategy_cache: dict[str, pd.DataFrame] | None = None,
    aux_runtime_cache: dict | None = None,
    actual_holdings_map: dict[str, dict] | None = None,
) -> tuple[pd.DataFrame, dict, dict | None, dict | None]:
    """
    【修复版 V13】
    ★ 核心修复：买入当天 highest_close 初始化为 max(entry_price, close_today)。
    这能解决因买入当天收阴线导致的止损线过低、无法触发信号的问题。
    """
    today = pd.to_datetime(today)
    df_tdx = df_tdx.copy().sort_index()

    if today not in df_tdx.index:
        if today > df_tdx.index.max():
            # logging.warning(f"[{stock_code}] today={today.date()} 超出数据范围...")
            today = df_tdx.index.max()
        else:
            raise ValueError(f"[{stock_code}] today={today.date()} 不在 TDX 数据索引中")

    idx = df_tdx.index
    pos_today = idx.get_loc(today)
    if isinstance(pos_today, slice): pos_today = pos_today.stop - 1

    start_pos = max(0, pos_today - lookback_bars)
    window_idx = idx[start_pos:pos_today + 1]
    df_seg = df_tdx.loc[window_idx].copy()

    # 补 ATR
    if 'ATR_14' not in df_seg.columns: df_seg = 预计算ATR(df_seg, period=14)

    # 补所需均线 & VWAP (逻辑不变)
    hist_sub = df_hist[df_hist['stock'] == stock_code]
    if not hist_sub.empty:
        need_mas = sorted({int(x) for x in pd.concat([hist_sub['short_ma'], hist_sub['long_ma']]).dropna().astype(int)})
        need_vws = sorted({int(x) for x in pd.concat([hist_sub['short_vwap'], hist_sub['long_vwap']]).dropna().astype(int)})
    else:
        need_mas, need_vws = [], []

    if need_mas: df_seg = 预计算移动平均线(df_seg, need_mas)
    if need_vws: df_seg = 预计算VWAP(df_seg, need_vws)

    ind_cols = [c for c in df_seg.columns if c.endswith('日均线') or c.endswith('日VWAP')]

    # 读取策略数据
    if strategy_cache is not None and stock_code in strategy_cache:
        df_strat = _标准化策略数据(strategy_cache.get(stock_code))
    else:
        df_strat = _读取策略数据缓存(strategy_path)
    if df_strat.empty:
        df_strat = pd.DataFrame(index=df_seg.index)
    if strategy_cache is not None:
        strategy_cache[stock_code] = _合并策略缓存(strategy_cache.get(stock_code), df_strat)
    if aux_runtime_cache is None:
        aux_runtime_cache = {}

    # === 初始化状态变量 ===
    qty: int = 0
    partial1_done: bool = False
    entry_date: pd.Timestamp | pd.NaT = pd.NaT
    entry_price: float = 0.0
    highest_close: float = 0.0
    last_buy_signal_date: pd.Timestamp | pd.NaT = pd.NaT
    param_version_id: str = ''
    position_id: str = str(uuid.uuid4())[:8]
    cooldown_until: pd.Timestamp | pd.NaT = pd.NaT

    recent_warn_cutoff = today - pd.Timedelta(days=SAFE_WINDOW_DAYS)

    def _log_state_skip(event_date, message: str):
        event_dt = pd.to_datetime(event_date, errors='coerce')
        level = logging.WARNING if (pd.notna(event_dt) and event_dt >= recent_warn_cutoff) else logging.INFO
        logging.log(level, f"[{stock_code}] [{pd.to_datetime(event_date).date()}] {message}")

    def _normalize_state(reason: str):
        nonlocal qty, partial1_done, entry_date, entry_price, highest_close, last_buy_signal_date
        old_qty, old_p1 = qty, partial1_done
        qty, partial1_done, changed = 规范化仓位状态(qty, partial1_done)
        if changed:
            logging.warning(
                f"[{stock_code}] [{reason}] 检测到异常仓位状态，已规范化: "
                f"qty={old_qty}, partial1_done={old_p1} -> qty={qty}, partial1_done={partial1_done}"
            )
        if qty <= 0:
            entry_date = pd.NaT
            entry_price = 0.0
            highest_close = 0.0
            last_buy_signal_date = pd.NaT

    def _取执行日冷却天数(exec_date, fallback_value):
        cooldown_days = 规范冷却天数(fallback_value)
        exec_dt = pd.to_datetime(exec_date, errors='coerce')
        if pd.isna(exec_dt):
            return cooldown_days
        p_exec = 取最新生效参数(df_hist, stock_code, exec_dt)
        if p_exec:
            cooldown_days = 规范冷却天数(p_exec.get('cooldown_days', cooldown_days), default=cooldown_days)
        return cooldown_days

    def _set_cooldown_from_exec(exec_date, cooldown_value):
        nonlocal cooldown_until
        exec_dt = pd.to_datetime(exec_date, errors='coerce')
        if pd.isna(exec_dt):
            cooldown_until = pd.NaT
            return
        cooldown_until = 计算冷却截止日(window_idx, exec_dt, _取执行日冷却天数(exec_dt, cooldown_value))

    def _as_float(value, default: float = 0.0) -> float:
        try:
            val = pd.to_numeric(value, errors='coerce')
            if pd.isna(val):
                return default
            return float(val)
        except Exception:
            return default

    def _用当前仓位刷新校准信息(active_map: dict) -> dict:
        calibration_info = 构建持仓校准信息(
            stock_code=stock_code,
            strategy_qty=qty,
            strategy_entry_price=entry_price,
            strategy_entry_date=entry_date,
            actual_holdings_map=(actual_holdings_map or {}),
        )
        active_map.update({
            "actual_name": calibration_info.get("名称"),
            "名称": calibration_info.get("名称"),
            "strategy_holding_ratio": calibration_info.get("策略持仓"),
            "策略持仓": calibration_info.get("策略持仓"),
            "actual_holding_ratio": calibration_info.get("实际持仓"),
            "实际持仓": calibration_info.get("实际持仓"),
            "actual_holding_lots": calibration_info.get("实际持仓手数"),
            "实际持仓手数": calibration_info.get("实际持仓手数"),
            "strategy_cost_price": calibration_info.get("策略成本价"),
            "策略成本价": calibration_info.get("策略成本价"),
            "actual_cost_price": calibration_info.get("实际成本价"),
            "实际成本价": calibration_info.get("实际成本价"),
            "strategy_entry_date_ref": calibration_info.get("策略建仓日期"),
            "策略建仓日期": calibration_info.get("策略建仓日期"),
            "actual_entry_date_ref": calibration_info.get("实际建仓日期"),
            "实际建仓日期": calibration_info.get("实际建仓日期"),
            "actual_holding_note": calibration_info.get("实际持仓备注"),
            "实际持仓备注": calibration_info.get("实际持仓备注"),
            "holding_calibration_status": calibration_info.get("持仓校准状态"),
            "持仓校准状态": calibration_info.get("持仓校准状态"),
            "holding_calibration_diff": calibration_info.get("持仓差值"),
            "持仓差值": calibration_info.get("持仓差值"),
        })
        return active_map

    def _补算实际持仓最高收盘(actual_entry_dt, event_date, close_px: float) -> float:
        candidates = [close_px]
        if entry_price > 0:
            candidates.append(entry_price)
        if highest_close > 0:
            candidates.append(highest_close)
        if pd.notna(actual_entry_dt):
            mask = (df_tdx.index >= actual_entry_dt) & (df_tdx.index <= event_date)
            if mask.any():
                max_close = pd.to_numeric(df_tdx.loc[mask, 'Close'], errors='coerce').max()
                if pd.notna(max_close):
                    candidates.append(float(max_close))
        finite_vals = [float(x) for x in candidates if np.isfinite(float(x))]
        return max(finite_vals) if finite_vals else 0.0

    def _按人工实际持仓同步今日状态(event_date, close_px: float, p_today: dict | None):
        nonlocal qty, partial1_done, entry_date, entry_price, highest_close, last_buy_signal_date, param_version_id
        actual = (actual_holdings_map or {}).get(normalize_code(stock_code))
        if not actual:
            return

        actual_ratio = _as_float(actual.get('实际持仓', 0.0), 0.0)
        if actual_ratio <= 0:
            if qty > 0:
                logging.warning(
                    f"[{stock_code}] [{pd.to_datetime(event_date).date()}] 人工实际持仓=0，"
                    f"覆盖策略/账本仓位 qty={qty}，避免无仓卖出。"
                )
                qty = 0
                partial1_done = False
                entry_date = pd.NaT
                entry_price = 0.0
                highest_close = 0.0
                if p_today:
                    param_version_id = p_today.get('param_version_id', param_version_id)
                _normalize_state("SYNC_ACTUAL_FLAT_TODAY")
            return

        raw_actual_qty = max(0, int(round(actual_ratio * 100)))
        actual_qty, actual_partial1, _ = 规范化仓位状态(raw_actual_qty, raw_actual_qty <= 50)
        actual_cost = _as_float(actual.get('成本价'), 0.0)
        actual_entry_dt = pd.to_datetime(actual.get('建仓日期'), errors='coerce')

        if qty != actual_qty:
            logging.warning(
                f"[{stock_code}] [{pd.to_datetime(event_date).date()}] 人工实际持仓接管今日状态: "
                f"策略/账本 qty={qty} -> 实际 qty={actual_qty}。"
            )

        qty = actual_qty
        partial1_done = actual_partial1
        if actual_cost > 0:
            entry_price = actual_cost
        elif entry_price <= 0:
            entry_price = close_px
        if pd.notna(actual_entry_dt):
            entry_date = actual_entry_dt
        elif pd.isna(entry_date):
            entry_date = pd.to_datetime(event_date)
        if pd.isna(last_buy_signal_date):
            last_buy_signal_date = entry_date
        if p_today:
            param_version_id = p_today.get('param_version_id', param_version_id)
        highest_close = _补算实际持仓最高收盘(entry_date, event_date, close_px)
        _normalize_state("SYNC_ACTUAL_TODAY")

    # 旧逻辑：尝试从账本恢复“很久以前”的持仓
    if df_ledger_input is not None and not df_ledger_input.empty:
        real_pos = 获取未平仓记录(df_ledger_input, stock_code)
        if real_pos:
            l_qty = int(float(real_pos.get('qty', 0)))
            l_date = pd.to_datetime(real_pos.get('entry_date'))
            window_start_date = df_seg.index[0]
            if l_qty > 0 and pd.notna(l_date) and l_date < window_start_date:
                qty = l_qty
                entry_price = float(real_pos.get('entry_price', 0.0))
                entry_date = l_date
                partial1_done = bool(real_pos.get('partial1_done', False))
                position_id = real_pos.get('position_id', position_id)
                param_version_id = real_pos.get('param_version_id', '')
                ledger_hc = float(real_pos.get('highest_close', 0.0) or 0.0)
                highest_close = 计算持仓最高收盘(
                    df_tdx, l_date, window_start_date,
                    entry_price=entry_price,
                    prior_highest=ledger_hc,
                )
                _normalize_state("INIT_FROM_LEDGER")

    pending: dict | None = None
    out_rows: list[dict] = []
    prev_close: float | None = None
    prev_qty: int = qty

    todays_order: dict | None = None
    todays_signal_row: dict | None = None

    for d in window_idx:
        row = df_seg.loc[d]
        open_px = float(row['Open'])
        close_px = float(row['Close'])
        atr_today = float(row.get('ATR_14', np.nan))

        p_today = 取最新生效参数(df_hist, stock_code, d)
        # 新参数立即接管旧仓位：持仓时，把版本号同步为当天生效版本（用于账本展示/审计）
        if qty > 0 and p_today:
            param_version_id = p_today.get('param_version_id', param_version_id)

        active = _audit_from(p_today) if p_today else {}

        aux_permission = None
        if AUX_V2_ENABLED and d == today:
            # 辅助层只在 today 评估，避免历史回放阶段重复重建全市场 AQI。
            aux_partial_df = pd.DataFrame(out_rows)
            if not aux_partial_df.empty:
                aux_partial_df = _标准化策略数据(aux_partial_df)
            aux_strategy_df = _合并策略缓存(df_strat, aux_partial_df)
            if strategy_cache is not None:
                strategy_cache[stock_code] = aux_strategy_df
            aux_runtime_cache.setdefault("global_aqi", {}).pop(d.strftime("%Y-%m-%d"), None)
            aux_permission = _评估右侧辅助许可(
                stock_code=stock_code,
                strategy_df=aux_strategy_df,
                asof_date=d,
                strategy_cache=(strategy_cache or {stock_code: aux_strategy_df}),
                aux_runtime_cache=aux_runtime_cache,
            )
        if aux_permission:
            aux_ind = aux_permission["indicators"]
            active.update({
                "aux_permission_state": aux_permission["final_state"],
                "aux_permission_score": aux_permission["weighted_score"],
                "aux_permission_comment": aux_permission["comment"],
                "aux_policy_version": aux_permission.get("policy_version", ""),
                "aux_aqi_red": bool(aux_permission.get("aqi_red", False)),
                "aux_efr_rfr_dual_red": bool(aux_permission.get("efr_rfr_dual_red", False)),
                "aux_hard_block_triggered": bool(aux_permission.get("hard_block_triggered", False)),
                "aux_aqi_red_relaxed_open": bool(aux_permission.get("aqi_red_relaxed_open", False)),
                "aux_block_reason_code": aux_permission.get("block_reason_code", ""),
                "辅助状态": aux_permission["final_state"],
                "辅助分数": aux_permission["weighted_score"],
                "辅助备注": aux_permission["comment"],
                "辅助策略版本": aux_permission.get("policy_version", ""),
                "AQI红": bool(aux_permission.get("aqi_red", False)),
                "双红硬拦截": bool(aux_permission.get("efr_rfr_dual_red", False)),
                "AQI红放宽开仓": bool(aux_permission.get("aqi_red_relaxed_open", False)),
                "辅助拦截原因": aux_permission.get("block_reason_code", ""),
                "aux_aqi_state": aux_ind["action_quality_index"]["state"],
                "aux_aqi_raw": aux_ind["action_quality_index"]["raw_value"],
                "aux_aqi_sample": aux_ind["action_quality_index"]["sample_size"],
                "AQI": aux_ind["action_quality_index"]["state"],
                "aux_efr_state": aux_ind["followthrough_rate"]["state"],
                "aux_efr_raw": aux_ind["followthrough_rate"]["raw_value"],
                "aux_efr_sample": aux_ind["followthrough_rate"]["sample_size"],
                "EFR": aux_ind["followthrough_rate"]["state"],
                "aux_rfr_state": aux_ind["false_rebound_rate"]["state"],
                "aux_rfr_raw": aux_ind["false_rebound_rate"]["raw_value"],
                "aux_rfr_sample": aux_ind["false_rebound_rate"]["sample_size"],
                "RFR": aux_ind["false_rebound_rate"]["state"],
            })
        do_log = DEBUG_VERBOSE_ALL or (stock_code in DEBUG_STOCKS) or (qty > 0)

        if do_log:
            log_ctx(logging.DEBUG, stock_code, d,
                    event="DAILY_SNAPSHOT",
                    qty=int(qty),
                    partial1_done=bool(partial1_done),
                    entry_price=float(entry_price or 0.0),
                    highest_close=float(highest_close or 0.0),
                    open=float(open_px), close=float(close_px),
                    atr=float(atr_today) if not np.isnan(atr_today) else None,
                    param_ver=(p_today.get("param_version_id", "") if p_today else None),
                    sN1=(float(p_today.get("stop_loss_N1", np.nan)) if p_today else None),
                    sN2=(float(p_today.get("stop_loss_N2", np.nan)) if p_today else None),
                    cooldown_until=(cooldown_until.strftime('%Y-%m-%d') if pd.notna(cooldown_until) else None))

        # === ★★★ 修复逻辑1：计算当日同步账本 ★★★
        if d == today and df_ledger_input is not None:
            real_pos = 获取未平仓记录(df_ledger_input, stock_code)
            if real_pos:
                l_qty = int(float(real_pos.get('qty', 0)))
                actual = (actual_holdings_map or {}).get(normalize_code(stock_code), {})
                actual_ratio = float(actual.get('实际持仓', 0.0) or 0.0)
                stale_open_ledger = (l_qty > 0 and qty <= 0 and actual_ratio <= 0)

                if stale_open_ledger:
                    logging.warning(
                        f"[{stock_code}] 账本存在 OPEN qty={l_qty}，但策略回放与人工持仓均为空仓，"
                        "跳过账本强制同步，等待本轮输出覆盖旧账本。"
                    )
                elif l_qty > 0:
                    if qty != l_qty:
                        # logging.info(f"[{stock_code}] 🔧 同步账本: 策略Qty {qty} -> 账本Qty {l_qty}")
                        qty = l_qty
                        entry_price = float(real_pos.get('entry_price', 0.0))
                        entry_date = pd.to_datetime(real_pos.get('entry_date'))
                        partial1_done = bool(real_pos.get('partial1_done', False))
                        param_version_id = real_pos.get('param_version_id', param_version_id)

                        # 补算 highest_close：旧持仓可能早于最近窗口，必须回看完整 TDX。
                        ledger_hc = float(real_pos.get('highest_close', 0.0) or 0.0)
                        highest_close = 计算持仓最高收盘(
                            df_tdx, entry_date, d,
                            entry_price=entry_price,
                            prior_highest=ledger_hc,
                        )

                    # ★★★ 核心修复：确保 highest_close 至少不低于成本价！
                    ledger_hc = float(real_pos.get('highest_close', 0.0) or 0.0)
                    if ledger_hc > 0: highest_close = max(highest_close, ledger_hc)
                    highest_close = max(highest_close, entry_price)
                    highest_close = max(highest_close, close_px)
                    _normalize_state("SYNC_LEDGER_TODAY")

        # === 先执行 T+1 到期的 pending 订单 ===
        if pending is not None and pending.get('exec_date') == d:
            act = pending.get('action', '').upper()
            if act == 'BUY':
                buy_qty = int(pending.get('qty', 0) or 0)
                if qty > 0:
                    _log_state_skip(d, f"忽略无效BUY执行：当前已有仓位 qty={qty}")
                else:
                    qty = buy_qty
                    entry_date = d
                    entry_price = open_px
                    # ★★★ 核心修复：买入当天，最高收盘价初始化为 max(成本, 收盘)
                    highest_close = max(entry_price, close_px)
                    partial1_done = False
                    last_buy_signal_date = pending.get('signal_date', d - BDay(1))
                    if p_today and not param_version_id:
                        param_version_id = p_today.get('param_version_id', '')
                    
                    # 修复：优先使用 pending 携带的版本号，其次再用当日生效版本
                    _pv = pending.get('param_version_id', '')
                    if _pv:
                        param_version_id = _pv
                    elif p_today:
                        param_version_id = p_today.get('param_version_id', param_version_id)

            elif act == 'SELL50':
                if qty < 100:
                    _log_state_skip(d, f"忽略无效SELL50执行：当前 qty={qty}")
                else:
                    sell_qty = int(pending.get('qty', 0) or 0)
                    sell_qty = min(qty, sell_qty)
                    qty -= sell_qty
                    partial1_done = True
                    if qty <= 0:
                        partial1_done = False
                        entry_date = pd.NaT; entry_price = 0.0; highest_close = 0.0
            elif act == 'SELLALL':
                if qty <= 0:
                    _log_state_skip(d, "忽略无效SELLALL执行：当前无仓位")
                else:
                    qty = 0; partial1_done = False
                    entry_date = pd.NaT; entry_price = 0.0; highest_close = 0.0
                    _set_cooldown_from_exec(d, pending.get('cooldown_days', DEFAULT_COOLDOWN_DAYS))
            _normalize_state("EXEC_PENDING")
            # 新参数立即接管旧仓位（含“跨月买入执行日”场景）
            if qty > 0 and p_today:
                param_version_id = p_today.get('param_version_id', param_version_id)
            pending = None

        if d == today:
            _按人工实际持仓同步今日状态(d, close_px, p_today)

        # === 更新最高收盘价 ===
        if qty > 0: highest_close = max(highest_close, close_px)
        else: highest_close = 0.0
        in_cooldown = pd.notna(cooldown_until) and (d < cooldown_until)

        sig_txt: str | None = None
        sig_num: float = 0.0

        # ----------------------------
        # 1) d < today: 回放历史
        # ----------------------------
        if d < today:
            if (d in df_strat.index) and ('交易信号' in df_strat.columns):
                raw_sig = df_strat.at[d, '交易信号']
                sig_txt = str(raw_sig).strip() if isinstance(raw_sig, str) and raw_sig.strip() != '' else None

            # =========================
            # 回放审计：理论应触发，但策略文件没写信号 -> WARNING
            # =========================
            # 只审计安全窗口内的历史（避免 2025-09 这种老历史刷屏）
            min_audit_date = today - pd.Timedelta(days=SAFE_WINDOW_DAYS)
            if DEBUG_AUDIT_MISMATCH and (d >= min_audit_date) and (qty > 0) and p_today and (not np.isnan(atr_today)):
                # prev_close 是上一日 close（你在循环末尾会更新 prev_close）
                prev_close_for_phase1 = prev_close if (prev_close is not None and not np.isnan(prev_close)) else entry_price

                exp_action, _, _, exp_desc = 今日退出判断(
                    p_today, prev_close_for_phase1, highest_close, qty, partial1_done, atr_today, close_px
                )

                # 只有“应触发卖出”才告警
                if exp_action in ("SELL50", "SELLALL"):
                    # 策略文件里没信号，或信号不包含卖出关键词
                    no_sell_sig = (not sig_txt) or (not any(k in str(sig_txt) for k in ["止损", "止盈", "卖出", "全平", "清仓", "超期"]))
                    if no_sell_sig:
                        sN1 = float(p_today.get("stop_loss_N1", 1.0))
                        sN2 = float(p_today.get("stop_loss_N2", 1.0))
                        first_stop = highest_close - sN1 * atr_today
                        trail_stop = highest_close - sN2 * atr_today

                        # --- 窗口内自动补齐缺失卖出信号（可用 PATCH_MISSING_EXIT=0 关闭） ---
                        if PATCH_MISSING_EXIT:
                            exec_date = 下一个交易日(df_seg.index, d)
                            if exec_date is not None:
                                if exp_action == "SELL50":
                                    pending = {'action': 'SELL50', 'exec_date': exec_date, 'qty': 50}
                                    sig_txt = exp_desc
                                    sig_num = 0.5 if any(k in exp_desc for k in ['止盈', '爆发止盈']) else -0.5
                                else:  # SELLALL
                                    pending = {
                                        'action': 'SELLALL', 'exec_date': exec_date, 'qty': qty,
                                        'cooldown_days': _取执行日冷却天数(exec_date, (p_today.get('cooldown_days', DEFAULT_COOLDOWN_DAYS) if p_today else DEFAULT_COOLDOWN_DAYS))
                                    }
                                    sig_txt = exp_desc
                                    sig_num = -0.5
                                log_ctx(logging.WARNING, stock_code, d,
                                        event="AUDIT_PATCHED_EXIT",
                                        strategy_sig=str(sig_txt),
                                        expected_action=exp_action,
                                        expected_desc=exp_desc,
                                        close=float(close_px),
                                        atr=float(atr_today),
                                        highest_close=float(highest_close),
                                        first_stop=float(first_stop),
                                        trail_stop=float(trail_stop),
                                        entry_price=float(entry_price or 0.0),
                                        partial1_done=bool(partial1_done),
                                        param_ver=p_today.get("param_version_id", ""))
                        else:
                            log_ctx(logging.WARNING, stock_code, d,
                                    event="AUDIT_MISMATCH_EXIT",
                                    strategy_sig=str(sig_txt),
                                    expected_action=exp_action,
                                    expected_desc=exp_desc,
                                    close=float(close_px),
                                    atr=float(atr_today),
                                    highest_close=float(highest_close),
                                    first_stop=float(first_stop),
                                    trail_stop=float(trail_stop),
                                    entry_price=float(entry_price or 0.0),
                                    partial1_done=bool(partial1_done),
                                    param_ver=p_today.get("param_version_id", ""))

            if sig_txt:
                raw_sig_num = 0.0
                if (d in df_strat.index) and ('信号' in df_strat.columns):
                    try:
                        raw_sig_num = float(pd.to_numeric(df_strat.at[d, '信号'], errors='coerce') or 0.0)
                    except Exception:
                        raw_sig_num = 0.0
                if '买入100' in sig_txt:
                    if qty != 0:
                        _log_state_skip(d, f"历史回放忽略无效买入信号：当前 qty={qty}")
                        # 保留原策略文件中的历史信号展示，但不再转成 pending 委托。
                        sig_num = raw_sig_num
                    elif in_cooldown:
                        logging.info(f"[{stock_code}] [{d.date()}] 历史回放买入信号因冷却期被忽略，cooldown_until={cooldown_until.date()}")
                        sig_txt = None
                        sig_num = 0.0
                    else:
                        exec_date = 下一个交易日(df_seg.index, d)
                        if exec_date is not None:
                            pv = None
                            if 'active_param_version' in df_strat.columns:
                                pv = df_strat.at[d, 'active_param_version']
                            pending = {
                                'action': 'BUY', 'exec_date': exec_date, 'qty': 100, 'signal_date': d,
                                'param_version_id': pv or (p_today.get('param_version_id', '') if p_today else '')
                            }
                        sig_num = 1.0
                elif any(k in sig_txt for k in ['第一次', '止损50%', '止盈50%', '移动止损50%', '爆发止盈', '卖出50%']):
                    if qty != 100:
                        _log_state_skip(d, f"历史回放忽略无效SELL50信号：当前 qty={qty}")
                        sig_num = raw_sig_num
                    else:
                        exec_date = 下一个交易日(df_seg.index, d)
                        if exec_date is not None:
                            pending = {'action': 'SELL50', 'exec_date': exec_date, 'qty': 50}
                        # 止盈记正，止损记负（便于后续统计/可视化）
                        sig_num = 0.5 if any(k in sig_txt for k in ['止盈', '爆发止盈']) else -0.5
                elif any(k in sig_txt for k in ['第二次', '全平', '超期', '移动止损全平', '清仓']):
                    if qty <= 0:
                        _log_state_skip(d, "历史回放忽略无效SELLALL信号：当前无仓位")
                        sig_num = raw_sig_num
                    else:
                        exec_date = 下一个交易日(df_seg.index, d)
                        if exec_date is not None:
                            pending = {
                                'action': 'SELLALL', 'exec_date': exec_date, 'qty': qty,
                                'cooldown_days': _取执行日冷却天数(exec_date, (p_today.get('cooldown_days', DEFAULT_COOLDOWN_DAYS) if p_today else DEFAULT_COOLDOWN_DAYS))
                            }
                        sig_num = -0.5

        # ----------------------------
        # 2) d == today: 生成新信号
        # ----------------------------
        else:
            if qty > 0 and p_today:
                if prev_close is not None and not np.isnan(prev_close): prev_close_for_phase1 = prev_close
                else: prev_close_for_phase1 = entry_price

                if isinstance(entry_date, pd.Timestamp) and not pd.isna(entry_date):
                    held_mask = (df_seg.index >= entry_date) & (df_seg.index <= d)
                    held_days = int(held_mask.sum())
                else: held_days = 0

                is_winner = (qty < 100) and (entry_price > 0.0) and (close_px > entry_price)

                action, new_qty, new_p1, desc = 'NOOP', qty, partial1_done, ''
                if (held_days > MAX_HOLDING_DAYS) and (not is_winner):
                    action, new_qty, new_p1, desc = ('SELLALL', 0, True, '超期(僵尸/亏损)→次日全平')
                else:
                    # ==========================================
                    # 🛑 【调试埋点区域】开始
                    # ==========================================
                    if DEBUG_TRAP_ENABLED:
                        trap_stock_ok = (not DEBUG_TRAP_STOCKS) or (stock_code in DEBUG_TRAP_STOCKS)
                        trap_date_ok  = (not DEBUG_TRAP_DATE) or (d.strftime('%Y-%m-%d') == DEBUG_TRAP_DATE)
                        if trap_stock_ok and trap_date_ok:
                            _sN1 = float(p_today.get('stop_loss_N1', 1.0)) if p_today else np.nan
                            _stop_line = None
                            if p_today and (not np.isnan(atr_today)):
                                _stop_line = float(highest_close) - float(_sN1) * float(atr_today)
                            log_ctx(logging.WARNING, stock_code, d,
                                    event="DEBUG_TRAP",
                                    qty=int(qty),
                                    entry_price=float(entry_price or 0.0),
                                    highest_close=float(highest_close or 0.0),
                                    close=float(close_px),
                                    atr=(float(atr_today) if not np.isnan(atr_today) else None),
                                    sN1=(_sN1 if not np.isnan(_sN1) else None),
                                    stop_line=_stop_line,
                                    hit=(bool(close_px < _stop_line) if _stop_line is not None else None),
                                    param_ver=(p_today.get("param_version_id", "") if p_today else None))
                    # ==========================================
                    # 🛑 【调试埋点区域】结束
                    # ==========================================
                    action, new_qty, new_p1, desc = 今日退出判断(
                        p_today, prev_close_for_phase1, highest_close, qty, partial1_done, atr_today, close_px
                    )

                if action != 'NOOP':
                    exec_date = 下一个交易日(df_seg.index, d)
                    if exec_date is not None:
                        cooldown_days_effective = _取执行日冷却天数(exec_date, (p_today.get('cooldown_days', DEFAULT_COOLDOWN_DAYS) if p_today else DEFAULT_COOLDOWN_DAYS))
                        todays_order = {
                            'trade_date': d.strftime('%Y-%m-%d'),
                            'exec_date': exec_date.strftime('%Y-%m-%d'),
                            'stock': stock_code,
                            'action': action,
                            'qty': (50 if action == 'SELL50' else qty),
                            'price_type': 'OPEN_T+1',
                            'comment': desc + (f" | ver={p_today.get('param_version_id', '')}" if p_today else '') +
                                       (f" | cooldown={cooldown_days_effective}" if action == 'SELLALL' else '')
                        }
                        sig_txt = desc
                        sig_num = 0.5 if (action == 'SELL50' and any(k in desc for k in ['止盈', '爆发止盈'])) else -0.5
                    else:
                        # >>> 防吞信号：记录信号，但不出委托（避免“信号第二天才出现”）
                        sig_txt = desc + "（⚠无T+1日，未生成委托）"
                        sig_num = 0.5 if (action == 'SELL50' and any(k in desc for k in ['止盈', '爆发止盈'])) else -0.5
                        logging.warning(f"[{stock_code}] 信号触发但无法计算次日交易日，已记录不出委托: {d.date()} | {desc}")

            if (sig_txt is None) and (qty == 0):
                entry_params = p_today
                if entry_params:
                    need_mas_today = [int(entry_params['short_ma']), int(entry_params['long_ma'])]
                    need_vws_today = [int(entry_params['short_vwap']), int(entry_params['long_vwap'])]
                    ma_vals = {f'{p}日均线': float(df_seg.at[d, f'{p}日均线']) for p in need_mas_today if f'{p}日均线' in df_seg.columns}
                    vwap_vals = {f'{p}日VWAP': float(df_seg.at[d, f'{p}日VWAP']) for p in need_vws_today if f'{p}日VWAP' in df_seg.columns}

                    if 今日入场判断(entry_params, ma_vals, vwap_vals):
                        if in_cooldown:
                            logging.info(f"[{stock_code}] [{d.date()}] 命中买入条件但仍在冷却期，跳过开仓: cooldown_until={cooldown_until.date()}")
                        elif aux_permission is not None and not aux_permission.get("allow_new_open", True):
                            sig_txt = f'辅助层拦截开仓({aux_permission.get("decision_label", aux_permission.get("comment", "wait"))})'
                            sig_num = 0.2
                            logging.info(
                                f"[{stock_code}] [{d.date()}] 命中右侧开仓条件，但被辅助层拦截: "
                                f"state={aux_permission.get('final_state')} | decision={aux_permission.get('decision_label')} "
                                f"| reason_code={aux_permission.get('block_reason_code')} | comment={aux_permission.get('comment')}"
                            )
                        else:
                            exec_date = 下一个交易日(df_seg.index, d)
                            if exec_date is not None:
                                todays_order = {
                                    'trade_date': d.strftime('%Y-%m-%d'),
                                    'exec_date': exec_date.strftime('%Y-%m-%d'),
                                    'stock': stock_code, 'action': 'BUY', 'qty': 100, 'price_type': 'OPEN_T+1',
                                    'comment': (
                                        f'买入100→次日开盘 | ver={entry_params.get("param_version_id", "")}'
                                        + (
                                            f" | aux={aux_permission.get('final_state')}:{aux_permission.get('comment')}"
                                            f" | policy={aux_permission.get('policy_version', '')}"
                                            f" | relaxed={int(bool(aux_permission.get('aqi_red_relaxed_open', False)))}"
                                            f" | dual_red={int(bool(aux_permission.get('efr_rfr_dual_red', False)))}"
                                            if aux_permission is not None else ""
                                        )
                                    )
                                }
                                sig_txt = '买入100→次日开盘'
                                sig_num = 1.0
                            else:
                                # >>> 防吞信号：记录信号，但不出委托
                                sig_txt = '买入100→次日开盘（⚠无T+1日，未生成委托）'
                                sig_num = 1.0
                                logging.warning(f"[{stock_code}] 买入信号触发但无法计算次日交易日，已记录不出委托: {d.date()}")

        active = _用当前仓位刷新校准信息(active)

        # === 计算利润 ===
        pos_after = qty
        if prev_close is None or np.isnan(prev_close): daily_profit = 0.0
        else: daily_profit = _mtm_pnl(prev_close, open_px, close_px, prev_qty, pos_after)
        holding_mtm = (close_px - entry_price) * pos_after if (pos_after > 0 and entry_price > 0) else 0.0
        holding_cost = (entry_price if (pos_after > 0 and entry_price > 0) else np.nan)

        row_out = {
            'Date': d, 'Open': open_px, 'Close': close_px, 'High': float(row['High']), 'Low': float(row['Low']), 'Volume': float(row['Volume']),
            'ATR_14': atr_today, '信号': sig_num, '交易信号': sig_txt,
            '每日利润': daily_profit, '仓位': pos_after, '持仓成本': holding_cost, '持仓MTM': holding_mtm,
        }
        for c in ind_cols: row_out[c] = row.get(c)
        for k, v in active.items(): row_out[k] = v
        out_rows.append(row_out)
        prev_close = close_px; prev_qty = pos_after

    window_df = pd.DataFrame(out_rows).set_index('Date')
    if window_df.index.name is None: window_df.index.name = 'Date'

    if today in window_df.index:
        r = window_df.loc[today]
        sig_val = r.get('交易信号') if isinstance(r, pd.Series) else None
        if isinstance(sig_val, str) and sig_val.strip() != '':
            todays_signal_row = {
                'date': today.strftime('%Y-%m-%d'), 'stock': stock_code, 'signal': sig_val,
                'close': float(r['Close']), 'active_ver': r.get('active_param_version', ''),
                'aux_permission_state': r.get('aux_permission_state', ''),
                'aux_permission_score': r.get('aux_permission_score', np.nan),
                'aux_permission_comment': r.get('aux_permission_comment', ''),
                'aux_policy_version': r.get('aux_policy_version', ''),
                'aux_aqi_red': r.get('aux_aqi_red', False),
                'aux_efr_rfr_dual_red': r.get('aux_efr_rfr_dual_red', False),
                'aux_hard_block_triggered': r.get('aux_hard_block_triggered', False),
                'aux_aqi_red_relaxed_open': r.get('aux_aqi_red_relaxed_open', False),
                'aux_block_reason_code': r.get('aux_block_reason_code', ''),
                'aux_aqi_state': r.get('aux_aqi_state', ''),
                'aux_efr_state': r.get('aux_efr_state', ''),
                'aux_rfr_state': r.get('aux_rfr_state', ''),
                'strategy_holding_ratio': r.get('strategy_holding_ratio', np.nan),
                'actual_holding_ratio': r.get('actual_holding_ratio', np.nan),
                'holding_calibration_status': r.get('holding_calibration_status', ''),
                '名称': r.get('名称', r.get('actual_name', '')),
                '策略持仓': r.get('策略持仓', r.get('strategy_holding_ratio', np.nan)),
                '实际持仓': r.get('实际持仓', r.get('actual_holding_ratio', np.nan)),
                '实际持仓手数': r.get('实际持仓手数', r.get('actual_holding_lots', np.nan)),
                '策略成本价': r.get('策略成本价', r.get('strategy_cost_price', np.nan)),
                '实际成本价': r.get('实际成本价', r.get('actual_cost_price', np.nan)),
                '策略建仓日期': r.get('策略建仓日期', r.get('strategy_entry_date_ref', '')),
                '实际建仓日期': r.get('实际建仓日期', r.get('actual_entry_date_ref', '')),
                '实际持仓备注': r.get('实际持仓备注', r.get('actual_holding_note', '')),
                '持仓校准状态': r.get('持仓校准状态', r.get('holding_calibration_status', '')),
                '持仓差值': r.get('持仓差值', r.get('holding_calibration_diff', np.nan)),
                '辅助状态': r.get('辅助状态', r.get('aux_permission_state', '')),
                '辅助分数': r.get('辅助分数', r.get('aux_permission_score', np.nan)),
                '辅助备注': r.get('辅助备注', r.get('aux_permission_comment', '')),
                'AQI': r.get('AQI', r.get('aux_aqi_state', '')),
                'EFR': r.get('EFR', r.get('aux_efr_state', '')),
                'RFR': r.get('RFR', r.get('aux_rfr_state', '')),
                '辅助策略版本': r.get('aux_policy_version', ''),
                'AQI红': r.get('aux_aqi_red', False),
                '双红硬拦截': r.get('aux_efr_rfr_dual_red', False),
                'AQI红放宽开仓': r.get('aux_aqi_red_relaxed_open', False),
                '辅助拦截原因': r.get('aux_block_reason_code', ''),
            }

    state_today = {
        'qty': int(qty), 'partial1_done': bool(partial1_done), 'entry_date': entry_date,
        'entry_price': float(entry_price) if entry_price else 0.0,
        'highest_close': float(highest_close) if highest_close else 0.0,
        'signal_date': last_buy_signal_date, 'param_version_id': param_version_id,
        'cooldown_until': cooldown_until,
    }
    return window_df, state_today, todays_order, todays_signal_row
# =========================
# 缺失函数补全
# =========================
def 添加净值曲线和回撤列(df: pd.DataFrame, base_qty: float = 100.0) -> tuple[pd.DataFrame, dict]:
    if df is None or df.empty: return df, {}
    res = df.copy()
    if '每日利润' not in res.columns: res['每日利润'] = 0.0
    if '仓位' not in res.columns: res['仓位'] = 0
    res['每日利润'] = pd.to_numeric(res['每日利润'], errors='coerce').fillna(0.0)
    res['仓位'] = pd.to_numeric(res['仓位'], errors='coerce').fillna(0)
    
    pnl = res['每日利润'].cumsum()
    pos = res['仓位']
    base_capital = 1.0
    if (pos > 0).any():
        first_pos_date = pos[pos > 0].index[0]
        try:
            first_close = float(res.at[first_pos_date, 'Close'])
            base_capital = abs(first_close * base_qty)
        except: base_capital = 1.0
    if base_capital <= 0: base_capital = 1.0
    
    net = 1.0 + pnl / base_capital
    res['累计收益'] = pnl; res['净值'] = net
    roll_max = net.cummax(); dd = net / roll_max - 1.0; res['回撤'] = dd
    
    metrics = {
        'start_date': res.index.min().strftime('%Y-%m-%d'),
        'end_date': res.index.max().strftime('%Y-%m-%d'),
        'base_capital': float(base_capital),
        'final_net': float(net.iloc[-1]),
        'trading_days': int(net.notna().sum()),
        'max_drawdown': float(dd.min()) if dd.notna().any() else 0.0,
        'total_return': 0.0, 'annual_return': 0.0, 'sharpe': 0.0, 'win_rate': 0.0, 'avg_holding_days': 0.0, 'num_trades': 0,
    }
    
    if metrics['trading_days'] >= 2:
        base_nv = float(net.iloc[0]); final_nv = float(net.iloc[-1]); total_ret = final_nv / base_nv - 1.0
        metrics['total_return'] = float(total_ret); metrics['final_net'] = final_nv
        n = metrics['trading_days']; years = max(n / 252.0, 1.0 / 252.0)
        metrics['annual_return'] = float((1.0 + total_ret) ** (1.0 / years) - 1.0)
        
    daily_ret = net.pct_change().dropna()
    if len(daily_ret) >= 2 and daily_ret.std() > 0: 
        metrics['sharpe'] = float(daily_ret.mean() / daily_ret.std() * np.sqrt(252.0))
    
    # 统计胜率
    trade_list = []; pos_series = res['仓位'].fillna(0); pos_prev = pos_series.shift(1).fillna(0)
    open_idx = None
    for dt in res.index:
        p_prev, p_now = pos_prev.loc[dt], pos_series.loc[dt]
        if (open_idx is None) and (p_prev <= 0) and (p_now > 0): open_idx = dt
        elif (open_idx is not None) and (p_prev > 0) and (p_now <= 0): trade_list.append((open_idx, dt)); open_idx = None
    
    trade_returns = []; holding_days_list = []
    for s, e in trade_list:
        try: nv_s, nv_e = float(net.loc[s]), float(net.loc[e])
        except: continue
        if nv_s > 0: trade_returns.append(nv_e / nv_s - 1.0); holding_days_list.append(len(res.loc[s:e]))
    
    if trade_returns:
        metrics['win_rate'] = float((np.array(trade_returns) > 0).mean())
        metrics['avg_holding_days'] = float(np.mean(holding_days_list))
        metrics['num_trades'] = int(len(trade_returns))
    
    res['策略年化收益率'] = np.nan; res['策略最大回撤'] = np.nan; res['策略夏普比率'] = np.nan; res['策略胜率'] = np.nan; res['平均持仓天数'] = np.nan
    if not res.empty:
        last = res.index[-1]
        res.at[last, '策略年化收益率'] = metrics['annual_return']
        res.at[last, '策略最大回撤'] = metrics['max_drawdown']
        res.at[last, '策略夏普比率'] = metrics['sharpe']
        res.at[last, '策略胜率'] = metrics['win_rate']
        res.at[last, '平均持仓天数'] = metrics['avg_holding_days']
    return res, metrics

def 安全追加写入策略数据(
    xlsx_path: Path,
    new_df: pd.DataFrame,
    overwrite_cols=None, 
    lock_layout_to_existing: bool = True
):
    """
    【修复版 V13】智能写入：
    1. 保护深层历史：不修改早于 'min_safe_date' 的数据。
    2. 修复近期数据：对于 'min_safe_date' 之后的数据，以 new_df 为准进行覆盖（修复信号）。
    """
    xlsx_path = Path(xlsx_path)
    new_df = new_df.copy()
    if new_df.index.name is None: new_df.index.name = 'Date'
    new_df.index = pd.to_datetime(new_df.index)

    # === 安全阀设定 ===
    latest_date_in_new = new_df.index.max()
    min_safe_date = latest_date_in_new - pd.Timedelta(days=SAFE_WINDOW_DAYS)

    if xlsx_path.exists():
        try:
            old = pd.read_excel(xlsx_path, index_col=0)
            old.index = pd.to_datetime(old.index)
            
            if old.empty:
                out = new_df.copy()
            else:
                # 1. 切分点：以 min_safe_date 为界，保留老数据中“足够老”的部分
                old_safe_part = old[old.index < min_safe_date].copy()
                
                # 2. 截取新数据：只取“安全阀”日期之后的部分
                new_update_part = new_df[new_df.index >= min_safe_date].copy()
                
                logging.info(f"💾 [{xlsx_path.stem}] 智能写入: 保留 {min_safe_date.date()} 之前的历史，覆盖更新之后的 {len(new_update_part)} 条记录。")

                # 3. 对齐列
                combined_cols = list(old_safe_part.columns) 
                for c in new_update_part.columns:
                    if c not in combined_cols: combined_cols.append(c)
                
                old_safe_part = old_safe_part.reindex(columns=combined_cols)
                new_update_part = new_update_part.reindex(columns=combined_cols)
                
                # 4. 拼接
                out = pd.concat([old_safe_part, new_update_part], axis=0).sort_index()
                
        except Exception as e:
            logging.error(f"读取旧文件失败，将直接保存新数据: {e}")
            out = new_df
    else:
        out = new_df.copy()
    
    # 整理列顺序
    preferred_order = [
        'Date','Close','High','Low','Open','Volume','交易信号','每日利润','仓位','持仓成本','持仓MTM','ATR_14','信号',
        '名称','策略持仓','实际持仓','实际持仓手数','策略成本价','实际成本价',
        '策略建仓日期','实际建仓日期','实际持仓备注','持仓校准状态','持仓差值',
        '辅助状态','辅助分数','AQI','EFR','RFR','辅助备注',
        '辅助策略版本','AQI红','双红硬拦截','AQI红放宽开仓','辅助拦截原因',
        'actual_name','strategy_holding_ratio','actual_holding_ratio','actual_holding_lots',
        'strategy_cost_price','actual_cost_price','strategy_entry_date_ref','actual_entry_date_ref',
        'actual_holding_note','holding_calibration_status','holding_calibration_diff',
        'aux_permission_state','aux_permission_score','aux_permission_comment',
        'aux_policy_version','aux_aqi_red','aux_efr_rfr_dual_red',
        'aux_hard_block_triggered','aux_aqi_red_relaxed_open','aux_block_reason_code',
        'aux_aqi_state','aux_aqi_raw','aux_aqi_sample',
        'aux_efr_state','aux_efr_raw','aux_efr_sample',
        'aux_rfr_state','aux_rfr_raw','aux_rfr_sample',
    ]
    curr_cols = out.columns.tolist()
    head = [c for c in preferred_order if c in curr_cols]
    tail = [c for c in curr_cols if c not in head]
    out = out.reindex(columns=head + tail)
    
    if out.index.name is None: out.index.name = 'Date'
    out.to_excel(xlsx_path, index=True)

# =========================
# 主执行流程
# =========================
def 执行主流程(run_mode='live'):
    global ROOT, STRATEGY_DIR, LEDGER_CSV, ARCHIVE_CSV, ORDERS_LIVE, ORDERS_BT, SIGNALS_OUT_DIR

    logging.info("=== 开始执行 (v.13_v.2 右侧AQI+EFR/RFR辅助层版) ===")

    ROOT = Path(os.getenv('PROJECT_ROOT', BASE))

    # 根据运行模式调整目录结构
    if run_mode == 'backtest':
        ts = datetime.now().strftime('%Y%m%d-%H%M%S')
        bt_root = ROOT / f"backtest_{ts}"
        (bt_root / "strategy_data").mkdir(parents=True, exist_ok=True)
        (bt_root / "signals").mkdir(parents=True, exist_ok=True)
        STRATEGY_DIR = bt_root / "strategy_data"
        LEDGER_CSV = bt_root / "positions_ledger.csv"
        ARCHIVE_CSV = bt_root / "positions_archive.csv"
        ORDERS_BT = bt_root / "orders_Tplus1_backtest.csv"
        SIGNALS_OUT_DIR = bt_root / "signals"
        ROOT = bt_root
    else:
        STRATEGY_DIR = Path(os.getenv('STRATEGY_DIR', ROOT))
        STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
        SIGNALS_OUT_DIR = Path(os.getenv('SIGNALS_OUT_DIR', ROOT))
        SIGNALS_OUT_DIR.mkdir(parents=True, exist_ok=True)

    path_orders = ORDERS_LIVE if run_mode == 'live' else ORDERS_BT

    # === 修复步骤：优先同步参数 ===
    自动同步参数_Summary_to_History()

    # 参数历史
    df_hist = 读取参数历史表(PARAM_HIST_XLSX)
    if df_hist.empty:
        logging.error("❌ 严重错误：无法读取参数历史表，程序中止。")
        return
    actual_holdings_map = 读取人工实际持仓(MANUAL_HOLDINGS_CSV)
    logging.info(f"📒 已加载人工实际持仓，共 {len(actual_holdings_map)} 条。")

    # 需要处理的股票列表：参数汇总 + 已有策略数据文件
    try:
        summary_df = pd.read_excel(PARAM_SUMMARY_XLSX) if PARAM_SUMMARY_XLSX.exists() else pd.DataFrame()
    except Exception:
        summary_df = pd.DataFrame()

    stocks_from_summary = set(summary_df['stock'].astype(str)) if not summary_df.empty else set()
    stocks_from_files = {p.stem.split('_')[0] for p in STRATEGY_DIR.glob('*_策略数据.xlsx')}
    stocks_to_process = sorted(stocks_from_summary | stocks_from_files)
    strategy_cache = {
        stock_code: _读取策略数据缓存(STRATEGY_DIR / f"{stock_code}_策略数据.xlsx")
        for stock_code in stocks_to_process
    }
    aux_runtime_cache: dict = {}

    # 读取现有账本，供后续回测函数做“接管”使用
    df_ledger_input = pd.DataFrame()
    if LEDGER_CSV.exists():
        try:
            # 强制将 stock 列读为字符串，防止股票代码 000001 被读成 1
            df_ledger_input = pd.read_csv(LEDGER_CSV, dtype={'stock': str})
            logging.info(f"📚 已加载现有持仓账本，共 {len(df_ledger_input)} 条记录")
            # 确保 highest_close 为数值
            if 'highest_close' in df_ledger_input.columns:
                df_ledger_input['highest_close'] = pd.to_numeric(df_ledger_input['highest_close'], errors='coerce').fillna(0.0)

        except Exception as e:
            logging.warning(f"⚠️ 读取账本失败: {e}")

    signals_bucket: list[dict] = []
    orders_rows: list[dict] = []
    bt_summary_rows: list[dict] = []  # 若后面有批量回测，再扩展
    ledger_rows: list[dict] = []      # 当前持仓汇总（只保留 OPEN）

    processed_stocks = set()  # ★ 新增：记录“本次成功处理过”的股票，用于账本 upsert

    for stock_code in stocks_to_process:
        策略数据全路径 = STRATEGY_DIR / f"{stock_code}_策略数据.xlsx"
        tdx_file = TDX_DIR / f"{stock_code}.xlsx"

        if not tdx_file.exists():
            logging.warning(f"[{stock_code}] 缺少 TDX 数据文件: {tdx_file.name}，跳过。")
            continue

        df_tdx = pd.read_excel(tdx_file)
        if df_tdx.empty or 'Date' not in df_tdx.columns:
            logging.warning(f"[{stock_code}] TDX 数据为空或缺少 Date 列，跳过。")
            continue

        df_tdx['Date'] = pd.to_datetime(df_tdx['Date'], errors='coerce')
        df_tdx.set_index('Date', inplace=True)
        df_tdx.sort_index(inplace=True)

        today = 解析基准日期(df_tdx.index)

        # 先把已到执行日的 T+1 委托落到账本，避免同一仓位在次日被重复计算出卖出信号。
        if (run_mode == 'live') and (df_ledger_input is not None):
            try:
                df_ledger_input = 执行到期委托并更新账本(
                    stock=stock_code,
                    df_l=df_ledger_input,
                    df_t=df_tdx,
                    today=today,
                    path=path_orders
                )
            except Exception as e:
                logging.warning(f"[{stock_code}] 执行到期委托失败: {e}")

        # === Step 1 + 2 + 3：以策略数据为主回放 45 日并生成今天信号 ===
        try:
            window_df, state_today, todays_order, todays_signal_row = 生成最近窗口策略数据_以策略为主(
                stock_code=stock_code,
                df_tdx=df_tdx,
                df_hist=df_hist,
                strategy_path=策略数据全路径,
                today=today,
                df_ledger_input=df_ledger_input,
                lookback_bars=LOOKBACK_BARS_FOR_STATE,
                strategy_cache=strategy_cache,
                aux_runtime_cache=aux_runtime_cache,
                actual_holdings_map=actual_holdings_map,
            )
        except Exception as e:
            logging.warning(f"[{stock_code}] 生成最近窗口策略数据失败: {e}")
            continue

        processed_stocks.add(stock_code)  # ★ 新增：只有成功生成窗口数据，才算“本次处理过”

        # === 写回策略数据（形成闭环） ===
        if not window_df.empty:
            安全追加写入策略数据(策略数据全路径, window_df)
            strategy_cache[stock_code] = _合并策略缓存(strategy_cache.get(stock_code), window_df)
            aux_runtime_cache.setdefault("global_aqi", {}).clear()
            logging.info(
                f"[{stock_code}] 策略数据已更新（最近 {len(window_df)} 日，至 {window_df.index.max().date()}）。"
            )

            # 收集今天的信号用于月度汇总
            if COLLECT_SIGNALS and (todays_signal_row is not None):
                signals_bucket.append(todays_signal_row)

        # === Step 2：生成今天的订单（次日执行） ===
        if todays_order is not None:
            orders_rows.append(todays_order)

        # === Step 4：根据 state_today 汇总当前持仓（不含次日委托） ===
        if state_today.get('qty', 0) > 0:
            latest_snapshot = {}
            if not window_df.empty:
                latest_row = window_df.iloc[-1]
                latest_snapshot = latest_row.to_dict() if isinstance(latest_row, pd.Series) else {}
            
            # --- 持仓浮动损益 ---
            last_close = float(df_tdx.at[today, 'Close']) # 获取当日收盘价
            entry_px = state_today.get('entry_price', 0.0)
            holding_qty = state_today.get('qty', 0)
            # 浮动盈亏 = (当前收盘价 - 入场价) * 持仓数量
            floating_pnl = round((last_close - entry_px) * holding_qty, 2) if entry_px > 0 else 0.0

            # 浮动盈亏比例（小数：0.1234 = 12.34%）
            # floating_pnl_pct = round((last_close / entry_px - 1.0), 6) if entry_px > 0 else 0.0
            # 或者用成本口径：floating_pnl / (entry_px * holding_qty)
            floating_pnl_pct = round((floating_pnl / (entry_px * holding_qty)), 6) if (entry_px > 0 and holding_qty > 0) else 0.0
            
            # --- 连续性：复用旧账本 OPEN 的 position_id / notes / param_snapshot_json（如果存在） ---
            prev_open = None
            if df_ledger_input is not None and (not df_ledger_input.empty) and ('stock' in df_ledger_input.columns):
                _tmp = df_ledger_input[df_ledger_input['stock'].astype(str) == str(stock_code)].copy()
                if 'status' in _tmp.columns:
                    _tmp = _tmp[_tmp['status'].astype(str).str.upper() == 'OPEN']
                if not _tmp.empty:
                    prev_open = _tmp.iloc[-1].to_dict()

            reuse_pid = None
            if prev_open:
                reuse_pid = str(prev_open.get('position_id', '') or '').strip() or None
            final_pid = reuse_pid or str(uuid.uuid4())[:8]

            prev_notes = ''
            prev_snap = ''
            if prev_open:
                prev_notes = '' if pd.isna(prev_open.get('notes', '')) else str(prev_open.get('notes', ''))
                prev_snap  = '' if pd.isna(prev_open.get('param_snapshot_json', '')) else str(prev_open.get('param_snapshot_json', ''))
            final_notes = (prev_notes + " | " if prev_notes else "") + "from_strategy_last_45d"
            calibration_info = 构建持仓校准信息(
                stock_code=stock_code,
                strategy_qty=holding_qty,
                strategy_entry_price=entry_px,
                strategy_entry_date=state_today.get('entry_date'),
                actual_holdings_map=actual_holdings_map,
            )
            
            ledger_rows.append({
                'position_id': final_pid,
                'stock': stock_code,
                '名称': calibration_info.get('名称') or (prev_open.get('名称') if prev_open else None),
                '策略': prev_open.get('策略') if prev_open else None,
                'side': 'LONG',
                'signal_date': state_today.get('signal_date'),
                'entry_date': state_today.get('entry_date'),
                'entry_price': state_today.get('entry_price', 0.0),
                'qty': state_today.get('qty', 0),
                'param_version_id': state_today.get('param_version_id', ''),
                'param_snapshot_json': prev_snap,
                'partial1_done': bool(state_today.get('partial1_done', False)),
                'status': 'OPEN',
                'notes': final_notes,
                'highest_close': state_today.get('highest_close', 0.0),
                'floating_pnl': floating_pnl,
                'floating_pnl_pct': floating_pnl_pct,
                '策略持仓': calibration_info.get('策略持仓'),
                '实际持仓': calibration_info.get('实际持仓'),
                '实际持仓手数': calibration_info.get('实际持仓手数'),
                '策略成本价': calibration_info.get('策略成本价'),
                '实际成本价': calibration_info.get('实际成本价'),
                '策略建仓日期': calibration_info.get('策略建仓日期'),
                '实际建仓日期': calibration_info.get('实际建仓日期'),
                '实际持仓备注': calibration_info.get('实际持仓备注'),
                '持仓校准状态': calibration_info.get('持仓校准状态'),
                '持仓差值': calibration_info.get('持仓差值'),
                'aux_permission_state': latest_snapshot.get('aux_permission_state'),
                'aux_permission_score': latest_snapshot.get('aux_permission_score'),
                'aux_permission_comment': latest_snapshot.get('aux_permission_comment'),
                'aux_aqi_state': latest_snapshot.get('aux_aqi_state'),
                'aux_efr_state': latest_snapshot.get('aux_efr_state'),
                'aux_rfr_state': latest_snapshot.get('aux_rfr_state'),
                'aux_policy_version': latest_snapshot.get('aux_policy_version'),
                'aux_aqi_red': latest_snapshot.get('aux_aqi_red'),
                'aux_efr_rfr_dual_red': latest_snapshot.get('aux_efr_rfr_dual_red'),
                'aux_hard_block_triggered': latest_snapshot.get('aux_hard_block_triggered'),
                'aux_aqi_red_relaxed_open': latest_snapshot.get('aux_aqi_red_relaxed_open'),
                'aux_block_reason_code': latest_snapshot.get('aux_block_reason_code'),
            })

    # === 输出当前持仓汇总表（ledger） 增量更新模式 ===
    # 1. 将本次运行计算出的“新持仓”转换为 DataFrame
    if ledger_rows:
        df_new_calculated = pd.DataFrame(ledger_rows, columns=LEDGER_COLS)
        df_new_calculated['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    else:
        df_new_calculated = pd.DataFrame(columns=LEDGER_COLS + ['updated_at'])

    # 2. 读取现有文件以实现“增量更新”
    # 逻辑：读取旧账本 -> 删除“本次已处理股票”的旧记录 -> 追加“本次新计算”的记录 -> 保存
    if LEDGER_CSV.exists():
        try:
            df_existing = pd.read_csv(LEDGER_CSV, dtype={'stock': str})
            # 只保留旧的 OPEN（避免历史垃圾堆积）
            if 'status' in df_existing.columns:
                df_existing = df_existing[df_existing['status'].astype(str).str.upper() == 'OPEN'].copy()

            # 移除“本次处理过的股票”的旧记录（用新结果覆盖）
            if (not df_existing.empty) and processed_stocks:
                df_existing = df_existing[~df_existing['stock'].isin(processed_stocks)].copy()

            df_final_ledger = pd.concat([df_existing, df_new_calculated], ignore_index=True)

        except Exception as e:
            logging.error(f"⚠️ 读取旧账本失败，将创建新文件: {e}")
            df_final_ledger = df_new_calculated
    else:
        df_final_ledger = df_new_calculated

    # 兜底：去重（按 stock 保留最后一次更新）
    if not df_final_ledger.empty:
        if 'updated_at' in df_final_ledger.columns:
            # NaT 统一当作“很早以前”，避免 sort 后 NaT 跑到最后导致 drop_duplicates 保留旧行
            df_final_ledger['updated_at'] = df_final_ledger['updated_at'].fillna(pd.Timestamp('1970-01-01'))
            df_final_ledger.sort_values('updated_at', inplace=True)
        df_final_ledger.drop_duplicates(subset=['stock'], keep='last', inplace=True)

        # highest_close 转数值
        if 'highest_close' in df_final_ledger.columns:
            df_final_ledger['highest_close'] = pd.to_numeric(df_final_ledger['highest_close'], errors='coerce').fillna(0.0)


    # 3. 保存文件
    if not df_final_ledger.empty:
        # 确保目录存在
        LEDGER_CSV.parent.mkdir(parents=True, exist_ok=True)
        df_final_ledger.to_csv(LEDGER_CSV, index=False, encoding='utf-8-sig')
        logging.info(f"✅ 持仓记录已追加到: {LEDGER_CSV}（当前文件共 {len(df_final_ledger)} 条记录）。")
    else:
        logging.info("本次无持仓产生，未更新账本。")

    # === 输出次日委托（orders_Tplus1） ===
    if orders_rows:
        df_new = pd.DataFrame(orders_rows)
        if path_orders.exists():
            try:
                df_old = pd.read_csv(path_orders, encoding='utf-8-sig')
            except Exception:
                df_old = pd.DataFrame()
        else:
            df_old = pd.DataFrame()

        if not df_old.empty:
            df_orders = pd.concat([df_old, df_new], ignore_index=True)
        else:
            df_orders = df_new

        df_orders.drop_duplicates(
            subset=['trade_date', 'exec_date', 'stock'],
            keep='last',
            inplace=True
        )
        df_orders.to_csv(path_orders, index=False, encoding='utf-8-sig')
        logging.info(f"已输出次日委托：{path_orders}，新增 {len(df_new)} 条。")
    else:
        logging.info("今日无次日委托需要输出。")

    # === 输出月度信号汇总 ===
    if COLLECT_SIGNALS and signals_bucket:
        last_date = max(pd.to_datetime(x['date']) for x in signals_bucket)
        ym = last_date.strftime('%Y%m')
        out_path = SIGNALS_OUT_DIR / f"signals_{ym}.xlsx"
        df_signals_new = pd.DataFrame(signals_bucket)
        if out_path.exists():
            try:
                df_signals_old = pd.read_excel(out_path, dtype={'stock': str})
            except Exception as e:
                logging.warning(f"读取既有月度信号失败，将重建文件: {e}")
                df_signals_old = pd.DataFrame()
        else:
            df_signals_old = pd.DataFrame()

        if not df_signals_old.empty:
            df_signals_old['stock'] = df_signals_old['stock'].astype(str)
            df_signals = pd.concat([df_signals_old, df_signals_new], ignore_index=True)
        else:
            df_signals = df_signals_new

        df_signals['stock'] = df_signals['stock'].astype(str)
        df_signals.drop_duplicates(subset=['date', 'stock'], keep='last', inplace=True)
        df_signals.sort_values(['date', 'stock', 'signal'], inplace=True)
        df_signals.to_excel(out_path, index=False)
        logging.info(f"本轮新增信号已汇总：{out_path}")

    # 若后续你要做回测汇总，可以继续用 bt_summary_rows 填充
    if run_mode == 'backtest' and bt_summary_rows:
        bt_df = pd.DataFrame(bt_summary_rows)
        summary_path = ROOT / "backtest_summary.xlsx"
        bt_df.to_excel(summary_path, index=False)
        logging.info(f"批量回测汇总已输出：{summary_path}")

    logging.info("=== 全部股票处理完成 ===")

# =========================
# 运行模式解析
# =========================
def 解析运行模式() -> str:
    """
    优先级：命令行参数 -> 环境变量 -> 交互输入(L/B) -> 默认 live
    - 命令行：python 你的脚本.py L / B / --live / --backtest / -l / -b
    - 环境变量：RUN_MODE=live / backtest
    - 交互：提示输入 L 或 B（回车默认 L）
    """
    # 1) 命令行参数
    for a in sys.argv[1:]:
        a = a.strip().lower()
        if a in ('l', '-l', '--live', 'live'):
            return 'live'
        if a in ('b', '-b', '--backtest', 'backtest'):
            return 'backtest'

    # 2) 环境变量
    env = os.getenv('RUN_MODE', '').strip().lower()
    if env.startswith('l'):
        return 'live'
    if env.startswith('b'):
        return 'backtest'

    # 3) 交互输入
    try:
        if sys.stdin.isatty():
            s = input("选择运行模式：输入 L=live 或 B=backtest（默认 L）> ").strip().lower()
            if s.startswith('b'):
                return 'backtest'
            return 'live'
    except Exception:
        pass

    # 4) 兜底
    return 'live'

if __name__ == '__main__':
    run_mode = 解析运行模式()
    print(f"[RUN] 运行模式 = {run_mode.upper()}")
    执行主流程(run_mode=run_mode)
