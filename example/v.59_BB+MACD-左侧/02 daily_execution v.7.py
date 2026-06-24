# -*- coding: utf-8 -*-
# 02 daily_execution_v25_StrategyMerge_AllSheets.py
# 修改内容：
# 1. [修复] 在读取 "当月策略.xlsx" 时，增加对列名 "stock" 的识别。
# 2. [功能] 将 "当月策略" 列合并到 "持仓记录" 工作表。
# 3. [新增] 将 "当月策略" 列也合并到 "每日指令" 工作表（包括买入、卖出、加仓指令）。

import pandas as pd
import numpy as np
import json
import os
import sys
import argparse
from pathlib import Path
from datetime import datetime, timedelta

from cross_section_module import compute_cross_section, load_industry_map
from left_strategy_core import (
    ANTITREND_LOOKBACK as CORE_ANTITREND_LOOKBACK,
    ANTITREND_ON as CORE_ANTITREND_ON,
    DD_PCT_DISABLE_ADDON as CORE_DD_PCT_DISABLE_ADDON,
    FAST_B1 as CORE_FAST_B1,
    FAST_B2 as CORE_FAST_B2,
    FAST_DAYS as CORE_FAST_DAYS,
    MAX_HOLD_DAYS as CORE_MAX_HOLD_DAYS,
    atr as core_atr,
    bbands as core_bbands,
    compute_left_strategy_features as core_compute_left_strategy_features,
    macd as core_macd,
    rolling_window_all_true as core_rolling_window_all_true,
    rolling_window_any_true as core_rolling_window_any_true,
    simulate_reference_positions as core_simulate_reference_positions,
)
from permission_layer_left import (
    decide_execution,
    derive_signal_grade,
    evaluate_stock_permission,
    load_permission_config,
)
from state_machine import (
    append_state_history,
    compute_global_aqi,
    compute_recent_trade_rule,
    load_state_history,
    write_latest_state,
)

# ==========================================
# 1. 核心指标库
# ==========================================
def bbands(close, n=20, k=2.0):
    return core_bbands(close, n=n, k=k)

def macd(close, fast=12, slow=26, signal=9):
    return core_macd(close, fast=fast, slow=slow, signal=signal)

def atr(high, low, close, n=14):
    return core_atr(high, low, close, n=n)


ANTITREND_ON = CORE_ANTITREND_ON
ANTITREND_LOOKBACK = CORE_ANTITREND_LOOKBACK
DD_PCT_DISABLE_ADDON = CORE_DD_PCT_DISABLE_ADDON
FAST_DAYS = CORE_FAST_DAYS
FAST_B1 = CORE_FAST_B1
FAST_B2 = CORE_FAST_B2
MAX_HOLD_DAYS = CORE_MAX_HOLD_DAYS


def rolling_window_all_true(arr_bool, window):
    return core_rolling_window_all_true(arr_bool, window)


def rolling_window_any_true(arr_bool, window):
    return core_rolling_window_any_true(arr_bool, window)


def compute_left_strategy_features(df, params):
    return core_compute_left_strategy_features(df, params)


def simulate_reference_positions(df, features, params):
    return core_simulate_reference_positions(df, features, params)

# ==========================================
# 2. 工具类
# ==========================================
def load_data(file_path):
    try:
        raw = pd.read_excel(file_path, engine='openpyxl')
        colmap={
            "时间":"date","日期":"date","交易日期":"date","Date":"date",
            "收盘":"close","收盘价":"close","Close":"close",
            "最高":"high","最高价":"high","High":"high",
            "最低":"low","最低价":"low","Low":"low",
            "开盘":"open","开盘价":"open","Open":"open"
        }
        df = raw.rename(columns=lambda x: colmap.get(x, colmap.get(x.lower(), x)))
        needed = ['date','open','high','low','close']
        if not all(c in df.columns for c in needed): return pd.DataFrame()
        df['date'] = pd.to_datetime(df['date'])
        return df.sort_values('date').reset_index(drop=True)
    except Exception as e:
        print(f"[Error] 读取文件失败 {file_path}: {e}")
        return pd.DataFrame()

def next_weekday(d):
    d = pd.to_datetime(d).date()
    while True:
        d = d + timedelta(days=1)
        if d.weekday() < 5:
            return d

def infer_next_run_date_from_tdx(tdx_dir: Path):
    latest_dates = []
    for p in sorted(Path(tdx_dir).glob("*.xlsx")):
        try:
            df = load_data(p)
            if not df.empty:
                latest_dates.append(pd.to_datetime(df["date"].iloc[-1]).date())
        except Exception:
            continue
    if not latest_dates:
        return None
    return next_weekday(max(latest_dates))

class TradeManager:
    def __init__(self, tdx_dir, params_file, positions_file, report_file, strategy_dir,
                 run_date=None, param_pool_mode="monthly_cycle", force_latest_params=False,
                 enable_permission=True, permission_config_path=None):
        self.tdx_dir = Path(tdx_dir)
        self.strategy_dir = Path(strategy_dir) 
        self.params_file = Path(params_file)
        self.positions_file = Path(positions_file)
        self.report_file = Path(report_file)
        self.enable_permission = bool(enable_permission)
        self.permission_config_path = Path(permission_config_path) if permission_config_path else Path(__file__).with_name("permission_layer_left.json")
        self.param_pool_mode = "emergency_latest" if bool(force_latest_params) else str(param_pool_mode or "monthly_cycle")
        if self.param_pool_mode not in ("monthly_cycle", "emergency_latest"):
            self.param_pool_mode = "monthly_cycle"
        self.selected_param_cycle = ""
        self.run_date = None
        self.set_run_date(run_date)
        
        # 基础路径
        self.base_dir = self.positions_file.parent
        self.state_history_file = self.base_dir / "state_machine_history.jsonl"
        self.state_latest_file = self.base_dir / "state_machine_latest.json"
        self.state_transition_log = self.base_dir / "state_switch_log.csv"
        self.state_history = load_state_history(self.state_history_file)
        self.latest_state_snapshot = self.state_history[-1] if self.state_history else {}
        self.industry_map = load_industry_map(self.base_dir)
        self.archived_entries = self._load_archived_entries()
        self.first_exit_entries = self._load_first_exit_entries()
        self.latest_final_exit_dates = self._load_latest_final_exit_dates()

        # 加载持仓和参数
        self.current_positions_state = self._load_positions() 
        self.params_history = {}
        self.review_metrics_index = self._load_review_metrics_index()
        self.params_map = self._load_params()
        self.permission_config = load_permission_config(self.permission_config_path)
        
        # [核心] 加载当月策略映射表
        self.monthly_strategy_map = self._load_monthly_strategy()
        self.actual_holdings_file = self._resolve_actual_holdings_file()
        self.actual_holdings_all_df = self._load_actual_holdings(include_zero=True)
        if self.actual_holdings_all_df.empty:
            self.actual_holdings_df = self.actual_holdings_all_df.copy()
        else:
            self.actual_holdings_df = self.actual_holdings_all_df[
                self.actual_holdings_all_df["实际持仓"].apply(self._has_nonzero_actual_holding)
            ].copy()
        self._merge_manual_final_exit_dates()
        self._sync_positions_with_actual_holdings()
        self.portfolio_permission = {
            "final_state": "normal",
            "pointer_signal": "组合正常",
            "allow_new_open": True,
            "allow_add": True,
            "comment": "组合级交易许可接口已预留",
            "metrics": {},
        }

        self.orders = []         
        self._order_keys = set()
        self.dashboard_rows = [] 
        self.report_rows_pos = [] 
        self.permission_results = {}
        self.prepared_symbol_contexts = {}
        self.market_context = {}
        self.daily_state_payload = {}
        
        self.strategy_dir.mkdir(parents=True, exist_ok=True)

    def set_run_date(self, run_date):
        if run_date is None or str(run_date).strip() == "":
            self.run_date = None
            return
        try:
            self.run_date = pd.to_datetime(run_date).date()
        except Exception:
            self.run_date = None

    def _today_date(self):
        return self.run_date if self.run_date is not None else datetime.now().date()

    def _today_str(self):
        return self._today_date().strftime("%Y-%m-%d")

    def _now(self):
        if self.run_date is None:
            return datetime.now()
        return datetime.combine(self.run_date, datetime.now().time())

    def _load_review_metrics_index(self):
        candidates = [
            self.base_dir / "PRODUCTION_PARAMS_REVIEW_ACCU.xlsx",
            self.base_dir.parent / "PRODUCTION_PARAMS_REVIEW_ACCU.xlsx",
            self.base_dir / "PRODUCTION_PARAMS_REVIEW.xlsx",
            self.base_dir.parent / "PRODUCTION_PARAMS_REVIEW.xlsx",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                df = pd.read_excel(path, engine="openpyxl")
            except Exception:
                continue
            if df.empty or "symbol" not in df.columns or "data_end_date" not in df.columns:
                continue
            df = df.copy()
            df["symbol"] = df["symbol"].astype(str).str.strip()
            df["data_end_date"] = pd.to_datetime(df["data_end_date"], errors="coerce").dt.strftime("%Y-%m-%d")
            out = {}
            for _, row in df.iterrows():
                symbol = str(row.get("symbol", "")).strip()
                data_end = str(row.get("data_end_date", "") or "").strip()
                if not symbol or not data_end or data_end.lower() == "nan":
                    continue
                out[(symbol, data_end)] = {
                    "ann_ret": row.get("M_ann_ret"),
                    "sharpe": row.get("M_sharpe"),
                    "mdd": row.get("M_mdd"),
                    "calmar": row.get("M_calmar"),
                    "r_squared": row.get("M_r_squared"),
                    "hit_rate": row.get("M_hit_rate"),
                    "n_trades": row.get("M_n_trades"),
                    "round": row.get("M_round"),
                    "metric_score": row.get("M_metric_score"),
                    "dense_region_score": row.get("M_dense_region_score"),
                    "final_score": row.get("M_final_score"),
                    "selection_hint": row.get("M_selection_hint"),
                }
            if out:
                return out
        return {}

    def _load_monthly_strategy(self):
        """读取当月策略.xlsx并建立 {股票代码: 策略内容} 的字典"""
        file_path = self.base_dir / "当月策略.xlsx"
        if not file_path.exists():
            file_path = self.base_dir.parent / "当月策略.xlsx"
            if not file_path.exists():
                print(f"[Info] 未找到 '当月策略.xlsx'，将跳过策略匹配。")
                return {}
        
        try:
            print(f"[System] 正在加载当月策略: {file_path}")
            df = pd.read_excel(file_path)
            df.columns = [str(c).strip() for c in df.columns]
            
            # 1. 寻找代码列
            code_col = None
            possible_code_cols = ['stock', '代码', '股票代码', 'code', 'symbol', '股票', 'Symbol']
            for c in possible_code_cols:
                if c in df.columns:
                    code_col = c
                    break
            
            # 2. 寻找策略列
            strat_col = "当月策略"
            if strat_col not in df.columns:
                print(f"[Warning] '当月策略.xlsx' 中未找到 '当月策略' 列。现有列: {df.columns.tolist()}")
                return {}

            if code_col:
                df[code_col] = df[code_col].astype(str).str.strip()
                mapping = dict(zip(df[code_col], df[strat_col]))
                print(f"[System] 成功加载策略: {len(mapping)} 条记录")
                return mapping
            else:
                print(f"[Warning] '当月策略.xlsx' 中未找到代码列。")
                return {}
        except Exception as e:
            print(f"[Error] 读取当月策略文件失败: {e}")
            return {}

    def _resolve_actual_holdings_file(self):
        script_dir = Path(__file__).parent
        candidates = [
            self.base_dir / "人工实际持仓.xlsx",
            self.base_dir / "人工实际持仓.csv",
            self.base_dir.parent / "人工实际持仓.xlsx",
            self.base_dir.parent / "人工实际持仓.csv",
            script_dir / "人工实际持仓.xlsx",
            script_dir / "人工实际持仓.csv",
            script_dir.parent / "人工实际持仓.xlsx",
            script_dir.parent / "人工实际持仓.csv",
        ]
        for path in candidates:
            if path.exists():
                return path
        return script_dir / "人工实际持仓.csv"

    def _normalize_symbol_col(self, df):
        for col in ("代码", "股票代码", "symbol", "Symbol", "code", "stock"):
            if col in df.columns:
                out = df.copy()
                out["代码"] = out[col].astype(str).str.strip()
                return out
        return pd.DataFrame()

    def _read_csv_with_fallback_encodings(self, path):
        encodings = ("utf-8-sig", "utf-8", "gbk", "cp936", "utf-16")
        decode_errors = []
        for encoding in encodings:
            try:
                return pd.read_csv(path, encoding=encoding)
            except UnicodeDecodeError as exc:
                decode_errors.append(f"{encoding}: {exc}")
            except Exception as exc:
                message = str(exc).lower()
                if "codec can't decode" in message or "unicode" in message:
                    decode_errors.append(f"{encoding}: {exc}")
                    continue
                raise
        raise UnicodeDecodeError(
            "csv",
            b"",
            0,
            1,
            " / ".join(decode_errors) if decode_errors else "unsupported csv encoding",
        )

    def _has_nonzero_actual_holding(self, value):
        text = str(value or "").strip()
        if text == "" or text.lower() in ("nan", "none", "null"):
            return False
        normalized = text.replace(",", "").replace("%", "")
        try:
            return abs(float(normalized)) > 1e-12
        except Exception:
            return True

    def _parse_actual_stage(self, value):
        text = str(value or "").strip()
        if text == "" or text.lower() in ("nan", "none", "null"):
            return 0.0
        ratio = None
        try:
            if text.endswith("%"):
                ratio = float(text[:-1].replace(",", "").strip()) / 100.0
            else:
                numeric = float(text.replace(",", ""))
                if numeric > 1.5 and numeric <= 100.0:
                    ratio = numeric / 100.0
                elif 0.0 <= numeric <= 1.5:
                    ratio = numeric
        except Exception:
            ratio = None
        if ratio is None or ratio <= 0:
            return 0.0
        return self._normalize_stage(ratio)

    def _load_actual_holdings(self, include_zero=False):
        path = self.actual_holdings_file
        try:
            if not path.exists():
                return pd.DataFrame(columns=["代码", "实际持仓", "成本价", "建仓日期", "备注"])
            if path.suffix.lower() == ".xlsx":
                df = pd.read_excel(path, engine="openpyxl")
            else:
                df = self._read_csv_with_fallback_encodings(path)
            if df.empty:
                return pd.DataFrame(columns=["代码", "实际持仓", "成本价", "建仓日期", "备注"])
            df.columns = [str(c).strip() for c in df.columns]
            df = self._normalize_symbol_col(df)
            if df.empty:
                return pd.DataFrame(columns=["代码", "实际持仓", "成本价", "建仓日期", "备注"])
            rename_map = {
                "持仓": "实际持仓",
                "仓位": "实际持仓",
                "position": "实际持仓",
                "持仓仓位": "实际持仓",
                "成本": "成本价",
                "成本价": "成本价",
                "cost": "成本价",
                "建仓时间": "建仓日期",
                "entry_date": "建仓日期",
                "说明": "备注",
                "comment": "备注",
            }
            for src, dst in rename_map.items():
                if src in df.columns and dst not in df.columns:
                    df[dst] = df[src]
            for col in ("实际持仓", "成本价", "建仓日期", "备注", "第一次卖出", "第二次卖出"):
                if col not in df.columns:
                    df[col] = ""
            df["代码"] = df["代码"].astype(str).str.strip()
            df = df[df["代码"] != ""].copy()
            df["_row_order"] = np.arange(len(df))
            df = df.sort_values("_row_order").drop_duplicates(subset=["代码"], keep="last").copy()
            df.drop(columns=["_row_order"], inplace=True, errors="ignore")
            if not include_zero:
                df = df[df["实际持仓"].apply(self._has_nonzero_actual_holding)].copy()
            return df[["代码", "实际持仓", "成本价", "建仓日期", "备注", "第一次卖出", "第二次卖出"]]
        except Exception as e:
            print(f"[Warning] 读取人工实际持仓失败: {e}")
            return pd.DataFrame(columns=["代码", "实际持仓", "成本价", "建仓日期", "备注", "第一次卖出", "第二次卖出"])

    def _merge_manual_final_exit_dates(self):
        manual = getattr(self, "actual_holdings_all_df", pd.DataFrame())
        if manual is None or manual.empty:
            return

        merged = 0
        for _, row in manual.iterrows():
            symbol = str(row.get("代码", "") or "").strip()
            if not symbol or self._has_nonzero_actual_holding(row.get("实际持仓", "")):
                continue
            exit_date = self._manual_latest_exit_date(row)
            if exit_date is None:
                continue
            prev = self.latest_final_exit_dates.get(symbol)
            if prev is None or exit_date > prev:
                self.latest_final_exit_dates[symbol] = exit_date
                merged += 1

        if merged:
            print(f"[Sync] 已从人工实际持仓合并最近清仓日期 {merged} 条，用于冷却期判断。")

    def _manual_latest_exit_date(self, row):
        dates = []
        for col in ("第一次卖出", "第二次卖出"):
            parsed = self._parse_date(row.get(col, ""))
            if parsed is not None:
                dates.append(parsed)
        return max(dates) if dates else None

    def _build_synced_position_state(self, symbol, actual_row, existing_state):
        existing_state = dict(existing_state) if isinstance(existing_state, dict) else {}
        actual_stage = self._parse_actual_stage(actual_row.get("实际持仓", ""))
        if actual_stage <= 0:
            return None

        cost_value = pd.to_numeric(pd.Series([actual_row.get("成本价", "")]), errors="coerce").iloc[0]
        entry_price = float(cost_value) if pd.notna(cost_value) and float(cost_value) > 0 else float(existing_state.get("entry_price", 0.0) or 0.0)

        actual_entry_date = str(actual_row.get("建仓日期", "") or "").strip()
        if self._parse_date(actual_entry_date) is None:
            actual_entry_date = str(existing_state.get("entry_date", "") or "").strip()
        if self._parse_date(actual_entry_date) is None:
            actual_entry_date = self._today_str()

        last_entry_date = str(existing_state.get("last_entry_date", actual_entry_date) or actual_entry_date).strip()
        if self._parse_date(last_entry_date) is None:
            last_entry_date = actual_entry_date

        active_param_meta = self._build_param_meta(self.params_map.get(symbol, {}))
        entry_param_meta = self._infer_entry_param_meta(symbol, actual_entry_date)
        source = "actual_sync"

        out = self._clear_shadow_fields(self._clear_pending_fields(existing_state))
        out.update({
            "stage": float(actual_stage),
            "entry_price": float(entry_price),
            "highest_close": float(max(float(existing_state.get("highest_close", 0.0) or 0.0), entry_price)),
            "entry_date": actual_entry_date,
            "last_entry_date": last_entry_date,
            "add_used": bool(existing_state.get("add_used", False)) or (actual_stage >= 1.0),
            "tp1_hit_entryref": bool(existing_state.get("tp1_hit_entryref", False)) or (actual_stage >= 1.0),
            "addon_allowed": bool(existing_state.get("addon_allowed", actual_stage < 1.0 and not bool(existing_state.get("add_used", False)))),
            "entry_atr": float(existing_state.get("entry_atr", 0.0) or 0.0),
            "entry_param_cycle": entry_param_meta["entry_param_cycle"] or str(existing_state.get("entry_param_cycle", "")) or active_param_meta["active_param_cycle"],
            "entry_param_data_end_date": entry_param_meta["entry_param_data_end_date"] or str(existing_state.get("entry_param_data_end_date", "")) or active_param_meta["active_param_data_end_date"],
            "entry_param_source_round": entry_param_meta["entry_param_source_round"] or str(existing_state.get("entry_param_source_round", "")) or active_param_meta["active_param_source_round"],
            "active_param_cycle": active_param_meta["active_param_cycle"] or str(existing_state.get("active_param_cycle", "")),
            "active_param_data_end_date": active_param_meta["active_param_data_end_date"] or str(existing_state.get("active_param_data_end_date", "")),
            "active_param_source_round": active_param_meta["active_param_source_round"] or str(existing_state.get("active_param_source_round", "")),
            "days_held": int(max(self._days_between(actual_entry_date, self._today_date()), int(existing_state.get("days_held", 0) or 0))),
            "stop_loss": float(existing_state.get("stop_loss", 0.0) or 0.0),
            "source": source,
            "last_partial_exec_date": str(existing_state.get("last_partial_exec_date", "")),
        })
        return out

    def _sync_positions_with_actual_holdings(self):
        actual_sync_df = getattr(self, "actual_holdings_all_df", self.actual_holdings_df)
        if actual_sync_df.empty:
            print("[Info] 人工实际持仓为空，跳过 positions.json 同步。")
            return

        prev_state = dict(self.current_positions_state)
        synced = {}
        actual_codes = set()

        for _, row in actual_sync_df.iterrows():
            symbol = str(row.get("代码", "") or "").strip()
            if not symbol:
                continue
            actual_codes.add(symbol)
            synced_state = self._build_synced_position_state(symbol, row, prev_state.get(symbol, {}))
            if synced_state:
                synced[symbol] = synced_state

        preserved_pending = []
        for symbol, state in prev_state.items():
            if symbol in synced or symbol in actual_codes:
                continue
            pending_action = str(state.get("pending_action", "") or "").strip()
            pending_signal_date = self._parse_date(state.get("pending_signal_date", ""))
            buy_pending_not_due = bool(
                pending_action == "BUY_OPEN"
                and pending_signal_date is not None
                and pending_signal_date >= self._today_date()
            )
            if buy_pending_not_due or self._has_shadow_active(state):
                synced[symbol] = dict(state)
                preserved_pending.append(symbol)

        added = sorted(set(synced.keys()) - set(prev_state.keys()))
        removed = sorted(set(prev_state.keys()) - set(synced.keys()))
        updated = sorted(
            symbol for symbol in (set(synced.keys()) & set(prev_state.keys()))
            if synced[symbol] != prev_state[symbol]
        )
        self.current_positions_state = synced

        summary_parts = []
        if added:
            summary_parts.append(f"新增 {len(added)}")
        if updated:
            summary_parts.append(f"更新 {len(updated)}")
        if removed:
            summary_parts.append(f"移除 {len(removed)}")
        if preserved_pending:
            summary_parts.append(f"保留待执行/影子 {len(preserved_pending)}")
        if summary_parts:
            print(f"[Sync] 已按人工实际持仓同步 positions.json 状态: {'，'.join(summary_parts)}。")
        else:
            print("[Sync] 人工实际持仓与 positions.json 一致，无需同步。")

    def _state_rank(self, state):
        return {"normal": 0, "selective": 1, "wait": 2}.get(str(state or "normal"), 0)

    def _pointer_text(self, state):
        return {
            "normal": "正常交易",
            "selective": "选择性交易",
            "wait": "等待期",
        }.get(str(state or "normal"), "正常交易")

    def _portfolio_pointer_text(self, state):
        return {
            "normal": "组合正常",
            "selective": "组合选择性",
            "wait": "组合等待期",
        }.get(str(state or "normal"), "组合正常")

    def _parse_pct_text(self, value):
        text = str(value).strip()
        if not text or text.lower() in ("nan", "none"):
            return np.nan
        text = text.replace("%", "")
        try:
            return float(text)
        except Exception:
            return np.nan

    def _load_report_sheet_before_today(self, sheet_name):
        if not self.report_file.exists():
            return pd.DataFrame()
        try:
            df = pd.read_excel(self.report_file, sheet_name=sheet_name, engine='openpyxl')
        except Exception:
            return pd.DataFrame()
        if df.empty or ("报告日期" not in df.columns):
            return pd.DataFrame()
        df["报告日期"] = pd.to_datetime(df["报告日期"], errors="coerce").dt.normalize()
        today_ts = pd.Timestamp(self._today_date())
        df = df[df["报告日期"].notna() & (df["报告日期"] < today_ts)].copy()
        return df

    def _bump_portfolio_state(self, current_state, candidate_state, reason, reasons):
        if self._state_rank(candidate_state) > self._state_rank(current_state):
            if reason:
                reasons[:] = [reason]
            return candidate_state
        if self._state_rank(candidate_state) == self._state_rank(current_state) and reason and reason not in reasons:
            reasons.append(reason)
        return current_state

    def _evaluate_portfolio_permission(self):
        if self.market_context:
            final_state = "normal"
            reasons = []
            recent_trade_rule = self.market_context.get("recent_trade_rule", {}) or {}
            if recent_trade_rule.get("trigger_selective"):
                final_state = "selective"
                reasons.append("最近5笔完整平仓表现走弱")
            if int(self.market_context.get("holding_loss_ratio_red_streak", 0)) >= 2:
                final_state = "wait"
                reasons.append("最新持仓浮亏占比连续2天>=70%")
            aqi_state = str(((self.market_context.get("aqi_indicator", {}) or {}).get("state", "yellow")))
            if aqi_state == "red":
                final_state = self._bump_portfolio_state(final_state, "selective", "AQI转红，关闭加仓", reasons)
            cross_state = str(((self.market_context.get("cross_section", {}) or {}).get("overlay_state", "normal")))
            if cross_state == "wait":
                final_state = "wait"
                reasons.append("横截面机会稀缺或过度拥挤")
            elif cross_state == "selective" and final_state != "wait":
                final_state = "selective"
                reasons.append("横截面机会一般")
            return {
                "final_state": final_state,
                "pointer_signal": self._portfolio_pointer_text(final_state),
                "allow_new_open": final_state == "normal",
                "allow_add": final_state == "normal" and aqi_state != "red",
                "comment": "；".join(dict.fromkeys(reasons)) if reasons else "组合层无额外限制",
                "metrics": {
                    "aqi_state": aqi_state,
                    "holding_loss_ratio_red_streak": int(self.market_context.get("holding_loss_ratio_red_streak", 0)),
                    **recent_trade_rule,
                },
            }

        cfg = (self.permission_config or {}).get("portfolio_health", {})
        final_state = "normal"
        reasons = []
        metrics = {}

        trades_path = self.base_dir / "trades_history_archive.csv"
        if trades_path.exists():
            try:
                trades = pd.read_csv(trades_path, encoding="utf-8-sig")
            except Exception:
                trades = pd.DataFrame()
            if not trades.empty:
                trades["exit_date"] = pd.to_datetime(trades.get("exit_date"), errors="coerce").dt.normalize()
                trades["return_pct"] = pd.to_numeric(trades.get("return_pct"), errors="coerce")
                trades["stage"] = pd.to_numeric(trades.get("stage"), errors="coerce")
                trades = trades[
                    trades["exit_date"].notna()
                    & (trades["exit_date"] < pd.Timestamp(self._today_date()))
                    & (trades["stage"].isna() | (trades["stage"] <= 0.5 + 1e-12))
                ].copy()
                if not trades.empty:
                    lookback = int(cfg.get("recent_final_trades", 4) or 4)
                    recent = trades.sort_values("exit_date").tail(lookback)
                    loss_count = int((recent["return_pct"] <= 0).sum())
                    avg_ret = float(recent["return_pct"].mean()) if len(recent) else 0.0
                    metrics["recent_final_trade_count"] = int(len(recent))
                    metrics["recent_final_trade_loss_count"] = loss_count
                    metrics["recent_final_trade_avg_return_pct"] = round(avg_ret, 4)
                    if len(recent) >= 2:
                        if (
                            loss_count >= int(cfg.get("wait_recent_loss_count", 3) or 3)
                            and avg_ret <= float(cfg.get("wait_recent_avg_return_ceiling", -2.0) or -2.0)
                        ):
                            final_state = self._bump_portfolio_state(final_state, "wait", "近期平仓连续失效", reasons)
                        elif (
                            loss_count >= int(cfg.get("selective_recent_loss_count", 2) or 2)
                            and avg_ret <= float(cfg.get("selective_recent_avg_return_ceiling", -0.5) or -0.5)
                        ):
                            final_state = self._bump_portfolio_state(final_state, "selective", "近期平仓表现走弱", reasons)

        orders = self._load_report_sheet_before_today("每日指令")
        if not orders.empty:
            final_exec = orders.get("最终执行", pd.Series(dtype=object)).astype(str)
            blocked = orders[final_exec == "拦截 BUY_OPEN"].copy()
            if "组合许可" in blocked.columns:
                combo_col = blocked["组合许可"].astype(str).str.strip()
                blocked = blocked[combo_col.isin(["", "组合正常"])].copy()
            report_dates = sorted(orders["报告日期"].dropna().unique())
            lookback_days = int(cfg.get("blocked_open_lookback_days", 5) or 5)
            recent_dates = set(report_dates[-lookback_days:])
            blocked_recent = blocked[blocked["报告日期"].isin(recent_dates)].copy()
            blocked_days = int(blocked_recent["报告日期"].nunique()) if not blocked_recent.empty else 0
            blocked_count = int(len(blocked_recent))
            metrics["recent_blocked_open_days"] = blocked_days
            metrics["recent_blocked_open_count"] = blocked_count
            if blocked_count > 0:
                if (
                    blocked_days >= int(cfg.get("wait_blocked_open_days", 3) or 3)
                    and blocked_count >= int(cfg.get("wait_blocked_open_count", 4) or 4)
                ):
                    final_state = self._bump_portfolio_state(final_state, "wait", "连续拦单过多", reasons)
                elif (
                    blocked_days >= int(cfg.get("selective_blocked_open_days", 2) or 2)
                    and blocked_count >= int(cfg.get("selective_blocked_open_count", 2) or 2)
                ):
                    final_state = self._bump_portfolio_state(final_state, "selective", "拦单开始集中出现", reasons)

        holdings = self._load_report_sheet_before_today("持仓记录")
        if not holdings.empty:
            last_date = holdings["报告日期"].max()
            snapshot = holdings[holdings["报告日期"] == last_date].copy()
            if "代码" in snapshot.columns:
                snapshot = snapshot[snapshot["代码"].astype(str) != "无"].copy()
            else:
                snapshot = pd.DataFrame()
            if not snapshot.empty and "浮盈估" in snapshot.columns:
                snapshot["浮盈估数值"] = snapshot["浮盈估"].map(self._parse_pct_text)
                pnl = pd.to_numeric(snapshot["浮盈估数值"], errors="coerce").dropna()
                pos_count = int(len(snapshot))
                avg_pnl = float(pnl.mean()) if not pnl.empty else 0.0
                loss_ratio = float((pnl < 0).mean()) if not pnl.empty else 0.0
                metrics["latest_holding_count"] = pos_count
                metrics["latest_holding_avg_pnl_pct"] = round(avg_pnl, 4)
                metrics["latest_holding_loss_ratio"] = round(loss_ratio, 4)
                min_count = int(cfg.get("open_position_min_count", 3) or 3)
                if pos_count >= min_count and not pnl.empty:
                    if (
                        loss_ratio >= float(cfg.get("wait_open_loss_ratio", 0.8) or 0.8)
                        and avg_pnl <= float(cfg.get("wait_open_avg_pnl_ceiling", -2.0) or -2.0)
                    ):
                        final_state = self._bump_portfolio_state(final_state, "wait", "存量持仓整体承压", reasons)
                    elif (
                        loss_ratio >= float(cfg.get("selective_open_loss_ratio", 0.67) or 0.67)
                        and avg_pnl <= float(cfg.get("selective_open_avg_pnl_ceiling", -1.0) or -1.0)
                    ):
                        final_state = self._bump_portfolio_state(final_state, "selective", "存量持仓开始转弱", reasons)

        comment = "；".join(reasons) if reasons else "组合层无额外限制"
        return {
            "final_state": final_state,
            "pointer_signal": self._portfolio_pointer_text(final_state),
            "allow_new_open": final_state == "normal",
            "allow_add": final_state == "normal",
            "comment": comment,
            "metrics": metrics,
        }

    def _merge_permission_layers(self, permission_result):
        base = dict(permission_result or {})
        portfolio = dict(self.portfolio_permission or {})
        stock_state = str(base.get("final_state", "normal") or "normal")
        portfolio_state = str(portfolio.get("final_state", "normal") or "normal")
        merged_state = stock_state if self._state_rank(stock_state) >= self._state_rank(portfolio_state) else portfolio_state

        base["stock_state"] = stock_state
        base["stock_pointer_signal"] = self._pointer_text(stock_state)
        base["portfolio_state"] = portfolio_state
        base["portfolio_signal"] = portfolio.get("pointer_signal", self._portfolio_pointer_text(portfolio_state))
        base["portfolio_comment"] = portfolio.get("comment", "")
        base["portfolio_metrics"] = portfolio.get("metrics", {})
        base["final_state"] = merged_state
        base["pointer_signal"] = self._pointer_text(merged_state)

        if portfolio_state == "wait":
            base["allow_new_open"] = False
            base["allow_add"] = False
        elif portfolio_state == "selective":
            base["allow_new_open"] = bool(base.get("allow_new_open", False)) and str(base.get("signal_grade", "")).upper() == "A"
            base["allow_add"] = False

        comment_parts = [str(base.get("comment", "")).strip()]
        if portfolio_state != "normal":
            comment_parts.append(f"组合层={portfolio.get('comment', '').strip() or self._portfolio_pointer_text(portfolio_state)}")
        base["comment"] = "；".join([part for part in comment_parts if part])
        return base

    def _apply_aqi_red_open_override(self, permission_result):
        result = dict(permission_result or {})
        portfolio_state = str(result.get("portfolio_state", "normal") or "normal")
        signal_grade = str(result.get("signal_grade", "") or "").upper()
        indicators = dict(result.get("indicators", {}) or {})
        portfolio_metrics = dict(result.get("portfolio_metrics", {}) or {})
        aqi_state = str(
            portfolio_metrics.get(
                "aqi_state",
                ((indicators.get("action_quality_index", {}) or {}).get("state", "yellow")),
            ) or "yellow"
        ).lower()

        if aqi_state != "red" or signal_grade != "A" or portfolio_state == "wait":
            return result

        efr_state = str(((indicators.get("followthrough_rate", {}) or {}).get("state", "")) or "").lower()
        rfr_state = str(((indicators.get("false_rebound_rate", {}) or {}).get("state", "")) or "").lower()
        hdp_state = str(((indicators.get("holding_decay_pressure", {}) or {}).get("state", "")) or "").lower()
        cross_state = str(((result.get("cross_section", {}) or {}).get("overlay_state", "normal")) or "normal").lower()
        tsi_red_streak = int(result.get("tsi_red_streak", 0) or 0)
        holding_loss_streak = int(result.get("holding_loss_ratio_red_streak", 0) or 0)

        hard_blocked = (
            (tsi_red_streak >= 3 and efr_state != "green")
            or (hdp_state == "red" and holding_loss_streak >= 2)
            or (cross_state == "wait")
        )
        if hard_blocked:
            return result

        result["allow_new_open"] = True
        result["allow_add"] = False
        result["aqi_red_open_override"] = True

        comment_parts = [str(result.get("comment", "")).strip()]
        override_note = "AQI=red仅禁加仓，A级新开仓保留试错"
        if override_note not in comment_parts:
            comment_parts.append(override_note)
        result["comment"] = "；".join([part for part in comment_parts if part])
        return result

    def _format_weighted_score(self, permission_result):
        value = permission_result.get("weighted_score", np.nan)
        try:
            value = float(value)
        except Exception:
            return ""
        if np.isnan(value):
            return ""
        return round(value, 2)

    def _build_order_row(self, symbol, action, price, strategy_signal, permission_result, final_execution):
        return {
            "报告日期": self._today_str(),
            "代码": symbol,
            "动作": action,
            "价格": price,
            "理由": strategy_signal,
            "策略信号": strategy_signal,
            "信号分级": str(permission_result.get("signal_grade", "") or ""),
            "指针信号": str(permission_result.get("pointer_signal", "") or ""),
            "指针分数": self._format_weighted_score(permission_result),
            "组合许可": str(permission_result.get("portfolio_signal", "") or ""),
            "指针备注": str(permission_result.get("comment", "") or ""),
            "最终执行": final_execution,
        }

    def _load_archived_entries(self):
        file_path = self.base_dir / "trades_history_archive.csv"
        if not file_path.exists():
            return set()
        try:
            df = pd.read_csv(file_path, encoding="utf-8-sig")
            if df.empty:
                return set()
            if ("symbol" not in df.columns) or ("entry_date" not in df.columns):
                return set()
            df["symbol"] = df["symbol"].astype(str).str.strip()
            df["entry_date"] = df["entry_date"].astype(str).str.strip()
            df = df[(df["symbol"] != "") & (df["entry_date"] != "")]
            # 只把“最终清仓”纳入自愈依据。stage=1.0 的第一次平仓不应清掉剩余半仓。
            if "stage" in df.columns:
                st = pd.to_numeric(df["stage"], errors="coerce")
                final_mask = st.isna() | (st <= 0.5 + 1e-12)
                df = df[final_mask]
            return set(zip(df["symbol"], df["entry_date"]))
        except Exception as e:
            print(f"[Warning] 读取归档交易失败，跳过持仓自愈: {e}")
            return set()

    def _load_first_exit_entries(self):
        file_path = self.base_dir / "trades_history_archive.csv"
        if not file_path.exists():
            return set()
        try:
            df = pd.read_csv(file_path, encoding="utf-8-sig")
            if df.empty:
                return set()
            if ("symbol" not in df.columns) or ("entry_date" not in df.columns):
                return set()
            df["symbol"] = df["symbol"].astype(str).str.strip()
            df["entry_date"] = df["entry_date"].astype(str).str.strip()
            df = df[(df["symbol"] != "") & (df["entry_date"] != "")]
            if "stage" in df.columns:
                st = pd.to_numeric(df["stage"], errors="coerce")
                df = df[st > 0.5 + 1e-12]
            else:
                return set()
            return set(zip(df["symbol"], df["entry_date"]))
        except Exception as e:
            print(f"[Warning] 读取第一次平仓归档失败: {e}")
            return set()

    def _load_latest_final_exit_dates(self):
        file_path = self.base_dir / "trades_history_archive.csv"
        if not file_path.exists():
            return {}
        try:
            df = pd.read_csv(file_path, encoding="utf-8-sig")
            if df.empty or ("symbol" not in df.columns) or ("exit_date" not in df.columns):
                return {}
            df["symbol"] = df["symbol"].astype(str).str.strip()
            df["exit_date"] = pd.to_datetime(df["exit_date"], errors="coerce")
            df = df[(df["symbol"] != "") & df["exit_date"].notna()]
            if "stage" in df.columns:
                st = pd.to_numeric(df["stage"], errors="coerce")
                final_mask = st.isna() | (st <= 0.5 + 1e-12)
                df = df[final_mask]
            if df.empty:
                return {}
            df = df.sort_values(["symbol", "exit_date"])
            latest = df.groupby("symbol")["exit_date"].last()
            return {str(sym): ts.date() for sym, ts in latest.items() if not pd.isna(ts)}
        except Exception as e:
            print(f"[Warning] 读取最终清仓日期失败: {e}")
            return {}

    def archive_trade(self, symbol, entry_info, exit_price, exit_date, reason, days_held=None):
        import csv
        file_path = self.base_dir / "trades_history_archive.csv"
        
        try:
            entry_p = float(entry_info.get("entry_price", 0.0))
            exit_p = float(exit_price)
            ret_pct = ((exit_p - entry_p) / entry_p * 100) if entry_p > 0 else 0.0
            
            record = {
                "symbol": symbol,
                "entry_date": str(entry_info.get("entry_date")),
                "entry_price": round(entry_p, 4),
                "exit_date": str(exit_date),
                "exit_price": round(exit_p, 4),
                "stage": entry_info.get("stage"),
                "days_held": entry_info.get("days_held") if days_held is None else days_held,
                "return_pct": round(ret_pct, 2),
                "reason": reason,
                "recorded_at": self._now().strftime("%Y-%m-%d %H:%M:%S")
            }

            file_exists = file_path.exists()
            if file_exists:
                # 避免同一天重复执行脚本时重复归档同一笔平仓记录
                with open(file_path, mode='r', newline='', encoding='utf-8-sig') as rf:
                    reader = csv.DictReader(rf)
                    for row in reader:
                        if (
                            row.get("symbol") == record["symbol"]
                            and row.get("entry_date") == record["entry_date"]
                            and row.get("exit_date") == record["exit_date"]
                            and row.get("reason") == record["reason"]
                        ):
                            print(f"[Skip] {symbol} 平仓归档已存在，跳过重复写入。")
                            return

            with open(file_path, mode='a', newline='', encoding='utf-8-sig') as f:
                writer = csv.DictWriter(f, fieldnames=record.keys())
                if not file_exists:
                    writer.writeheader()
                writer.writerow(record)
            stg = float(record.get("stage", 0.0) or 0.0)
            if stg > 0.5 + 1e-12:
                self.first_exit_entries.add((record["symbol"], record["entry_date"]))
            else:
                self.archived_entries.add((record["symbol"], record["entry_date"]))
                exit_dt = self._parse_date(record.get("exit_date"))
                if exit_dt is not None:
                    self.latest_final_exit_dates[record["symbol"]] = exit_dt
            print(f"[Archive] {symbol} 交易记录已保存")
        except Exception as e:
            print(f"[ArchiveError] {symbol}: {e}")

    def _normalize_stage(self, value):
        stage = float(value or 0.0)
        if stage <= 0:
            return 0.0
        return 1.0 if stage >= 0.75 else 0.5

    def _parse_date(self, value):
        ts = pd.to_datetime(value, errors="coerce")
        if pd.isna(ts):
            return None
        return ts.date()

    def _days_between(self, start_value, end_date):
        start_date = self._parse_date(start_value)
        if start_date is None:
            return 0
        return max(0, (end_date - start_date).days)

    def _find_execution_index(self, df, signal_date_text):
        signal_date = self._parse_date(signal_date_text)
        if signal_date is None or df.empty:
            return None
        dates = pd.to_datetime(df["date"]).dt.date
        later = dates[dates > signal_date]
        if later.empty:
            return None
        return int(later.index[0])

    def _trading_bars_since(self, df, ref_value):
        ref_date = self._parse_date(ref_value)
        if ref_date is None or df.empty:
            return None
        dates = pd.to_datetime(df["date"], errors="coerce").dt.date
        matches = dates[dates == ref_date]
        if not matches.empty:
            return int(len(df) - 1 - matches.index[-1])
        first_date = dates.iloc[0]
        if ref_date < first_date:
            return int(len(df))
        return None

    def _holding_bars_inclusive(self, df, entry_value):
        entry_date = self._parse_date(entry_value)
        if entry_date is None or df.empty:
            return 0
        dates = pd.to_datetime(df["date"], errors="coerce").dt.date
        if entry_date > dates.iloc[-1]:
            return 0
        return int((dates >= entry_date).sum())

    def _build_param_meta(self, params_entry):
        data_end_ts = pd.to_datetime((params_entry or {}).get("data_end_date"), errors="coerce")
        active_cycle = ""
        data_end_text = ""
        if not pd.isna(data_end_ts):
            active_cycle = str((data_end_ts + pd.offsets.MonthBegin(1)).to_period("M"))
            data_end_text = str(data_end_ts.date())
        return {
            "active_param_cycle": active_cycle,
            "active_param_data_end_date": data_end_text,
            "active_param_source_round": str((params_entry or {}).get("source_round", "") or ""),
        }

    def _infer_entry_param_meta(self, symbol, entry_value):
        entry_ts = pd.to_datetime(entry_value, errors="coerce")
        if pd.isna(entry_ts):
            return {
                "entry_param_cycle": "",
                "entry_param_data_end_date": "",
                "entry_param_source_round": "",
            }
        target_month = entry_ts.to_period("M")
        rows = self.params_history.get(str(symbol).strip(), [])
        eligible = [r for r in rows if r[0] <= target_month]
        if not eligible:
            return {
                "entry_param_cycle": "",
                "entry_param_data_end_date": "",
                "entry_param_source_round": "",
            }
        best = max(eligible, key=lambda x: (x[0], x[1]))
        item = best[2]
        return {
            "entry_param_cycle": str(best[0]),
            "entry_param_data_end_date": str(best[1].date()),
            "entry_param_source_round": str(item.get("source_round", "") or ""),
        }

    def _clear_pending_fields(self, state):
        out = dict(state) if isinstance(state, dict) else {}
        for key in ("pending_action", "pending_signal_date", "pending_reason", "pending_entry_atr"):
            out.pop(key, None)
        return out

    def _has_shadow_active(self, state):
        if not isinstance(state, dict):
            return False
        return bool(
            state.get("shadow_active", False)
            or str(state.get("shadow_pending_signal_date", "")).strip()
            or str(state.get("shadow_entry_date", "")).strip()
        )

    def _clear_shadow_fields(self, state):
        out = dict(state) if isinstance(state, dict) else {}
        for key in (
            "shadow_active",
            "shadow_signal_date",
            "shadow_origin_reason",
            "shadow_pending_signal_date",
            "shadow_pending_entry_atr",
            "shadow_entry_price",
            "shadow_entry_date",
            "shadow_entry_atr",
            "shadow_highest_close",
            "shadow_days_held",
        ):
            out.pop(key, None)
        return out

    def _settle_shadow_cycle(self, symbol, df, state, params, features):
        meta = {
            "shadow_active": False,
            "shadow_pending": False,
            "shadow_recovery_ok": False,
            "shadow_invalidated": False,
            "shadow_entry_price": 0.0,
            "shadow_entry_date": "",
            "comment": "",
        }
        if not self._has_shadow_active(state):
            return state, meta

        out = dict(state)
        out["shadow_active"] = True

        pending_signal_date = str(out.get("shadow_pending_signal_date", "")).strip()
        shadow_entry_date_text = str(out.get("shadow_entry_date", "")).strip()
        if pending_signal_date and not shadow_entry_date_text:
            exec_idx = self._find_execution_index(df, pending_signal_date)
            if exec_idx is not None:
                exec_row = df.iloc[exec_idx]
                exec_date = pd.to_datetime(exec_row["date"]).date()
                exec_price = float(exec_row["open"])
                signal_ref_close = float(out.get("shadow_highest_close", 0.0) or 0.0)
                if signal_ref_close <= 0.0:
                    signal_ref_close = float(exec_row.get("close", exec_price))
                out["shadow_entry_price"] = exec_price
                out["shadow_entry_date"] = exec_date.strftime("%Y-%m-%d")
                out["shadow_entry_atr"] = float(out.get("shadow_pending_entry_atr", 0.0) or 0.0)
                out["shadow_highest_close"] = signal_ref_close
                out["shadow_days_held"] = self._days_between(out["shadow_entry_date"], self._today_date())
                out["shadow_pending_signal_date"] = ""
                out["shadow_pending_entry_atr"] = 0.0
                shadow_entry_date_text = out["shadow_entry_date"]

        if not shadow_entry_date_text:
            meta["shadow_active"] = True
            meta["shadow_pending"] = True
            meta["comment"] = "影子周期待进入"
            return out, meta

        shadow_entry_price = float(out.get("shadow_entry_price", 0.0) or 0.0)
        shadow_entry_atr = float(out.get("shadow_entry_atr", 0.0) or 0.0)
        shadow_highest_close = float(out.get("shadow_highest_close", shadow_entry_price) or shadow_entry_price)
        if shadow_entry_price <= 0.0:
            out = self._clear_shadow_fields(out)
            meta["shadow_invalidated"] = True
            meta["comment"] = "影子周期缺少入场价"
            return out, meta

        current_close = float(np.asarray(features["close"], dtype=float)[-1]) if len(df) else shadow_entry_price
        current_high = float(np.asarray(features["high"], dtype=float)[-1]) if len(df) else shadow_entry_price
        current_low = float(np.asarray(features["low"], dtype=float)[-1]) if len(df) else shadow_entry_price
        atrv = np.asarray(features["atr"], dtype=float)
        signal_atr = float(atrv[-2]) if len(atrv) >= 2 else (float(atrv[-1]) if len(atrv) else np.nan)
        signal_close_ref = float(np.asarray(features["close"], dtype=float)[-2]) if len(df) >= 2 else current_close
        days_held = self._holding_bars_inclusive(df, shadow_entry_date_text)
        out["shadow_days_held"] = int(days_held)

        p_a1 = float(params.get("a1", 1.4))
        p_b2 = float(params.get("b2", 3.0))
        b2_eff = p_b2
        if FAST_DAYS > 0 and days_held >= FAST_DAYS and 0 < FAST_B2 < b2_eff:
            b2_eff = FAST_B2

        shadow_stop = np.nan
        shadow_tp2 = np.nan
        if np.isfinite(signal_atr):
            shadow_stop = shadow_highest_close - p_a1 * signal_atr
            shadow_tp2 = signal_close_ref + b2_eff * signal_atr

        exit_due = False
        exit_reason = ""
        if MAX_HOLD_DAYS > 0 and days_held >= MAX_HOLD_DAYS:
            exit_due = True
            exit_reason = "影子周期超时"
        elif not np.isnan(shadow_stop) and current_low <= shadow_stop:
            exit_due = True
            exit_reason = "影子周期触发止损"
        elif not np.isnan(shadow_tp2) and current_high >= shadow_tp2:
            exit_due = True
            exit_reason = "影子周期完成止盈"

        if exit_due:
            out = self._clear_shadow_fields(out)
            meta["shadow_invalidated"] = True
            meta["comment"] = exit_reason
            return out, meta

        delayed_cfg = (self.permission_config or {}).get("delayed_release", {})
        recovery_ok = False
        if delayed_cfg.get("allow_on_reentry_signal", True) and bool(np.asarray(features["entry_half"], dtype=bool)[-1]):
            recovery_ok = True
        if delayed_cfg.get("allow_on_strong_any", True) and bool(np.asarray(features["strong_any"], dtype=bool)[-1]):
            recovery_ok = True
        if delayed_cfg.get("allow_on_recovery_above_entry", True) and current_close >= shadow_entry_price:
            recovery_ok = True

        out["shadow_highest_close"] = max(shadow_highest_close, current_close)
        out["shadow_active"] = True
        meta["shadow_active"] = True
        meta["shadow_recovery_ok"] = recovery_ok
        meta["shadow_entry_price"] = shadow_entry_price
        meta["shadow_entry_date"] = shadow_entry_date_text
        meta["comment"] = "影子周期仍有效"
        return out, meta

    def _build_rebalance_sheet(self):
        today_str = self._today_str()
        actual_df_all = getattr(self, "actual_holdings_all_df", self.actual_holdings_df).copy()
        actual_df = self.actual_holdings_df.copy()
        if actual_df_all.empty:
            return pd.DataFrame([{
                "报告日期": today_str,
                "代码": "",
                "人工实际持仓": "",
                "人工成本价": "",
                "系统持仓": "",
                "系统目标持仓(次日)": "",
                "系统状态": "",
                "系统信号": "",
                "指针信号": "",
                "组合许可": "",
                "最终执行": "",
                "对账分类": "",
                "调仓建议": "请先填写人工实际持仓文件",
                "说明": str(self.actual_holdings_file),
            }])

        pos_df = pd.DataFrame(self.report_rows_pos)
        if not pos_df.empty and "代码" in pos_df.columns:
            pos_df["代码"] = pos_df["代码"].astype(str).str.strip()
        else:
            pos_df = pd.DataFrame(columns=["代码", "持仓", "状态备注"])

        ord_df = pd.DataFrame(self.orders)
        if not ord_df.empty and "代码" in ord_df.columns:
            ord_df["代码"] = ord_df["代码"].astype(str).str.strip()
        else:
            ord_df = pd.DataFrame(columns=["代码", "策略信号", "指针信号", "组合许可", "最终执行"])

        codes = sorted(set(actual_df["代码"].astype(str)) | set(pos_df.get("代码", pd.Series(dtype=str)).astype(str)) | set(ord_df.get("代码", pd.Series(dtype=str)).astype(str)))
        rows = []
        for code in codes:
            if not code or code == "无":
                continue
            actual_rows = actual_df_all[actual_df_all["代码"].astype(str) == code]
            pos_rows = pos_df[pos_df.get("代码", pd.Series(dtype=str)).astype(str) == code]
            ord_rows = ord_df[ord_df.get("代码", pd.Series(dtype=str)).astype(str) == code]

            actual_pos = str(actual_rows.iloc[0]["实际持仓"]) if not actual_rows.empty else ""
            actual_cost = str(actual_rows.iloc[0]["成本价"]) if not actual_rows.empty else ""
            actual_note = str(actual_rows.iloc[0]["备注"]) if not actual_rows.empty else ""
            sys_pos = str(pos_rows.iloc[0]["持仓"]) if not pos_rows.empty else ""
            sys_state = str(pos_rows.iloc[0]["状态备注"]) if not pos_rows.empty else ""
            strategy_signal = " / ".join([str(x) for x in ord_rows.get("策略信号", pd.Series(dtype=object)).dropna().astype(str).unique()])
            pointer_signal = " / ".join([str(x) for x in ord_rows.get("指针信号", pd.Series(dtype=object)).dropna().astype(str).unique()])
            portfolio_signal = " / ".join([str(x) for x in ord_rows.get("组合许可", pd.Series(dtype=object)).dropna().astype(str).unique()])
            final_execution = " / ".join([str(x) for x in ord_rows.get("最终执行", pd.Series(dtype=object)).dropna().astype(str).unique()])

            actual_stage = self._parse_actual_stage(actual_pos)
            sys_stage = self._parse_actual_stage(sys_pos)
            suggestion = ""
            explanation = actual_note
            target_stage = sys_stage
            reconcile_type = "无动作"
            if actual_stage > 0 and "执行 SELL_CLOSE" in final_execution:
                target_stage = 0.0
                reconcile_type = "次日卖出"
                suggestion = "次日优先卖出"
            elif actual_stage > 0 and "执行 BUY_ADD" in final_execution:
                target_stage = 1.0
                reconcile_type = "次日加仓"
                suggestion = "次日执行加仓"
            elif actual_stage > 0 and sys_stage <= 0 and "执行 BUY_OPEN" not in final_execution:
                target_stage = 0.0
                reconcile_type = "人工有仓系统无仓"
                suggestion = "人工持有但系统无仓，优先核对并决定是否退出"
            elif actual_stage > 0 and "执行 BUY_OPEN" in final_execution:
                target_stage = actual_stage
                reconcile_type = "避免重复买入"
                suggestion = "已人工持有，避免重复买入"
            elif actual_stage <= 0 and "执行 BUY_OPEN" in final_execution:
                target_stage = 0.5
                reconcile_type = "次日买入"
                suggestion = "次日人工买入"
            elif actual_stage > 0 and sys_stage > 0:
                target_stage = sys_stage
                reconcile_type = "继续持有"
                suggestion = "按系统继续管理"
            elif actual_stage <= 0 and sys_stage > 0:
                target_stage = sys_stage
                reconcile_type = "系统有仓人工未录入"
                suggestion = "系统有仓但人工未录入，先核对"
            elif final_execution:
                reconcile_type = "按指令处理"
                suggestion = "按最终执行处理"
            else:
                suggestion = "无动作"

            if actual_stage > 0 and sys_stage > 0 and abs(actual_stage - sys_stage) > 1e-9 and "执行 BUY_ADD" not in final_execution:
                reconcile_type = "仓位不一致"
                suggestion = "人工仓位与系统仓位不一致，先核对"

            target_stage_text = f"{target_stage*100:.0f}%" if target_stage > 0 else "0%"
            rows.append({
                "报告日期": today_str,
                "代码": code,
                "人工实际持仓": actual_pos,
                "人工成本价": actual_cost,
                "系统持仓": sys_pos,
                "系统目标持仓(次日)": target_stage_text,
                "系统状态": sys_state,
                "系统信号": strategy_signal,
                "指针信号": pointer_signal,
                "组合许可": portfolio_signal,
                "最终执行": final_execution,
                "对账分类": reconcile_type,
                "调仓建议": suggestion,
                "说明": explanation,
            })
        return pd.DataFrame(rows)

    def _print_rebalance_summary(self, df_reconcile):
        print("\n=== 人工对账调仓摘要 ===")
        if df_reconcile is None or df_reconcile.empty:
            print("(无对账结果)")
            return

        df = df_reconcile.copy()
        if "代码" not in df.columns:
            print("(无对账结果)")
            return
        df["代码"] = df["代码"].astype(str).str.strip()
        df = df[df["代码"] != ""].copy()
        if df.empty:
            print("(无对账结果)")
            return

        if "对账分类" in df.columns:
            summary = df["对账分类"].astype(str).value_counts().to_dict()
            if summary:
                print("分类统计:", "，".join([f"{k}={v}" for k, v in summary.items()]))

        actionable_types = [
            "次日买入",
            "次日卖出",
            "次日加仓",
            "仓位不一致",
            "人工有仓系统无仓",
            "系统有仓人工未录入",
        ]
        actionable = df[df.get("对账分类", pd.Series(dtype=object)).astype(str).isin(actionable_types)].copy()
        if actionable.empty:
            print("当前无需调仓，人工持仓与系统建议一致。")
            return

        cols = ["代码", "人工实际持仓", "系统目标持仓(次日)", "对账分类", "调仓建议"]
        actionable = actionable[cols]
        try:
            print(actionable.to_markdown(index=False))
        except Exception:
            print(actionable.to_string(index=False))

    def _settle_pending_order(self, symbol, df, state):
        if not isinstance(state, dict) or not state:
            return state, {"executed_today": False}

        pending_action = str(state.get("pending_action", "")).strip()
        pending_signal_date = str(state.get("pending_signal_date", "")).strip()
        if not pending_action or not pending_signal_date:
            return state, {"executed_today": False}

        exec_idx = self._find_execution_index(df, pending_signal_date)
        if exec_idx is None:
            return state, {"executed_today": False}

        exec_row = df.iloc[exec_idx]
        exec_date = pd.to_datetime(exec_row["date"]).date()
        exec_date_text = exec_date.strftime("%Y-%m-%d")
        exec_price = float(exec_row["open"])
        base_state = self._clear_pending_fields(state)
        exec_meta = {
            "executed_today": exec_date == self._today_date(),
            "executed_action": pending_action,
            "exec_date": exec_date,
            "exec_price": exec_price,
        }

        if pending_action == "BUY_OPEN":
            signal_ref_close = float(base_state.get("highest_close", 0.0) or 0.0)
            if signal_ref_close <= 0:
                signal_ref_close = float(exec_row.get("close", exec_price))
            settled = {
                "stage": 0.5,
                "entry_price": exec_price,
                "highest_close": signal_ref_close,
                "entry_date": exec_date_text,
                "last_entry_date": exec_date_text,
                "add_used": False,
                "tp1_hit_entryref": False,
                "addon_allowed": True,
                "entry_atr": float(base_state.get("pending_entry_atr", 0.0) or 0.0),
                "entry_param_cycle": str(base_state.get("entry_param_cycle", base_state.get("active_param_cycle", ""))),
                "entry_param_data_end_date": str(base_state.get("entry_param_data_end_date", base_state.get("active_param_data_end_date", ""))),
                "entry_param_source_round": str(base_state.get("entry_param_source_round", base_state.get("active_param_source_round", ""))),
                "active_param_cycle": str(base_state.get("active_param_cycle", "")),
                "active_param_data_end_date": str(base_state.get("active_param_data_end_date", "")),
                "active_param_source_round": str(base_state.get("active_param_source_round", "")),
                "days_held": self._days_between(exec_date_text, self._today_date()),
                "stop_loss": float(base_state.get("stop_loss", 0.0) or 0.0),
                "source": base_state.get("source", "open_exec")
            }
            return settled, exec_meta

        if pending_action == "BUY_ADD":
            entry_date_text = str(base_state.get("entry_date", "")) or exec_date_text
            settled = {
                "stage": 1.0,
                "entry_price": float(base_state.get("entry_price", exec_price) or exec_price),
                "highest_close": float(base_state.get("highest_close", base_state.get("entry_price", exec_price)) or exec_price),
                "entry_date": entry_date_text,
                "last_entry_date": exec_date_text,
                "add_used": True,
                "tp1_hit_entryref": bool(base_state.get("tp1_hit_entryref", False)),
                "addon_allowed": bool(base_state.get("addon_allowed", True)),
                "entry_atr": float(base_state.get("entry_atr", 0.0) or 0.0),
                "entry_param_cycle": str(base_state.get("entry_param_cycle", "")),
                "entry_param_data_end_date": str(base_state.get("entry_param_data_end_date", "")),
                "entry_param_source_round": str(base_state.get("entry_param_source_round", "")),
                "active_param_cycle": str(base_state.get("active_param_cycle", "")),
                "active_param_data_end_date": str(base_state.get("active_param_data_end_date", "")),
                "active_param_source_round": str(base_state.get("active_param_source_round", "")),
                "days_held": self._days_between(entry_date_text, self._today_date()),
                "stop_loss": float(base_state.get("stop_loss", 0.0) or 0.0),
                "source": base_state.get("source", "open_exec")
            }
            return settled, exec_meta

        days_held = self._days_between(base_state.get("entry_date"), exec_date)
        archive_state = dict(base_state)
        archive_state["days_held"] = days_held

        if pending_action == "SELL_HALF_FIRST":
            self.archive_trade(symbol, archive_state, exec_price, exec_date_text, "第一次平仓", days_held=days_held)
            entry_date_text = str(base_state.get("entry_date", "")) or exec_date_text
            settled = {
                "stage": 0.5,
                "entry_price": float(base_state.get("entry_price", exec_price) or exec_price),
                "highest_close": float(base_state.get("highest_close", base_state.get("entry_price", exec_price)) or exec_price),
                "entry_date": entry_date_text,
                "last_entry_date": str(base_state.get("last_entry_date", entry_date_text)),
                "add_used": True,
                "tp1_hit_entryref": True,
                "addon_allowed": bool(base_state.get("addon_allowed", True)),
                "entry_atr": float(base_state.get("entry_atr", 0.0) or 0.0),
                "entry_param_cycle": str(base_state.get("entry_param_cycle", "")),
                "entry_param_data_end_date": str(base_state.get("entry_param_data_end_date", "")),
                "entry_param_source_round": str(base_state.get("entry_param_source_round", "")),
                "active_param_cycle": str(base_state.get("active_param_cycle", "")),
                "active_param_data_end_date": str(base_state.get("active_param_data_end_date", "")),
                "active_param_source_round": str(base_state.get("active_param_source_round", "")),
                "days_held": self._days_between(entry_date_text, self._today_date()),
                "stop_loss": float(base_state.get("stop_loss", 0.0) or 0.0),
                "source": base_state.get("source", "open_exec"),
                "last_partial_signal_date": pending_signal_date,
                "last_partial_exec_date": exec_date_text
            }
            return settled, exec_meta

        if pending_action == "SELL_CLOSE":
            sell_reason = str(state.get("pending_reason", "") or "清仓")
            self.archive_trade(symbol, archive_state, exec_price, exec_date_text, sell_reason, days_held=days_held)
            return None, exec_meta

        return base_state, {"executed_today": False}

    def _load_positions(self):
        if not self.positions_file.exists(): return {}
        try:
            with open(self.positions_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                return {}
            clean = {}
            for sym, info in raw.items():
                if not isinstance(info, dict):
                    continue
                symbol = str(sym).strip()
                if not symbol:
                    continue
                pending_action = str(info.get("pending_action", "")).strip()
                shadow_active = bool(info.get("shadow_active", False)) or bool(str(info.get("shadow_pending_signal_date", "")).strip()) or bool(str(info.get("shadow_entry_date", "")).strip())
                stage = float(info.get("stage", 0.0) or 0.0)
                if stage <= 0 and not pending_action and not shadow_active:
                    continue
                stage = self._normalize_stage(stage)
                entry_price = float(info.get("entry_price", 0.0) or 0.0)
                highest_close = float(info.get("highest_close", entry_price) or entry_price)
                entry_date_text = str(info.get("entry_date", ""))
                # 启动即清理：凡是已归档平仓过的同笔 entry_date，不再视为真实持仓
                if stage > 0 and (symbol, entry_date_text) in self.archived_entries:
                    continue
                clean[symbol] = {
                    "stage": stage,
                    "entry_price": entry_price,
                    "highest_close": highest_close,
                    "entry_date": entry_date_text,
                    "last_entry_date": str(info.get("last_entry_date", entry_date_text)),
                    "add_used": bool(info.get("add_used", (stage >= 1.0) or ((symbol, entry_date_text) in self.first_exit_entries))),
                    "tp1_hit_entryref": bool(info.get("tp1_hit_entryref", False)),
                    "addon_allowed": bool(info.get("addon_allowed", True)),
                    "entry_atr": float(info.get("entry_atr", 0.0) or 0.0),
                    "entry_param_cycle": str(info.get("entry_param_cycle", "")),
                    "entry_param_data_end_date": str(info.get("entry_param_data_end_date", "")),
                    "entry_param_source_round": str(info.get("entry_param_source_round", "")),
                    "active_param_cycle": str(info.get("active_param_cycle", "")),
                    "active_param_data_end_date": str(info.get("active_param_data_end_date", "")),
                    "active_param_source_round": str(info.get("active_param_source_round", "")),
                    "days_held": int(info.get("days_held", 0) or 0),
                    "stop_loss": float(info.get("stop_loss", 0.0) or 0.0),
                    "source": info.get("source", "open_exec"),
                    "pending_action": pending_action,
                    "pending_signal_date": str(info.get("pending_signal_date", "")),
                    "pending_reason": str(info.get("pending_reason", "")),
                    "pending_entry_atr": float(info.get("pending_entry_atr", 0.0) or 0.0),
                    "last_partial_exec_date": str(info.get("last_partial_exec_date", "")),
                    "shadow_active": bool(info.get("shadow_active", False)),
                    "shadow_signal_date": str(info.get("shadow_signal_date", "")),
                    "shadow_origin_reason": str(info.get("shadow_origin_reason", "")),
                    "shadow_pending_signal_date": str(info.get("shadow_pending_signal_date", "")),
                    "shadow_pending_entry_atr": float(info.get("shadow_pending_entry_atr", 0.0) or 0.0),
                    "shadow_entry_price": float(info.get("shadow_entry_price", 0.0) or 0.0),
                    "shadow_entry_date": str(info.get("shadow_entry_date", "")),
                    "shadow_entry_atr": float(info.get("shadow_entry_atr", 0.0) or 0.0),
                    "shadow_highest_close": float(info.get("shadow_highest_close", 0.0) or 0.0),
                    "shadow_days_held": int(info.get("shadow_days_held", 0) or 0),
                }
            return clean
        except: return {}

    def _enrich_params_entry(self, item):
        out = dict(item) if isinstance(item, dict) else {}
        data_end = str(pd.to_datetime(out.get("data_end_date"), errors="coerce").date()) if pd.notna(pd.to_datetime(out.get("data_end_date"), errors="coerce")) else ""
        symbol = str(out.get("symbol", "")).strip()
        backtest_metrics = dict(out.get("backtest_metrics", {}) or {})
        review_metrics = self.review_metrics_index.get((symbol, data_end), {})
        for key, value in review_metrics.items():
            if key not in backtest_metrics or pd.isna(backtest_metrics.get(key)):
                backtest_metrics[key] = value
        out["backtest_metrics"] = backtest_metrics
        return out

    def _load_params(self):
        if not self.params_file.exists(): return {}
        try:
            with open(self.params_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return {}

            bucket = {}
            for item in data:
                if not isinstance(item, dict):
                    continue
                symbol = str(item.get("symbol", "")).strip()
                if not symbol:
                    continue
                d = pd.to_datetime(item.get("data_end_date"), errors="coerce")
                if pd.isna(d):
                    continue
                # data_end_date=当月末，参数用于下月，因此生效月份=下个月
                eff_month = (d + pd.offsets.MonthBegin(1)).to_period("M")
                bucket.setdefault(symbol, []).append((eff_month, d, item))

            self.params_history = bucket

            chosen = {}
            target_eff_month = pd.Period(pd.Timestamp(self._today_date()), freq="M")
            if self.param_pool_mode == "emergency_latest":
                for symbol, rows in bucket.items():
                    valid_rows = [r for r in rows if r[0] <= target_eff_month]
                    if not valid_rows:
                        continue
                    best = max(valid_rows, key=lambda x: (x[0], x[1]))
                    chosen[symbol] = self._enrich_params_entry(best[2])
                self.selected_param_cycle = f"<= {target_eff_month}"
            else:
                all_eff_months = [r[0] for rows in bucket.values() for r in rows]
                if not all_eff_months:
                    self.selected_param_cycle = ""
                    return {}
                exact_match = [m for m in all_eff_months if m == target_eff_month]
                if exact_match:
                    chosen_cycle = target_eff_month
                else:
                    eligible = [m for m in all_eff_months if m <= target_eff_month]
                    chosen_cycle = max(eligible) if eligible else min(all_eff_months)
                self.selected_param_cycle = str(chosen_cycle)
                for symbol, rows in bucket.items():
                    cycle_rows = [r for r in rows if r[0] == chosen_cycle]
                    if not cycle_rows:
                        continue
                    best = max(cycle_rows, key=lambda x: x[1])
                    chosen[symbol] = self._enrich_params_entry(best[2])
            return chosen
        except: return {}

    def _append_order_once(self, order_row):
        key = (
            order_row.get("报告日期"),
            order_row.get("代码"),
            order_row.get("动作"),
            order_row.get("最终执行"),
        )
        if key in self._order_keys:
            return
        self._order_keys.add(key)
        self.orders.append(order_row)

    def _load_trade_archive_df(self):
        path = self.base_dir / "trades_history_archive.csv"
        if not path.exists():
            return pd.DataFrame()
        try:
            df = pd.read_csv(path, encoding="utf-8-sig")
        except Exception:
            return pd.DataFrame()
        if "exit_date" in df.columns:
            df["exit_date"] = pd.to_datetime(df["exit_date"], errors="coerce")
        return df

    def _build_scan_context(self, symbol):
        tdx_path = self.tdx_dir / f"{symbol}.xlsx"
        if not tdx_path.exists():
            return None

        params_entry = self.params_map.get(symbol, {})
        params = params_entry.get("next_month_params", {})
        if not params:
            return None

        df = load_data(tdx_path)
        if self.run_date is not None and not df.empty:
            cutoff_date = pd.to_datetime(self._today_date())
            df = df[pd.to_datetime(df["date"], errors="coerce") < cutoff_date].reset_index(drop=True)
        if len(df) < 50:
            return None

        features = compute_left_strategy_features(df, params)
        reference = simulate_reference_positions(df, features, params)
        grade_meta = derive_signal_grade(params_entry, self.permission_config)
        latest_date = pd.to_datetime(df["date"].iloc[-1]).date()
        days_diff = (self._today_date() - latest_date).days
        is_stale = days_diff > 3
        signal_entry_today = bool(np.asarray(features["entry_half"], dtype=bool)[-1]) if len(df) else False
        return {
            "symbol": symbol,
            "df": df,
            "params": params,
            "params_entry": params_entry,
            "features": features,
            "reference": reference,
            "signal_grade": grade_meta.get("grade", "C"),
            "signal_meta": grade_meta,
            "has_signal": bool(signal_entry_today),
            "eligible": bool(len(df) >= 50 and not is_stale),
            "industry": self.industry_map.get(symbol, ""),
            "is_stale": bool(is_stale),
        }

    def _prepare_daily_market_context(self, symbols):
        self.prepared_symbol_contexts = {}
        scan_rows = []
        for symbol in symbols:
            ctx = self._build_scan_context(symbol)
            if ctx is None:
                continue
            self.prepared_symbol_contexts[symbol] = ctx
            scan_rows.append({
                "symbol": symbol,
                "eligible": ctx["eligible"],
                "signal_grade": ctx["signal_grade"],
                "has_signal": ctx["has_signal"],
                "industry": ctx["industry"],
            })

        trades_df = self._load_trade_archive_df()
        aqi_indicator, recent_final_trades = compute_global_aqi(
            trades_df=trades_df,
            history=self.state_history,
            config=self.permission_config,
        )
        recent_trade_rule = compute_recent_trade_rule(recent_final_trades)

        holdings = self._load_report_sheet_before_today("持仓记录")
        holding_loss_ratio_red = False
        if not holdings.empty:
            last_date = holdings["报告日期"].max()
            latest = holdings[holdings["报告日期"] == last_date].copy()
            if not latest.empty and "浮盈估" in latest.columns:
                latest["浮盈估数值"] = latest["浮盈估"].map(self._parse_pct_text)
                pnl = pd.to_numeric(latest["浮盈估数值"], errors="coerce").dropna()
                if len(pnl):
                    cfg = (self.permission_config or {}).get("portfolio_health", {})
                    pos_count = int(len(pnl))
                    loss_ratio = float((pnl < 0).mean())
                    avg_pnl = float(pnl.mean())
                    min_count = int(cfg.get("open_position_min_count", 3) or 3)
                    wait_loss_ratio = float(cfg.get("wait_open_loss_ratio", 0.8) or 0.8)
                    wait_avg_ceiling = float(cfg.get("wait_open_avg_pnl_ceiling", -2.0) or -2.0)
                    holding_loss_ratio_red = bool(
                        pos_count >= min_count
                        and loss_ratio >= wait_loss_ratio
                        and avg_pnl <= wait_avg_ceiling
                    )

        holding_loss_ratio_red_streak = 1 if holding_loss_ratio_red else 0
        for item in reversed(self.state_history):
            prev_flag = bool(((item.get("global", {}) or {}).get("holding_loss_ratio_red", False)))
            if prev_flag and holding_loss_ratio_red:
                holding_loss_ratio_red_streak += 1
            else:
                break

        cross_section_history = [((item.get("global", {}) or {}).get("cross_section", {}) or {}) for item in self.state_history]
        cross_section = compute_cross_section(
            scan_rows=scan_rows,
            config=self.permission_config,
            history_rows=cross_section_history,
        )

        self.market_context = {
            "scan_rows": scan_rows,
            "aqi_indicator": aqi_indicator,
            "recent_final_trades": recent_final_trades,
            "recent_trade_rule": recent_trade_rule,
            "holding_loss_ratio_red": bool(holding_loss_ratio_red),
            "holding_loss_ratio_red_streak": int(holding_loss_ratio_red_streak),
            "aqi_red_seen_before": any(
                str((((item.get("global", {}) or {}).get("indicators", {}) or {}).get("action_quality_index", {}) or {}).get("state", ""))
                == "red"
                for item in self.state_history
            ),
            "cross_section": cross_section,
            "state_history": self.state_history,
        }

    def _build_daily_state_payload(self):
        symbols_payload = {}
        for symbol, result in self.permission_results.items():
            symbols_payload[symbol] = {
                "final_state": str(result.get("final_state", "normal")),
                "pointer_signal": str(result.get("pointer_signal", "")),
                "signal_grade": str(result.get("signal_grade", "")),
                "weighted_score": result.get("weighted_score"),
                "comment": str(result.get("comment", "")),
                "controls": dict(result.get("controls", {}) or {}),
                "indicators": dict(result.get("indicators", {}) or {}),
            }

        portfolio_state = str(self.portfolio_permission.get("final_state", "normal") or "normal")
        return {
            "date": self._today_str(),
            "global": {
                "final_state": portfolio_state,
                "pointer_signal": str(self.portfolio_permission.get("pointer_signal", "组合正常")),
                "comment": str(self.portfolio_permission.get("comment", "")),
                "holding_loss_ratio_red": bool(self.market_context.get("holding_loss_ratio_red", False)),
                "holding_loss_ratio_red_streak": int(self.market_context.get("holding_loss_ratio_red_streak", 0)),
                "recent_trade_rule": dict(self.market_context.get("recent_trade_rule", {}) or {}),
                "cross_section": dict(self.market_context.get("cross_section", {}) or {}),
                "indicators": {
                    "action_quality_index": dict(self.market_context.get("aqi_indicator", {}) or {}),
                },
            },
            "symbols": symbols_payload,
        }

    def _append_transition_log(self, payload):
        prev = self.latest_state_snapshot if isinstance(self.latest_state_snapshot, dict) else {}
        rows = []
        prev_global = str((prev.get("global", {}) or {}).get("final_state", ""))
        curr_global = str((payload.get("global", {}) or {}).get("final_state", ""))
        if prev_global and prev_global != curr_global:
            rows.append({
                "date": payload.get("date", ""),
                "scope": "global",
                "symbol": "",
                "field": "final_state",
                "old_value": prev_global,
                "new_value": curr_global,
            })

        prev_symbols = prev.get("symbols", {}) or {}
        curr_symbols = payload.get("symbols", {}) or {}
        for symbol, curr in curr_symbols.items():
            old_state = str((prev_symbols.get(symbol, {}) or {}).get("final_state", ""))
            new_state = str(curr.get("final_state", ""))
            if old_state and old_state != new_state:
                rows.append({
                    "date": payload.get("date", ""),
                    "scope": "symbol",
                    "symbol": symbol,
                    "field": "final_state",
                    "old_value": old_state,
                    "new_value": new_state,
                })

        if not rows:
            return
        log_path = self.state_transition_log
        log_df = pd.DataFrame(rows)
        if log_path.exists():
            try:
                old = pd.read_csv(log_path, encoding="utf-8-sig")
                log_df = pd.concat([old, log_df], ignore_index=True)
            except Exception:
                pass
        log_df.to_csv(log_path, index=False, encoding="utf-8-sig")

    def process_symbol(self, symbol):
        ctx = self.prepared_symbol_contexts.get(symbol)
        if ctx is None:
            ctx = self._build_scan_context(symbol)
            if ctx is None:
                return
        self.run_backtest_open_mode(
            symbol,
            ctx["df"].copy(),
            ctx["params"],
            ctx["params_entry"],
            precomputed_context=ctx,
        )

    def run_backtest_open_mode(self, symbol, df, params, params_entry=None, precomputed_context=None):
        features = (precomputed_context or {}).get("features")
        if features is None:
            features = compute_left_strategy_features(df, params)
        reference = (precomputed_context or {}).get("reference")
        if reference is None:
            reference = simulate_reference_positions(df, features, params)
        param_meta = self._build_param_meta(params_entry)

        close = features["close"]
        high = features["high"]
        low = features["low"]
        atrv = np.asarray(features["atr"], dtype=float)
        entry_half = np.asarray(features["entry_half"], dtype=bool)
        strong_any = np.asarray(features["strong_any"], dtype=bool)

        p_a1 = float(params.get("a1", 1.4))
        p_b1 = float(params.get("b1", 1.8))
        p_b2 = float(params.get("b2", 3.0))
        p_addon = bool(params.get("add_on", True))
        p_cooldown = int(params.get("cooldown", 2))

        strategy_df = df[["date", "open", "high", "low", "close"]].copy()
        strategy_df["ma_mid"] = features["ma_mid"]
        strategy_df["up"] = features["up"]
        strategy_df["lo"] = features["lo"]
        strategy_df["dif"] = features["dif"]
        strategy_df["dea"] = features["dea"]
        strategy_df["hist"] = features["hist"]
        strategy_df["atr"] = atrv
        strategy_df["recent_touch"] = features["recent_touch"]
        strategy_df["bounced"] = features["bounced"]
        strategy_df["macd_ok"] = features["macd_ok"]
        strategy_df["forbid"] = features["forbid"]
        strategy_df["entry_half"] = entry_half
        strategy_df["strong_any"] = strong_any
        strategy_df["pos"] = reference["pos"]
        strategy_df["stop"] = reference["stop"]
        strategy_df["tp1"] = reference["tp1"]
        strategy_df["tp2"] = reference["tp2"]
        strategy_df["forced_exit"] = reference["forced_exit"]

        strat_path = self.strategy_dir / f"{symbol}_策略数据.xlsx"
        strategy_df.to_excel(strat_path, index=False)

        n = len(df)
        today_close = float(close[-1])
        today_atr = float(atrv[-1]) if len(atrv) else np.nan
        today_date = df["date"].iloc[-1]
        today_str = self._today_str()
        signal_entry_today = bool(entry_half[-1]) if n >= 1 else False
        signal_add_today = bool(strong_any[-1]) if n >= 1 else False
        signal_close_ref = float(close[-2]) if n >= 2 else today_close
        signal_atr = float(atrv[-2]) if n >= 2 else np.nan
        pending_entry_atr = float(atrv[-1]) if n >= 1 and not np.isnan(atrv[-1]) else 0.0

        sys_date = self._today_date()
        days_diff = (sys_date - today_date.date()).days
        is_stale = days_diff > 3
        date_note = f" ({days_diff}天前)" if days_diff > 0 else ""

        state = dict(self.current_positions_state.get(symbol, {}))
        state, exec_meta = self._settle_pending_order(symbol, df, state)
        state, shadow_meta = self._settle_shadow_cycle(symbol, df, state, params, features)
        if state:
            state["active_param_cycle"] = param_meta["active_param_cycle"]
            state["active_param_data_end_date"] = param_meta["active_param_data_end_date"]
            state["active_param_source_round"] = param_meta["active_param_source_round"]
            if float(state.get("stage", 0.0) or 0.0) > 0 and not str(state.get("entry_param_cycle", "")):
                inferred_entry_meta = self._infer_entry_param_meta(symbol, state.get("entry_date", ""))
                state["entry_param_cycle"] = inferred_entry_meta["entry_param_cycle"] or param_meta["active_param_cycle"]
                state["entry_param_data_end_date"] = inferred_entry_meta["entry_param_data_end_date"] or param_meta["active_param_data_end_date"]
                state["entry_param_source_round"] = inferred_entry_meta["entry_param_source_round"] or param_meta["active_param_source_round"]
            self.current_positions_state[symbol] = state
        else:
            self.current_positions_state.pop(symbol, None)
            state = {}

        if self.enable_permission:
            permission_result = evaluate_stock_permission(
                symbol=symbol,
                df=df,
                features=features,
                state=state,
                params=params,
                config=self.permission_config,
                params_entry=params_entry,
                market_context=self.market_context,
            )
            permission_result = self._merge_permission_layers(permission_result)
            permission_result = self._apply_aqi_red_open_override(permission_result)
        else:
            permission_result = {
                "symbol": symbol,
                "final_state": "normal",
                "pointer_signal": "未启用",
                "allow_new_open": True,
                "allow_add": True,
                "weighted_score": np.nan,
                "comment": "未启用许可层",
                "signal_grade": "",
                "signal_meta": {},
                "portfolio_state": "normal",
                "portfolio_signal": "组合未启用",
                "portfolio_comment": "组合层未启用",
                "stock_state": "normal",
                "stock_pointer_signal": "未启用",
                "indicators": {},
            }
        self.permission_results[symbol] = permission_result

        pending_action_current = str(state.get("pending_action", "")).strip()
        pending_signal_date = str(state.get("pending_signal_date", "")).strip()
        pending_reason_current = str(state.get("pending_reason", "")).strip()
        shadow_pending_signal_date = str(state.get("shadow_pending_signal_date", "")).strip()
        shadow_origin_reason = str(state.get("shadow_origin_reason", "")).strip()
        same_day_pending = bool(pending_action_current and pending_signal_date == today_str)
        carry_pending = bool(pending_action_current and not same_day_pending)
        executed_action_today = exec_meta.get("executed_action", "") if exec_meta.get("executed_today") else ""
        partial_exec_today = executed_action_today == "SELL_HALF_FIRST"
        shadow_active = bool(shadow_meta.get("shadow_active", False))

        if same_day_pending:
            order_reason = str(state.get("pending_reason", "")).strip()
            action_map = {
                "BUY_OPEN": ("BUY_OPEN", order_reason or "技术开仓"),
                "BUY_ADD": ("BUY_ADD", order_reason or "满足条件加仓"),
                "SELL_HALF_FIRST": ("SELL_CLOSE", order_reason or "SELL_HALF_FIRST"),
                "SELL_CLOSE": ("SELL_CLOSE", order_reason or "清仓"),
            }
            mapped_action, mapped_reason = action_map.get(pending_action_current, ("", ""))
            if mapped_action:
                self._append_order_once(self._build_order_row(
                    symbol=symbol,
                    action=mapped_action,
                    price="明日开盘",
                    strategy_signal=mapped_reason,
                    permission_result=permission_result,
                    final_execution=f"执行 {mapped_action}",
                ))

        actual_stage = self._normalize_stage(state.get("stage", 0.0))
        add_used = bool(state.get("add_used", actual_stage >= 1.0))
        entry_price = float(state.get("entry_price", today_close) or today_close)
        entry_atr = float(state.get("entry_atr", 0.0) or 0.0)
        saved_high = float(state.get("highest_close", entry_price) or entry_price)
        period_high = max(saved_high, today_close) if actual_stage > 0 else saved_high
        tp1_hit_entryref = bool(state.get("tp1_hit_entryref", False))
        addon_allowed = bool(state.get("addon_allowed", True))

        same_day_shadow_blocked = bool(
            actual_stage == 0.0
            and shadow_meta.get("shadow_pending", False)
            and shadow_pending_signal_date == today_str
        )
        same_day_shadow_reopen = bool(
            same_day_shadow_blocked
            and permission_result.get("allow_new_open", False)
        )
        if same_day_shadow_blocked and not permission_result.get("allow_new_open", False):
            self._append_order_once(self._build_order_row(
                symbol=symbol,
                action="BLOCKED",
                price="明日开盘",
                strategy_signal=shadow_origin_reason or "技术开仓",
                permission_result=permission_result,
                final_execution="拦截 BUY_OPEN",
            ))

        entry_date = pd.to_datetime(state.get("entry_date"), errors="coerce")
        if pd.isna(entry_date):
            entry_date = pd.Timestamp(today_date.date())
        days_held_real = self._holding_bars_inclusive(df, entry_date.strftime("%Y-%m-%d")) if actual_stage > 0 else 0

        signal_high = saved_high
        curr_stop = np.nan
        tp1 = np.nan
        tp2 = np.nan
        trigger_sell_half_first = False
        trigger_full_exit = False

        b1_eff, b2_eff = p_b1, p_b2
        if actual_stage > 0 and FAST_DAYS > 0 and days_held_real >= FAST_DAYS and not tp1_hit_entryref:
            if 0 < FAST_B1 < b1_eff:
                b1_eff = FAST_B1
            if 0 < FAST_B2 < b2_eff:
                b2_eff = FAST_B2

        if actual_stage > 0 and not np.isnan(signal_atr):
            curr_stop = signal_high - p_a1 * signal_atr
            if actual_stage >= 1.0:
                tp1 = signal_close_ref + b1_eff * signal_atr
            elif add_used:
                tp1 = np.nan
            else:
                tp2 = signal_close_ref + b2_eff * signal_atr

        if actual_stage > 0 and not tp1_hit_entryref and entry_atr > 0.0:
            if high[-1] >= (entry_price + p_b1 * entry_atr):
                tp1_hit_entryref = True
        if actual_stage > 0 and addon_allowed and DD_PCT_DISABLE_ADDON > 0.0 and entry_price > 0.0:
            if (entry_price - low[-1]) / max(entry_price, 1e-12) >= DD_PCT_DISABLE_ADDON:
                addon_allowed = False

        force_max_hold = actual_stage > 0 and MAX_HOLD_DAYS > 0 and days_held_real >= MAX_HOLD_DAYS and (not partial_exec_today)
        if force_max_hold:
            trigger_full_exit = True
        elif actual_stage >= 1.0:
            trigger_sell_half_first = bool((not np.isnan(tp1)) and high[-1] >= tp1)
            if (not trigger_sell_half_first) and (not np.isnan(curr_stop)) and (not partial_exec_today):
                trigger_full_exit = bool(low[-1] <= curr_stop)
        elif actual_stage > 0 and not np.isnan(curr_stop):
            if add_used:
                if not partial_exec_today:
                    trigger_full_exit = bool(low[-1] <= curr_stop)
            else:
                trigger_full_exit = bool((low[-1] <= curr_stop) or ((not np.isnan(tp2)) and (high[-1] >= tp2)))

        if partial_exec_today:
            trigger_full_exit = False

        trigger_add = False
        if actual_stage == 0.5 and p_addon and (not add_used) and addon_allowed and signal_add_today and (not is_stale):
            trigger_add = True

        buy_cooldown_active = False
        if actual_stage == 0.0 and p_cooldown > 0:
            last_exit_date = self.latest_final_exit_dates.get(symbol)
            if last_exit_date is not None:
                bars_since_exit = self._trading_bars_since(df, last_exit_date)
                if bars_since_exit is None:
                    bars_since_exit = max(0, (sys_date - last_exit_date).days)
                buy_cooldown_active = bars_since_exit < p_cooldown
                if signal_entry_today and buy_cooldown_active:
                    print(f"[{symbol}] 触发买入，但仍处于冷却期（最近清仓 {last_exit_date}）。")

        trigger_buy = (actual_stage == 0.0) and signal_entry_today and (not is_stale) and (not buy_cooldown_active)
        if shadow_active and not same_day_shadow_reopen:
            trigger_buy = False
        planned_action_today = pending_action_current if same_day_pending else ""
        did_first_sell_today = partial_exec_today
        did_final_sell_today = executed_action_today == "SELL_CLOSE"
        allow_new_signal = (not same_day_pending) and (not carry_pending)
        delayed_release_cfg = (self.permission_config or {}).get("delayed_release", {})
        trigger_delayed_buy = bool(
            delayed_release_cfg.get("enabled", True)
            and allow_new_signal
            and actual_stage == 0.0
            and shadow_active
            and shadow_meta.get("shadow_recovery_ok", False)
            and permission_result.get("allow_new_open", False)
            and (not is_stale)
        )

        if trigger_delayed_buy:
            strategy_action = "BUY_OPEN"
            origin_date = str(state.get("shadow_signal_date", "") or shadow_meta.get("shadow_entry_date", ""))
            strategy_signal = f"延迟放行开仓({origin_date})" if origin_date else "延迟放行开仓"
            decision = decide_execution(strategy_action, permission_result)
            self._append_order_once(self._build_order_row(
                symbol=symbol,
                action=decision["final_action"] or strategy_action,
                price="明日开盘",
                strategy_signal=strategy_signal,
                permission_result=permission_result,
                final_execution=decision["final_execution"],
            ))
            if decision["allow"]:
                pred_stop = (today_close - p_a1 * today_atr) if not np.isnan(today_atr) else 0.0
                state = self._clear_shadow_fields(state)
                state.update({
                    "stage": 0.0,
                    "entry_price": 0.0,
                    "highest_close": today_close,
                    "entry_date": "",
                    "last_entry_date": "",
                    "add_used": False,
                    "tp1_hit_entryref": False,
                    "addon_allowed": True,
                    "entry_atr": 0.0,
                    "entry_param_cycle": param_meta["active_param_cycle"],
                    "entry_param_data_end_date": param_meta["active_param_data_end_date"],
                    "entry_param_source_round": param_meta["active_param_source_round"],
                    "active_param_cycle": param_meta["active_param_cycle"],
                    "active_param_data_end_date": param_meta["active_param_data_end_date"],
                    "active_param_source_round": param_meta["active_param_source_round"],
                    "days_held": 0,
                    "stop_loss": float(pred_stop),
                    "source": "open_exec",
                    "pending_action": "BUY_OPEN",
                    "pending_signal_date": today_str,
                    "pending_reason": strategy_signal,
                    "pending_entry_atr": float(pending_entry_atr),
                })
                self.current_positions_state[symbol] = state
                planned_action_today = "BUY_OPEN"

        elif allow_new_signal and trigger_buy:
            strategy_action = "BUY_OPEN"
            strategy_signal = (shadow_origin_reason or "技术开仓") if same_day_shadow_reopen else "技术开仓"
            decision = decide_execution(strategy_action, permission_result)
            self._append_order_once(self._build_order_row(
                symbol=symbol,
                action=decision["final_action"] or strategy_action,
                price="明日开盘",
                strategy_signal=strategy_signal,
                permission_result=permission_result,
                final_execution=decision["final_execution"],
            ))
            if decision["allow"]:
                state = self._clear_shadow_fields(state)
                pred_stop = (today_close - p_a1 * today_atr) if not np.isnan(today_atr) else 0.0
                state = {
                    "stage": 0.0,
                    "entry_price": 0.0,
                    "highest_close": today_close,
                    "entry_date": "",
                    "last_entry_date": "",
                "add_used": False,
                "tp1_hit_entryref": False,
                "addon_allowed": True,
                "entry_atr": 0.0,
                "entry_param_cycle": param_meta["active_param_cycle"],
                "entry_param_data_end_date": param_meta["active_param_data_end_date"],
                "entry_param_source_round": param_meta["active_param_source_round"],
                "active_param_cycle": param_meta["active_param_cycle"],
                "active_param_data_end_date": param_meta["active_param_data_end_date"],
                "active_param_source_round": param_meta["active_param_source_round"],
                "days_held": 0,
                "stop_loss": float(pred_stop),
                "source": "open_exec",
                "pending_action": "BUY_OPEN",
                "pending_signal_date": today_str,
                    "pending_reason": strategy_signal,
                    "pending_entry_atr": float(pending_entry_atr),
                }
                self.current_positions_state[symbol] = state
                planned_action_today = "BUY_OPEN"
            else:
                if not self._has_shadow_active(state):
                    state = self._clear_shadow_fields(state)
                    state.update({
                        "stage": float(actual_stage),
                        "entry_price": float(state.get("entry_price", 0.0) or 0.0),
                        "highest_close": float(state.get("highest_close", today_close) or today_close),
                        "entry_date": str(state.get("entry_date", "")),
                        "last_entry_date": str(state.get("last_entry_date", "")),
                        "add_used": bool(state.get("add_used", False)),
                        "tp1_hit_entryref": bool(state.get("tp1_hit_entryref", False)),
                        "addon_allowed": bool(state.get("addon_allowed", True)),
                        "entry_atr": float(state.get("entry_atr", 0.0) or 0.0),
                        "entry_param_cycle": str(state.get("entry_param_cycle", "")),
                        "entry_param_data_end_date": str(state.get("entry_param_data_end_date", "")),
                        "entry_param_source_round": str(state.get("entry_param_source_round", "")),
                        "active_param_cycle": param_meta["active_param_cycle"],
                        "active_param_data_end_date": param_meta["active_param_data_end_date"],
                        "active_param_source_round": param_meta["active_param_source_round"],
                        "days_held": int(state.get("days_held", 0) or 0),
                        "stop_loss": float(state.get("stop_loss", 0.0) or 0.0),
                        "source": "open_exec",
                        "last_partial_signal_date": str(state.get("last_partial_signal_date", "")),
                        "last_partial_exec_date": str(state.get("last_partial_exec_date", "")),
                        "shadow_active": True,
                        "shadow_signal_date": today_str,
                        "shadow_origin_reason": strategy_signal,
                        "shadow_pending_signal_date": today_str,
                        "shadow_pending_entry_atr": float(pending_entry_atr),
                        "shadow_entry_price": 0.0,
                        "shadow_entry_date": "",
                        "shadow_entry_atr": 0.0,
                        "shadow_highest_close": float(today_close),
                        "shadow_days_held": 0,
                    })
                    self.current_positions_state[symbol] = state

        elif actual_stage > 0:
            if allow_new_signal and (trigger_sell_half_first or trigger_full_exit) and (not is_stale):
                sell_reason = "清仓" if trigger_full_exit else "SELL_HALF_FIRST"
                decision = decide_execution("SELL_CLOSE", permission_result)
                self._append_order_once(self._build_order_row(
                    symbol=symbol,
                    action=decision["final_action"] or "SELL_CLOSE",
                    price="明日开盘",
                    strategy_signal=sell_reason,
                    permission_result=permission_result,
                    final_execution=decision["final_execution"],
                ))
                if decision["allow"]:
                    stop_val = float(curr_stop) if not np.isnan(curr_stop) else float(state.get("stop_loss", 0.0) or 0.0)
                    state = {
                        "stage": float(actual_stage),
                        "entry_price": float(entry_price),
                        "highest_close": float(period_high),
                        "entry_date": entry_date.strftime("%Y-%m-%d"),
                        "last_entry_date": str(state.get("last_entry_date", entry_date.strftime("%Y-%m-%d"))),
                        "add_used": bool(add_used),
                        "tp1_hit_entryref": bool(tp1_hit_entryref or trigger_sell_half_first),
                        "addon_allowed": bool(addon_allowed),
                        "entry_atr": float(entry_atr),
                        "entry_param_cycle": str(state.get("entry_param_cycle", "")),
                        "entry_param_data_end_date": str(state.get("entry_param_data_end_date", "")),
                        "entry_param_source_round": str(state.get("entry_param_source_round", "")),
                        "active_param_cycle": param_meta["active_param_cycle"],
                        "active_param_data_end_date": param_meta["active_param_data_end_date"],
                        "active_param_source_round": param_meta["active_param_source_round"],
                        "days_held": int(days_held_real),
                        "stop_loss": stop_val,
                        "source": "open_exec",
                        "last_partial_signal_date": str(state.get("last_partial_signal_date", "")),
                        "last_partial_exec_date": str(state.get("last_partial_exec_date", "")),
                        "pending_action": "SELL_CLOSE" if trigger_full_exit else "SELL_HALF_FIRST",
                        "pending_signal_date": today_str,
                        "pending_reason": sell_reason
                    }
                    self.current_positions_state[symbol] = state
                    planned_action_today = state["pending_action"]
            else:
                if allow_new_signal and trigger_add:
                    strategy_action = "BUY_ADD"
                    strategy_signal = "满足条件加仓"
                    decision = decide_execution(strategy_action, permission_result)
                    self._append_order_once(self._build_order_row(
                        symbol=symbol,
                        action=decision["final_action"] or strategy_action,
                        price="明日开盘",
                        strategy_signal=strategy_signal,
                        permission_result=permission_result,
                        final_execution=decision["final_execution"],
                    ))
                    if decision["allow"]:
                        planned_action_today = "BUY_ADD"

                stop_val = float(curr_stop) if not np.isnan(curr_stop) else float(state.get("stop_loss", 0.0) or 0.0)
                state = {
                    "stage": float(actual_stage),
                    "entry_price": float(entry_price),
                    "highest_close": float(period_high),
                    "entry_date": entry_date.strftime("%Y-%m-%d"),
                    "last_entry_date": str(state.get("last_entry_date", entry_date.strftime("%Y-%m-%d"))),
                    "add_used": bool(add_used),
                    "tp1_hit_entryref": bool(tp1_hit_entryref),
                    "addon_allowed": bool(addon_allowed),
                    "entry_atr": float(entry_atr),
                    "entry_param_cycle": str(state.get("entry_param_cycle", "")),
                    "entry_param_data_end_date": str(state.get("entry_param_data_end_date", "")),
                    "entry_param_source_round": str(state.get("entry_param_source_round", "")),
                    "active_param_cycle": param_meta["active_param_cycle"],
                    "active_param_data_end_date": param_meta["active_param_data_end_date"],
                    "active_param_source_round": param_meta["active_param_source_round"],
                    "days_held": int(days_held_real),
                    "stop_loss": stop_val,
                    "source": "open_exec",
                    "last_partial_signal_date": str(state.get("last_partial_signal_date", "")),
                    "last_partial_exec_date": str(state.get("last_partial_exec_date", ""))
                }
                if planned_action_today:
                    reason_map = {
                        "BUY_ADD": "满足条件加仓",
                        "SELL_HALF_FIRST": "SELL_HALF_FIRST",
                        "SELL_CLOSE": "清仓",
                    }
                    state["pending_action"] = planned_action_today
                    state["pending_signal_date"] = today_str
                    state["pending_reason"] = reason_map.get(planned_action_today, str(state.get("pending_reason", "")))
                elif carry_pending:
                    state["pending_action"] = pending_action_current
                    state["pending_signal_date"] = pending_signal_date
                    state["pending_reason"] = pending_reason_current
                    state["pending_entry_atr"] = float(state.get("pending_entry_atr", 0.0) or 0.0)
                self.current_positions_state[symbol] = state

        # --- 2. 准备报表数据 ---
        if actual_stage > 0:
            pnl_pct = (today_close - entry_price) / entry_price if entry_price > 0 else 0.0
            if did_first_sell_today:
                status_note = "已减仓至50%"
            elif did_final_sell_today:
                status_note = "准备卖出"
            elif planned_action_today == "SELL_HALF_FIRST":
                status_note = f"持仓中{date_note}（计划减仓）"
            elif planned_action_today == "SELL_CLOSE":
                status_note = f"持仓中{date_note}（计划清仓）"
            elif planned_action_today == "BUY_ADD":
                status_note = f"持仓中{date_note}（计划加仓）"
            elif carry_pending:
                wait_map = {
                    "BUY_ADD": f"持仓中{date_note}（待执行加仓）",
                    "SELL_HALF_FIRST": f"持仓中{date_note}（待执行减仓）",
                    "SELL_CLOSE": f"持仓中{date_note}（待执行清仓）",
                }
                status_note = wait_map.get(pending_action_current, f"持仓中{date_note}")
            else:
                status_note = f"持仓中{date_note}"

            strat_info = self.monthly_strategy_map.get(symbol, "")
            stop_disp = f"{curr_stop:.2f}" if not np.isnan(curr_stop) else ""

            self.report_rows_pos.append({
                "报告日期": today_str,
                "代码": symbol,
                "持仓": f"{actual_stage*100:.0f}%",
                "当月策略": strat_info,
                "信号生成日": entry_date.strftime('%Y-%m-%d'),
                "持仓天": days_held_real,
                "现价": f"{today_close:.2f}",
                "止损价": stop_disp,
                "浮盈估": f"{pnl_pct:.2%}",
                "状态备注": status_note
            })

            self.dashboard_rows.append({
                "Symbol": symbol, "Pos": f"{actual_stage*100:.0f}%",
                "Days": days_held_real, "PnL": f"{pnl_pct:.2%}",
                "Strategy": strat_info
            })

    def save_results(self):
        # 1. 保存 JSON
        with open(self.positions_file, "w", encoding="utf-8") as f:
            json.dump(self.current_positions_state, f, indent=4, ensure_ascii=False)
        print(f"[System] positions.json 已更新: {len(self.current_positions_state)} 只")

        # 2. 保存持仓记录表
        today_str = self._today_str()
        df_new = pd.DataFrame(self.report_rows_pos)
        if df_new.empty:
            df_new = pd.DataFrame([{"报告日期": today_str, "代码": "无", "状态": "无持仓"}])
        else:
            cols = ["报告日期", "代码", "持仓", "当月策略", "信号生成日", "持仓天", "现价", "止损价", "浮盈估", "状态备注"]
            for c in cols: 
                if c not in df_new.columns: df_new[c] = ""
            df_new = df_new[cols]

        # 3. 保存每日指令表
        cols_ord = ["报告日期", "代码", "动作", "价格", "当月策略", "策略信号", "信号分级", "指针信号", "指针分数", "组合许可", "指针备注", "最终执行"]
        df_ord = pd.DataFrame(self.orders)
        if df_ord.empty:
            df_ord = pd.DataFrame([{
                "报告日期": today_str,
                "代码": "无",
                "动作": "无操作",
                "价格": "",
                "当月策略": "",
                "策略信号": "",
                "指针信号": "",
                "信号分级": "",
                "指针分数": "",
                "组合许可": "",
                "指针备注": "",
                "最终执行": "无操作"
            }])
        else:
            if "理由" in df_ord.columns and "策略信号" not in df_ord.columns:
                df_ord = df_ord.rename(columns={"理由": "策略信号"})
            df_ord['当月策略'] = df_ord['代码'].map(self.monthly_strategy_map).fillna("")
        for c in cols_ord:
            if c not in df_ord.columns: df_ord[c] = ""
        df_ord = df_ord[cols_ord]
        df_reconcile = self._build_rebalance_sheet()

        try:
            # 追加旧数据
            if self.report_file.exists():
                with pd.ExcelFile(self.report_file, engine='openpyxl') as xls:
                    if '持仓记录' in xls.sheet_names:
                        df_old = pd.read_excel(xls, '持仓记录')
                        df_old = df_old[df_old["报告日期"] != today_str]
                        df_new = pd.concat([df_new, df_old], ignore_index=True)
                    if '每日指令' in xls.sheet_names:
                        df_ord_old = pd.read_excel(xls, '每日指令')
                        if "理由" in df_ord_old.columns and "策略信号" not in df_ord_old.columns:
                            df_ord_old = df_ord_old.rename(columns={"理由": "策略信号"})
                        if "指针信号" not in df_ord_old.columns:
                            df_ord_old["指针信号"] = ""
                        if "信号分级" not in df_ord_old.columns:
                            df_ord_old["信号分级"] = ""
                        if "指针分数" not in df_ord_old.columns:
                            df_ord_old["指针分数"] = ""
                        if "组合许可" not in df_ord_old.columns:
                            df_ord_old["组合许可"] = ""
                        if "指针备注" not in df_ord_old.columns:
                            df_ord_old["指针备注"] = ""
                        if "最终执行" not in df_ord_old.columns:
                            df_ord_old["最终执行"] = ""
                        df_ord_old = df_ord_old[df_ord_old["报告日期"] != today_str]
                        df_ord = pd.concat([df_ord, df_ord_old], ignore_index=True)
            
            with pd.ExcelWriter(self.report_file, engine='openpyxl') as writer:
                df_new.to_excel(writer, sheet_name='持仓记录', index=False)
                df_ord.to_excel(writer, sheet_name='每日指令', index=False)
                df_reconcile.to_excel(writer, sheet_name='人工对账调仓', index=False)
            print(f"[System] 报表已更新: {self.report_file.name}")
            self._print_rebalance_summary(df_reconcile)
        except Exception as e:
            print(f"[Error] 报表写入失败: {e}")

        payload = self._build_daily_state_payload()
        self.daily_state_payload = payload
        write_latest_state(self.state_latest_file, payload)
        if str((self.latest_state_snapshot or {}).get("date", "")) != str(payload.get("date", "")):
            append_state_history(self.state_history_file, payload)
            self.state_history.append(payload)
        self._append_transition_log(payload)
        self.latest_state_snapshot = payload
        print(f"[System] 状态机快照已更新: {self.state_latest_file.name}")

    def run(self):
        print(f"======== 交易执行 v.25_StrategyMerge_AllSheets ({self._now().strftime('%H:%M')}) ========")
        print(f"TDX Source: {self.tdx_dir}")
        print(f"Param Mode: {self.param_pool_mode}")
        if self.selected_param_cycle:
            print(f"Param Cycle: {self.selected_param_cycle}")
        print(f"Actual Holdings File: {self.actual_holdings_file}")
        
        symbols = sorted(self.params_map.keys())
        print(f"Pool: {len(symbols)} stocks")
        self.orders = []
        self._order_keys = set()
        self.dashboard_rows = []
        self.report_rows_pos = []
        self.permission_results = {}
        self._prepare_daily_market_context(symbols)
        self.portfolio_permission = self._evaluate_portfolio_permission()
        if self.enable_permission:
            print(f"Portfolio Permission: {self.portfolio_permission.get('pointer_signal', '组合正常')}")
            print(f"Portfolio Comment: {self.portfolio_permission.get('comment', '组合层无额外限制')}")
        
        for sym in symbols:
            self.process_symbol(sym)
            
        print("\n=== 当前持仓状态 ===")
        if self.dashboard_rows:
            try:
                import tabulate
                disp_df = pd.DataFrame(self.dashboard_rows)
                if 'Strategy' in disp_df.columns:
                    disp_df['Strategy'] = disp_df['Strategy'].astype(str).apply(lambda x: (x[:15] + '..') if len(x) > 15 else x)
                print(disp_df.to_markdown(index=False))
            except:
                print(pd.DataFrame(self.dashboard_rows).to_string(index=False))
        else: print("(无)")
            
        print("\n=== 交易指令 (明日开盘执行) ===")
        if self.orders:
            try:
                import tabulate
                disp_ord = pd.DataFrame(self.orders).rename(columns={"代码":"Symbol", "动作":"Action", "价格":"Price"})
                # 这里如果只打印 self.orders 原始数据，是看不到策略的，因为策略是在 save_results 里才加到 DataFrame 的
                # 为了控制台也能看到，我们可以手动 map 一下用于显示
                disp_ord['Strategy'] = disp_ord['Symbol'].map(self.monthly_strategy_map).fillna("")
                print(disp_ord.to_markdown(index=False))
            except:
                print(pd.DataFrame(self.orders).to_string(index=False))
        else: print("(无)")
        
        self.save_results()
        print("======== 完成 ========")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Daily execution for left strategy.")
    parser.add_argument("--run-date", type=str, default=None, help="执行日期(YYYY-MM-DD)，用于历史回放。默认=系统日期")
    parser.add_argument("--tdx-dir", type=str, default=None, help="行情目录，默认 BASE_DIR.parent/TDX")
    parser.add_argument("--param-pool-mode", type=str, choices=["monthly_cycle", "emergency_latest"], default=None, help="参数池模式: monthly_cycle=仅使用最新生效周期股票池; emergency_latest=每只股票直接使用最新参数")
    parser.add_argument("--force-latest-params", action="store_true", help="兼容旧用法，等价于 --param-pool-mode emergency_latest")
    args = parser.parse_args()

    if args.force_latest_params:
        args.param_pool_mode = "emergency_latest"

    if args.param_pool_mode is None:
        if not sys.stdin or not sys.stdin.isatty():
            args.param_pool_mode = "monthly_cycle"
        else:
            try:
                print("\n========================================")
                print("  请选择参数池模式 (Param Pool Mode):")
                print("  1. 月度模式 (仅使用最新生效周期股票池)")
                print("  2. 紧急模式 (每只股票直接使用最新参数)")
                print("========================================")
                mode_input = input("请输入 1 或 2 (默认 1): ").strip() or "1"
                args.param_pool_mode = "emergency_latest" if mode_input == "2" else "monthly_cycle"
            except Exception:
                args.param_pool_mode = "monthly_cycle"

    BASE_DIR = Path(__file__).parent
    TDX_DIR = Path(args.tdx_dir).resolve() if args.tdx_dir else (BASE_DIR.parent / "TDX")
    STRATEGY_DIR = BASE_DIR / "Strategy_Data"
    
    PARAMS_FILE = BASE_DIR / "PRODUCTION_PARAMS_ACCU.json"
    if not PARAMS_FILE.exists(): PARAMS_FILE = BASE_DIR.parent / "PRODUCTION_PARAMS_ACCU.json"
    POS_FILE = BASE_DIR / "positions.json"
    REPORT_FILE = BASE_DIR / "左侧策略超跌反弹交易记录.xlsx"
    
    if not TDX_DIR.exists():
        print(f"[Error] 找不到 TDX 目录: {TDX_DIR}")
    else:
        if args.run_date is None:
            inferred_run_date = infer_next_run_date_from_tdx(TDX_DIR)
            if inferred_run_date is not None:
                args.run_date = inferred_run_date.strftime("%Y-%m-%d")
                print(f"[System] 未指定执行日期，默认使用下一个交易日: {args.run_date}")
            else:
                print("[System] 未能从 TDX 数据推断下一个交易日，将使用系统日期。")
        mgr = TradeManager(
            TDX_DIR, PARAMS_FILE, POS_FILE, REPORT_FILE, STRATEGY_DIR,
            run_date=args.run_date,
            param_pool_mode=args.param_pool_mode,
            force_latest_params=args.force_latest_params
        )
        mgr.run()
