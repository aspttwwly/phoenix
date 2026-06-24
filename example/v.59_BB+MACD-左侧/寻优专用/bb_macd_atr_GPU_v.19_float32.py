# -*- coding: utf-8 -*-
# bb_macd_atr_tuner_v9_optimized.py
# 优化内容：
# 1. [内存修复] 将 multiprocessing.Manager 移至主循环外，防止每只股票产生孤儿进程导致内存爆炸。
# 2. [内存修复] 增加 run_one_stock 函数封装，确保局部变量自动销毁。
# 3. [内存修复] 每次循环结束显式调用 gc.collect() 和清空 GPU 显存缓存。

import numpy as np
import pandas as pd
import json
import warnings
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from dataclasses import dataclass
from pathlib import Path
from dateutil.relativedelta import relativedelta
import time, argparse, hashlib, os, threading, gc
from typing import Optional, Tuple, List, Dict
import multiprocessing
import traceback

# === 并行与GPU锁机制 ===
_GLOBAL_GPU_LOCK = None

def _init_worker_process(lock):
    """进程池初始化函数：为每个子进程设置全局锁"""
    global _GLOBAL_GPU_LOCK
    _GLOBAL_GPU_LOCK = lock
    np.random.seed(int(time.time() * 1000) % 2**32)

class GpuLockContext:
    def __enter__(self):
        if _GLOBAL_GPU_LOCK is not None:
            _GLOBAL_GPU_LOCK.acquire()
    def __exit__(self, exc_type, exc_val, exc_tb):
        if _GLOBAL_GPU_LOCK is not None:
            _GLOBAL_GPU_LOCK.release()

# ---- 保存策略 ----
SAVE_PROFILE = None
@dataclass
class SaveProfile:
    plots: bool
    xlsx: bool
    registry: bool
    report: bool
    summary: bool

def resolve_save_profile(args) -> "SaveProfile":
    level = getattr(args, "save_level", None)
    def by_io(io_level: int, no_io: bool) -> "SaveProfile":
        if no_io: return SaveProfile(False, False, False, False, False)
        if io_level >= 2: return SaveProfile(True, True, True, True, True)
        if io_level == 1: return SaveProfile(False, False, True, True, True)
        return SaveProfile(False, False, False, False, False)
    if level:
        lv = str(level).lower()
        if lv == "full": sp = SaveProfile(True, True, True, True, True)
        elif lv == "lite": sp = SaveProfile(False, False, True, True, True)
        elif lv == "summary": sp = SaveProfile(False, False, False, False, True)
        else: sp = SaveProfile(False, False, False, False, False)
    else:
        io = int(getattr(args, "io_level", 2) or 2)
        sp = by_io(io_level=io, no_io=bool(getattr(args, "no_io", False)))
    if getattr(args, "no_plots", False): sp.plots = False
    if getattr(args, "no_xlsx",  False): sp.xlsx  = False
    return sp

# ---- 运行时反馈 ----
VERBOSE = False
PROGRESS_EVERY = 5
HEARTBEAT_SEC = 120

@dataclass
class RiskConfig:
    antitrend_on: bool = True
    antitrend_lookback: int = 5
    dd_pct_disable_addon: float = 0.08
    fast_days: int = 10
    fast_b1: float = 1.4
    fast_b2: float = 2.0

_RISK = RiskConfig()

def vprint(msg: str):
    if VERBOSE:
        ts = time.strftime("%H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)

class Heartbeat:
    def __init__(self, label: str, interval: Optional[int] = None):
        self.label = str(label)
        self.interval = int(interval or HEARTBEAT_SEC)
        self._stop = threading.Event()
        self._thr = None
        self._t0 = time.time()
    def _tick(self):
        while not self._stop.wait(self.interval):
            dt = int(time.time() - self._t0)
            extra = ""
            try:
                if ('USE_GPU' in globals()) and ('_HAS_CUPY' in globals()) and _HAS_CUPY and USE_GPU:
                    free_b, total_b = cp.cuda.runtime.memGetInfo()
                    extra = f" | GPU {(total_b-free_b)/1e9:.2f}/{total_b/1e9:.2f} GB"
            except Exception: pass
            vprint(f"[HB] {self.label} alive t+{dt}s{extra}")
    def __enter__(self):
        if VERBOSE and self.interval > 0:
            self._thr = threading.Thread(target=self._tick, daemon=True)
            self._thr.start()
        return self
    def __exit__(self, exc_type, exc, tb):
        try:
            if self._stop: self._stop.set()
            if self._thr and self._thr.is_alive(): self._thr.join(timeout=0.1)
        except Exception: pass

# ---------- 辅助函数 ----------
def _jsonify(obj):
    if isinstance(obj, dict):
        return {k: _jsonify(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [_jsonify(x) for x in obj]
    elif isinstance(obj, (np.integer, np.int64, np.int32)):
        return int(obj)
    elif isinstance(obj, (np.floating, np.float32, np.float32)):
        return float(obj) if np.isfinite(obj) else None
    elif isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    elif isinstance(obj, pd.Timestamp):
        return str(obj.date())
    elif hasattr(obj, "item"):
        return obj.item()
    return obj

def extract_trades(df, fees_bps=2.0, slip_bps=3.0):
    if len(df) == 0: return pd.DataFrame()
    pos = df['pos'].values
    open_ = df['open'].values if 'open' in df.columns else df['close'].values
    dates = df['date'].values
    trade_list = []
    entry_idx = 0
    in_trade = False
    for i in range(len(pos)):
        if pos[i] > 0 and not in_trade:
            in_trade = True
            entry_idx = i
        elif pos[i] == 0 and in_trade:
            in_trade = False
            sub = df.iloc[entry_idx:i+1]
            pnl = sub['pnl_gross'].sum() 
            turnover = sub['pos'].diff().abs().sum() + sub['pos'].iloc[0]
            cost = turnover * (fees_bps + slip_bps) / 10000.0
            net = pnl - cost
            trade_list.append({
                "entry_date": dates[entry_idx],
                "exit_date": dates[i],
                "entry_price": open_[entry_idx],
                "exit_price": open_[i],
                "pnl_net": net,
                "pnl_pct": net, 
                "hold_days": i - entry_idx
            })
    return pd.DataFrame(trade_list)

# ---------- CLI工具 ----------
def _parse_bt_range(bt_start, bt_end, bt_range):
    if bt_range and (not bt_start and not bt_end):
        s,e = bt_range.split(":")
        bt_start, bt_end = s.strip() or None, e.strip() or None
    s = pd.to_datetime(bt_start).normalize() if bt_start else None
    e = pd.to_datetime(bt_end).normalize() if bt_end else None
    return s, e

def _clip_by_window(df, start, end):
    out = df.copy()
    if "date" in out.columns:
        out["date"] = pd.to_datetime(out["date"])
        if start: out = out[out["date"] >= start]
        if end:   out = out[out["date"] <= end]
        return out.reset_index(drop=True)
    if {"entry_date", "exit_date"}.issubset(out.columns):
        out["entry_date"] = pd.to_datetime(out["entry_date"])
        out["exit_date"]  = pd.to_datetime(out["exit_date"])
        if start: out = out[out["exit_date"]  >= start]
        if end:   out = out[out["entry_date"] <= end]
        return out.reset_index(drop=True)
    return out

def _month_from_ts(ts): return pd.Timestamp(ts).strftime("%Y-%m")

def _calc_monthly_returns(sig_df):
    df = sig_df.copy()
    if "pnl_net" not in df.columns:
        trn = df["pos"].diff().abs().fillna(df["pos"].abs())
        df["pnl_net"] = df["pnl_gross"] - trn * (2.0 + 3.0) / 10000.0
    df["month"] = pd.to_datetime(df["date"]).dt.to_period("M").dt.to_timestamp()
    mret = df.groupby("month")["pnl_net"].apply(lambda x: (1.0 + x.fillna(0.0)).prod() - 1.0).reset_index(name="pnl_net")
    mret["cum_equity"] = (1.0 + mret["pnl_net"]).cumprod()
    return mret

def plot_equity_curve(df, out_path, title="Equity Curve"):
    if SAVE_PROFILE is not None and not SAVE_PROFILE.plots: return
    plt.figure(figsize=(12, 6))
    if 'equity' in df.columns:
        plt.plot(df['date'], df['equity'], label='Equity', linewidth=1.5)
    else:
        cum = (1 + df['pnl_net'].fillna(0)).cumprod()
        plt.plot(df['date'], cum, label='Equity', linewidth=1.5)
    if 'drawdown' in df.columns:
        plt.fill_between(df['date'], 1 + df['drawdown'], 1, color='red', alpha=0.1, label='Drawdown')
    plt.title(title)
    plt.grid(True, linestyle='--', alpha=0.5)
    plt.legend()
    plt.gca().xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    plt.tight_layout()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(out_path, dpi=150)
    except Exception: pass
    plt.close()

def plot_positions_curve(sig_df, out_path, title="Positions"):
    if SAVE_PROFILE is not None and not SAVE_PROFILE.plots: return
    df = sig_df.copy()
    plt.figure(figsize=(12,4))
    plt.step(df["date"], df["pos"], where="post")
    plt.ylim(-0.05, 1.05)
    plt.title(title); plt.grid(True, linestyle="--", alpha=0.4)
    plt.gca().xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=150); plt.close()

def plot_price_bbands_signals(price_df, indicator_df, signal_df, out_path, title="Price & Signals"):
    if SAVE_PROFILE is not None and not SAVE_PROFILE.plots: return
    df = signal_df.copy()
    fig, ax1 = plt.subplots(figsize=(14, 7))
    ax1.plot(df['date'], df['close'], label='Close', color='black', alpha=0.7, linewidth=1)
    ax1.set_ylabel('Price')
    diff = df['pos'].diff().fillna(0)
    entries = df[diff > 0]
    exits = df[diff < 0]
    ax1.scatter(entries['date'], entries['close'], marker='^', color='green', s=50, label='Entry', zorder=5)
    ax1.scatter(exits['date'], exits['close'], marker='v', color='red', s=50, label='Exit', zorder=5)
    if 'stop' in df.columns:
        ax1.plot(df['date'], df['stop'], color='orange', linestyle=':', alpha=0.5, label='Stop')
    ax2 = ax1.twinx()
    ax2.fill_between(df['date'], df['pos'], 0, color='blue', alpha=0.1, step='post', label='Position')
    ax2.set_ylim(0, 2)
    ax2.set_yticks([])
    plt.title(title)
    ax1.legend(loc='upper left')
    ax1.grid(True, alpha=0.3)
    ax1.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, dpi=150); plt.close()

# ========= 搜索空间解析工具 =========
def _space_to_lists(space: dict):
    keys = list(space.keys())
    choices = []
    for k in keys:
        v = space[k]
        if isinstance(v, (list, tuple, np.ndarray)):
            choices.append(list(v))
        elif isinstance(v, dict) and v.get("type") == "int":
            low, high = int(v["low"]), int(v["high"])
            step = int(v.get("step", 1))
            choices.append(list(range(low, high + 1, step)))
        elif isinstance(v, dict) and v.get("type") == "float":
            low, high = float(v["low"]), float(v["high"])
            step = float(v.get("step", 0.1))
            count = int(round((high - low) / step)) + 1
            choices.append([low + i * step for i in range(max(count, 1))])
        else:
            choices.append([v])
    return keys, choices

def _choices_of(space: dict, key: str, fallback: list):
    v = space.get(key, fallback)
    try:
        import numpy as _np
    except Exception:
        class _np: ndarray = tuple 

    if isinstance(v, dict) and v.get("type") in ("int", "float"):
        t = v["type"]
        low, high = v.get("low"), v.get("high")
        step = v.get("step", 1 if t == "int" else 0.1)
        if t == "int":
            low, high, step = int(low), int(high), int(step)
            return list(range(low, high + 1, step))
        else:
            low, high, step = float(low), float(high), float(step)
            n = int(round((high - low) / step)) + 1
            return [low + i * step for i in range(max(n, 1))]
            
    if isinstance(v, (list, tuple, set, getattr(_np, "ndarray", tuple))):
        return list(v)
    return [v]

# ========== Numba / GPU ==========
try:
    from numba import njit
    _HAS_NUMBA = True
except Exception:
    _HAS_NUMBA = False
    def njit(*args, **kwargs): return lambda f: f

try:
    from pymoo.core.problem import ElementwiseProblem
    from pymoo.algorithms.moo.nsga2 import NSGA2
    from pymoo.termination import get_termination
    from pymoo.core.evaluator import Evaluator
    try: from pymoo.optimize import minimize
    except: from pymoo.optimize.minimize import minimize
    _HAS_PYMOO = True
except Exception:
    _HAS_PYMOO = False

USE_GPU = False  # [修改] 强制关闭 GPU，防止多进程死锁，且 CPU Numba 对日线数据更快
_GPU_MIN_N = 500
try:
    import cupy as cp
    _HAS_CUPY = True
except Exception:
    cp = None; _HAS_CUPY = False

def _xp(use_gpu): return cp if (USE_GPU and _HAS_CUPY and use_gpu) else np
def _as_xp(a, xp): return xp.asarray(np.asarray(a, dtype=np.float32))
def _to_series(x, idx, xp): return pd.Series(cp.asnumpy(x) if (_HAS_CUPY and xp is cp) else x, index=idx, dtype="float32")
def _rolling_mean(x, n, xp):
    c = xp.cumsum(x, dtype=xp.float32)
    out = xp.full_like(x, xp.nan, dtype=xp.float32)
    out[n-1:] = (c[n-1:] - xp.concatenate([xp.array([0.0], dtype=xp.float32), c[:-n]])) / n
    return out
def _rolling_std(x, n, xp):
    m = _rolling_mean(x, n, xp); m2 = _rolling_mean(x*x, n, xp)
    return xp.sqrt(xp.maximum(m2 - m*m, 0.0)), m

@njit(cache=True, fastmath=True)
def _ema1d_cpu(x, span):
    alpha = 2.0 / (span + 1.0); y = np.empty_like(x); y[0] = x[0]
    for i in range(1, x.shape[0]): y[i] = alpha * x[i] + (1.0 - alpha) * y[i-1]
    return y
def _ema1d(x, span, xp):
    return cp.asarray(_ema1d_cpu(cp.asnumpy(x), span)) if xp is not np else _ema1d_cpu(x, span)

# ========= 基础指标 =========
def bbands(close, n=20, k=2.0):
    xp = _xp(len(close)>=_GPU_MIN_N); x = _as_xp(close.values, xp)
    sd, m = _rolling_std(x, n, xp); up = m+k*sd; lo = m-k*sd
    return _to_series(m, close.index, xp), _to_series(up, close.index, xp), _to_series(lo, close.index, xp)

def macd(close, fast=12, slow=26, signal=9):
    xp = _xp(len(close)>=_GPU_MIN_N); x = _as_xp(close.values, xp)
    dif = _ema1d(x,fast,xp) - _ema1d(x,slow,xp); dea = _ema1d(dif,signal,xp)
    return _to_series(dif,close.index,xp), _to_series(dea,close.index,xp), _to_series(dif-dea,close.index,xp)

def atr(df, n=14):
    xp = _xp(len(df)>=_GPU_MIN_N)
    h, l, c = _as_xp(df['high'].values, xp), _as_xp(df['low'].values, xp), _as_xp(df['close'].values, xp)
    prev_c = xp.empty_like(c); prev_c[0]=c[0]; prev_c[1:]=c[:-1]
    tr = xp.maximum(h-l, xp.maximum(xp.abs(h-prev_c), xp.abs(l-prev_c)))
    return _to_series(_rolling_mean(tr, n, xp), df.index, xp)

# === 指标银行 (IndBank) ===
class IndBank:
    def __init__(self, df, space):
        self.df = df.reset_index(drop=True).copy()
        self.dates = pd.to_datetime(self.df['date']).values
        self.N = len(self.df)
        self.use_gpu = (USE_GPU and _HAS_CUPY and self.N >= _GPU_MIN_N)
        xp = cp if self.use_gpu else np
        
        self.bb, self.atr, self.macd = {}, {}, {}
        
        with GpuLockContext():
            c_ = _as_xp(self.df['close'].values, xp)
            
            # BB
            for n in sorted(set(map(int, _choices_of(space, "bb_n", [20]))) | {20, 60}):
                sd, m = _rolling_std(c_, int(n), xp)
                self.bb[int(n)] = (m if not self.use_gpu else cp.asnumpy(m), sd if not self.use_gpu else cp.asnumpy(sd))
                
            # ATR
            h, l = _as_xp(self.df['high'].values, xp), _as_xp(self.df['low'].values, xp)
            pc = xp.empty_like(c_); pc[0]=c_[0]; pc[1:]=c_[:-1]
            tr = xp.maximum(h-l, xp.maximum(xp.abs(h-pc), xp.abs(l-pc)))
            for n in sorted(set(map(int, _choices_of(space, "atr_n", [14])))):
                v = _rolling_mean(tr, int(n), xp)
                self.atr[int(n)] = v if not self.use_gpu else cp.asnumpy(v)
                
            # MACD
            fast_l = sorted(set(map(int, _choices_of(space, "macd_fast", [12]))))
            slow_l = sorted(set(map(int, _choices_of(space, "macd_slow", [26]))))
            sig_l  = sorted(set(map(int, _choices_of(space, "macd_signal",[9]))))
            cache_ema = {}
            def get_ema(s): 
                if s not in cache_ema: cache_ema[s] = _ema1d(c_, int(s), xp)
                return cache_ema[s]
            for f in fast_l:
                for s in slow_l:
                    if s <= f: continue
                    dif = get_ema(f) - get_ema(s)
                    for si in sig_l:
                        dea = _ema1d(dif, int(si), xp)
                        hist = dif - dea
                        if self.use_gpu:
                            self.macd[(f,s,si)] = (cp.asnumpy(dif), cp.asnumpy(dea), cp.asnumpy(hist))
                        else:
                            self.macd[(f,s,si)] = (dif, dea, hist)
            
            # 清理显存
            if self.use_gpu:
                del c_, h, l, pc, tr, cache_ema
                cp.get_default_memory_pool().free_all_blocks()

    def find_range(self, t_start, t_end_excl):
        i0 = int(np.searchsorted(self.dates, np.datetime64(t_start), side="left"))
        i1 = int(np.searchsorted(self.dates, np.datetime64(t_end_excl), side="left"))
        return max(0, min(i0, self.N)), max(0, min(i1, self.N))
    def get_bbands(self, n, k, i0=0, i1=None):
        m, sd = self.bb[int(n)]
        if i1 is None: i1=self.N
        return m[i0:i1], m[i0:i1]+k*sd[i0:i1], m[i0:i1]-k*sd[i0:i1]
    def get_atr(self, n, i0=0, i1=None):
        return self.atr[int(n)][i0:i1 if i1 is not None else self.N]
    def get_macd(self, f, s, si, i0=0, i1=None):
        d, de, h = self.macd[(f,s,si)]
        if i1 is None: i1=self.N
        return d[i0:i1], de[i0:i1], h[i0:i1]

# ====== 逐日持仓状态机 ======
PENDING_NONE = 0
PENDING_BUY_HALF = 1
PENDING_BUY_ADD = 2
PENDING_SELL_HALF = 3
PENDING_SELL_ALL = 4


@njit(cache=True, fastmath=True)
def _compute_t1_pnl_gross(open_, close, pos):
    pnl = np.zeros(len(pos), dtype=np.float32)
    for i in range(1, len(pos)):
        prev_close = float(close[i - 1])
        open_today = float(open_[i])
        close_today = float(close[i])
        if prev_close <= 0.0 or open_today <= 0.0:
            continue
        pnl_gap = ((open_today / prev_close) - 1.0) * float(pos[i - 1])
        pnl_intra = ((close_today / open_today) - 1.0) * float(pos[i])
        pnl[i] = pnl_gap + pnl_intra
    return pnl


@njit(cache=True, fastmath=True)
def _simulate_positions(
    open_, close, low, high, atrv,
    entry_half, strong_any, add_on, cooldown,
    a1, b1, b2,
    rc_dd_pct, rc_fast_days, rc_fast_b1, rc_fast_b2,
    use_prev_for_levels=False
):
    pos, stop, tp1, tp2, _, _, _, _, _, _, _, _, _, _, _, _, _ = _simulate_positions_stateful(
        open_, close, low, high, atrv,
        entry_half, strong_any, add_on, cooldown,
        a1, b1, b2,
        rc_dd_pct, rc_fast_days, rc_fast_b1, rc_fast_b2,
        use_prev_for_levels,
        0,
        0.0, False, 0, 0,
        False, True, False, 0.0, 0.0,
        0.0, PENDING_NONE, 0.0
    )
    return pos, stop, tp1, tp2

@njit(cache=True, fastmath=True)
def _rolling_window_all_true(arr_bool, window):
    n = len(arr_bool)
    out = np.zeros(n, dtype=np.bool_)
    if window > n: return out
    curr = 0
    for i in range(window):
        if arr_bool[i]: curr += 1
    if curr == window: out[window-1] = True
    for i in range(window, n):
        if arr_bool[i]: curr += 1
        if arr_bool[i-window]: curr -= 1
        if curr == window: out[i] = True
    return out

@njit(cache=True, fastmath=True)
def _rolling_window_any_true(arr_bool, window):
    n = len(arr_bool)
    out = np.zeros(n, dtype=np.bool_)
    if window > n: return out
    curr = 0
    for i in range(window):
        if arr_bool[i]: curr += 1
    if curr > 0: out[window-1] = True
    for i in range(window, n):
        if arr_bool[i]: curr += 1
        if arr_bool[i-window]: curr -= 1
        if curr > 0: out[i] = True
    return out

@njit(cache=True, fastmath=True)
def _simulate_positions_stateful(
    open_, close, low, high, atrv,
    entry_half, strong_any, add_on, cooldown,
    a1, b1, b2,
    rc_dd_pct, rc_fast_days, rc_fast_b1, rc_fast_b2,
    use_prev_for_levels,
    max_hold_days,
    init_pos, init_full_flag, init_cooldown_left, init_days_in,
    init_tp1_hit_entryref, init_addon_allowed, init_add_used, init_entry_px, init_entry_atr,
    init_highest_close, init_pending_action, init_pending_entry_atr
):
    N = close.shape[0]
    pos = np.zeros(N, dtype=np.float32)
    stop = np.full(N, np.nan, dtype=np.float32)
    tp1 = np.full(N, np.nan, dtype=np.float32)
    tp2 = np.full(N, np.nan, dtype=np.float32)
    forced = np.zeros(N, dtype=np.bool_)

    full_flag = init_full_flag
    cooldown_left = init_cooldown_left
    days_in = init_days_in
    tp1_hit_entryref = init_tp1_hit_entryref
    addon_allowed = init_addon_allowed
    add_used = init_add_used
    entry_px = init_entry_px
    entry_atr = init_entry_atr
    highest_close = init_highest_close
    pending_action = int(init_pending_action)
    pending_entry_atr = float(init_pending_entry_atr)

    close_ref = close if not use_prev_for_levels else np.concatenate((close[:1], close[:-1]))
    atr_ref   = atrv  if not use_prev_for_levels else np.concatenate((atrv[:1],  atrv[:-1]))

    for i in range(N):
        prev_pos = init_pos if i == 0 else pos[i-1]
        nxt = prev_pos
        did_partial_exit = False
        partial_exec_today = False

        if pending_action == PENDING_BUY_HALF:
            nxt = 0.5
            full_flag = False
            add_used = False
            addon_allowed = True
            tp1_hit_entryref = False
            entry_px = float(open_[i])
            entry_atr = pending_entry_atr if pending_entry_atr > 0.0 else (atr_ref[i] if not np.isnan(atr_ref[i]) else 0.0)
            if highest_close <= 0.0 and i > 0:
                highest_close = float(close[i - 1])
        elif pending_action == PENDING_BUY_ADD:
            nxt = 1.0
            full_flag = True
            add_used = True
        elif pending_action == PENDING_SELL_HALF:
            nxt = 0.5
            full_flag = False
            add_used = True
            partial_exec_today = True
        elif pending_action == PENDING_SELL_ALL:
            nxt = 0.0
            full_flag = False
            cooldown_left = cooldown
            addon_allowed = True
            add_used = False
            tp1_hit_entryref = False
            entry_px = 0.0
            entry_atr = 0.0
            highest_close = 0.0
            days_in = 0
        pending_action = PENDING_NONE
        pending_entry_atr = 0.0

        if nxt > 0.0:
            if prev_pos > 0.0:
                days_in += 1
            else:
                days_in = 1
        else:
            days_in = 0
            highest_close = 0.0

        signal_high = highest_close

        b1_eff, b2_eff = b1, b2
        if nxt > 0.0 and rc_fast_days > 0 and days_in >= rc_fast_days and not tp1_hit_entryref:
            if rc_fast_b1 > 0 and rc_fast_b1 < b1_eff: b1_eff = rc_fast_b1
            if rc_fast_b2 > 0 and rc_fast_b2 < b2_eff: b2_eff = rc_fast_b2

        if nxt > 0.0 and not np.isnan(atr_ref[i]):
            stop[i] = signal_high - a1 * atr_ref[i]
            tp1[i]  = close_ref[i] + b1_eff * atr_ref[i]
            tp2[i]  = close_ref[i] + b2_eff * atr_ref[i]

        if nxt > 0.0:
            if not tp1_hit_entryref:
                base_atr = entry_atr if entry_atr > 0 else 1e-12
                if high[i] >= (entry_px + b1 * base_atr): tp1_hit_entryref = True
            if addon_allowed and rc_dd_pct > 0.0:
                if (entry_px - low[i])/max(entry_px, 1e-12) >= rc_dd_pct: addon_allowed = False

        if nxt > 0.0 and max_hold_days > 0 and days_in >= max_hold_days and not partial_exec_today:
            pending_action = PENDING_SELL_ALL
            forced[i] = True
        elif nxt >= 1.0:
            if not np.isnan(tp1[i]) and high[i] >= tp1[i]:
                pending_action = PENDING_SELL_HALF
                did_partial_exit = True
            elif (not partial_exec_today) and (not np.isnan(stop[i])) and low[i] <= stop[i]:
                pending_action = PENDING_SELL_ALL
        elif nxt > 0.0 and not np.isnan(stop[i]):
            if add_used:
                if (not partial_exec_today) and low[i] <= stop[i]:
                    pending_action = PENDING_SELL_ALL
            else:
                if low[i] <= stop[i]:
                    pending_action = PENDING_SELL_ALL
                elif (not np.isnan(tp2[i])) and high[i] >= tp2[i]:
                    pending_action = PENDING_SELL_ALL

        if pending_action == PENDING_NONE:
            if nxt <= 1e-12:
                if cooldown_left == 0 and entry_half[i]:
                    pending_action = PENDING_BUY_HALF
                    pending_entry_atr = atrv[i] if not np.isnan(atrv[i]) else 0.0
                    highest_close = float(close[i])
            elif add_on and addon_allowed and (not add_used) and nxt == 0.5 and strong_any[i] and not did_partial_exit and not partial_exec_today:
                pending_action = PENDING_BUY_ADD

        if nxt > 0.0 and close[i] > highest_close:
            highest_close = close[i]

        pos[i] = nxt
        if cooldown_left > 0 and nxt <= 1e-12:
            cooldown_left -= 1

    last_pos = pos[-1] if N>0 else 0.0
    return (pos, stop, tp1, tp2, forced, last_pos, full_flag, cooldown_left, days_in,
            tp1_hit_entryref, addon_allowed, add_used, entry_px, entry_atr, highest_close,
            pending_action, pending_entry_atr)

# ========= 策略 (慢路径) =========
def generate_bbands_macd_atr_signals(
    df, bb_n=20, bb_k=2.0, bounce_days=2,
    macd_fast=12, macd_slow=26, macd_signal=9, macd_mode='hist_up', macd_window=2,
    atr_n=14, a1=1.4, b1=1.8, b2=3.0, add_on=True, cooldown=2,
    risk: Optional[RiskConfig] = None
):
    use_prev_for_levels = bool(os.environ.get("EXEC_MODE", "orders_at_open") == "orders_at_open")
    risk = risk or _RISK
    df = df.copy().reset_index(drop=True)

    ma_mid, up, lo = bbands(df['close'], n=bb_n, k=bb_k)
    dif, dea, hist = macd(df['close'], fast=macd_fast, slow=macd_slow, signal=macd_signal)
    atrv = atr(df, n=atr_n)

    touched = (df['close'] <= lo).fillna(False)
    back_above = (df['close'] > lo).fillna(False)
    run_id = (back_above != back_above.shift(1, fill_value=False)).cumsum()
    consec = back_above.groupby(run_id).cumcount() + 1
    consec = consec.where(back_above, 0)
    bounced = back_above & (consec >= int(bounce_days))

    if macd_mode == 'hist_up':
        hist_up = (hist > 0) & (hist.diff() > 0)
        macd_ok = (hist_up.rolling(macd_window).sum() >= macd_window)
        strong = ((dif.shift(1) <= dea.shift(1)) & (dif > dea))
    else:
        cross_up = ((dif.shift(1) <= dea.shift(1)) & (dif > dea))
        macd_ok = cross_up.rolling(macd_window).max().astype(bool)
        strong = (hist > 0) & (hist.diff() > 0)

    m20, _, _ = bbands(df['close'], n=20, k=0.0)
    m60, _, _ = bbands(df['close'], n=60, k=0.0)
    slope_neg = (m20 - m20.shift(risk.antitrend_lookback)) < 0 if risk.antitrend_on else pd.Series(False, index=df.index)
    forbid = (m20 < m60) & slope_neg if risk.antitrend_on else pd.Series(False, index=df.index)

    idx = np.arange(len(df))
    last_touch = pd.Series(np.where(touched.values, idx, np.nan)).ffill()
    touch_lookback = max(5, int(bb_n))
    recent_touch = pd.Series((idx - last_touch.fillna(-1).astype(int).values) <= touch_lookback, index=df.index)
    
    cond_price = bounced & recent_touch
    entry_half = (cond_price & macd_ok & (~forbid)).to_numpy(dtype=np.bool_)
    strong_any = (strong.rolling(macd_window).max().astype(bool) if add_on else pd.Series(False, index=df.index)).to_numpy(dtype=np.bool_)

    pos, stop, tp1, tp2 = _simulate_positions(
        df['open'].to_numpy(dtype=np.float32),
        df['close'].to_numpy(dtype=np.float32),
        df['low'].to_numpy(dtype=np.float32),
        df['high'].to_numpy(dtype=np.float32),
        atrv.to_numpy(dtype=np.float32),
        entry_half, strong_any, bool(add_on),
        int(cooldown), float(a1), float(b1), float(b2),
        float(risk.dd_pct_disable_addon), int(risk.fast_days), float(risk.fast_b1), float(risk.fast_b2),
        use_prev_for_levels=use_prev_for_levels
    )

    pnl_gross = _compute_t1_pnl_gross(
        df['open'].to_numpy(dtype=np.float32),
        df['close'].to_numpy(dtype=np.float32),
        pos
    )
    out = df[['date','open','high','low','close']].copy()
    out['pos'] = pos
    out['pnl_gross'] = pnl_gross
    out['stop'], out['tp1'], out['tp2'] = stop, tp1, tp2
    return out

# ========= 策略 (快速路径) =========
def generate_signals_fast(
    df_slice: pd.DataFrame, bank: 'IndBank',
    bb_n=20, bb_k=2.0, bounce_days=2, macd_fast=12, macd_slow=26, macd_signal=9,
    macd_mode='hist_up', macd_window=2, atr_n=14, a1=1.4, b1=1.8, b2=3.0, add_on=True, cooldown=2,
    risk: Optional[RiskConfig] = None
):
    use_prev_for_levels = bool(os.environ.get("EXEC_MODE", "orders_at_open") == "orders_at_open")
    risk = risk or _RISK
    t0 = pd.to_datetime(df_slice['date'].iloc[0])
    t1 = pd.to_datetime(df_slice['date'].iloc[-1]) + pd.Timedelta(days=1)
    i0, i1 = bank.find_range(t0, t1)

    ma, up, lo = bank.get_bbands(bb_n, bb_k, i0, i1)
    dif, dea, hist = bank.get_macd(macd_fast, macd_slow, macd_signal, i0, i1)
    atrv = bank.get_atr(atr_n, i0, i1)

    close = bank.df['close'].values[i0:i1]
    low   = bank.df['low'].values[i0:i1]
    high  = bank.df['high'].values[i0:i1]
    
    back_above = close > lo
    touched    = close <= lo
    
    change = np.concatenate(([True], back_above[1:] != back_above[:-1]))
    run_id = change.cumsum()
    consec = np.zeros(len(close), dtype=np.int32)
    
    @njit(cache=True)
    def _calc_consec(ba, rid):
        out = np.zeros_like(rid, dtype=np.int32)
        cnt = 0
        last = -1
        for i in range(len(ba)):
            if ba[i]:
                if rid[i] != last:
                    cnt = 0
                    last = rid[i]
                cnt += 1
                out[i] = cnt
            else:
                out[i] = 0
        return out
        
    consec = _calc_consec(back_above, run_id)
    bounced = back_above & (consec >= int(bounce_days))
    
    idx = np.arange(len(close))
    mask = touched
    _last_idx = np.where(mask, idx, 0)
    last_touch_idx = np.maximum.accumulate(_last_idx)
    _has_touched = np.maximum.accumulate(mask)
    dist = idx - last_touch_idx
    touch_lookback = max(5, int(bb_n))
    recent_touch = (_has_touched & (dist <= touch_lookback))
    
    cond_price = bounced & recent_touch

    hist_diff = np.zeros_like(hist)
    hist_diff[1:] = hist[1:] - hist[:-1]
    hist_up = (hist > 0) & (hist_diff > 0)
    
    if macd_mode == 'hist_up':
        macd_ok = _rolling_window_all_true(hist_up, int(macd_window))
        dif_prev = np.concatenate(([np.nan], dif[:-1]))
        dea_prev = np.concatenate(([np.nan], dea[:-1]))
        strong = (dif_prev <= dea_prev) & (dif > dea)
    else:
        dif_prev = np.concatenate(([np.nan], dif[:-1]))
        dea_prev = np.concatenate(([np.nan], dea[:-1]))
        cross_up = (dif_prev <= dea_prev) & (dif > dea)
        macd_ok = _rolling_window_any_true(cross_up, int(macd_window))
        strong = hist_up

    m20, _, _ = bank.get_bbands(20, 0.0, i0, i1)
    m60, _, _ = bank.get_bbands(60, 0.0, i0, i1)
    
    slope_neg = np.zeros(len(close), dtype=np.bool_)
    if risk.antitrend_on and risk.antitrend_lookback > 0:
        look = int(risk.antitrend_lookback)
        if len(m20) > look:
            slope_neg[look:] = (m20[look:] - m20[:-look]) < 0
            
    forbid = np.zeros(len(close), dtype=np.bool_)
    if risk.antitrend_on:
        forbid = (m20 < m60) & slope_neg

    entry_half = cond_price & macd_ok & (~forbid)
    
    strong_any = np.zeros(len(close), dtype=np.bool_)
    if add_on:
        strong_any = _rolling_window_any_true(strong, int(macd_window))

    pos, stop, tp1, tp2 = _simulate_positions(
        bank.df['open'].values[i0:i1], close, low, high, atrv,
        entry_half, strong_any, bool(add_on), int(cooldown), float(a1), float(b1), float(b2),
        float(risk.dd_pct_disable_addon), int(risk.fast_days), float(risk.fast_b1), float(risk.fast_b2),
        use_prev_for_levels=use_prev_for_levels
    )
    
    dates = bank.dates[i0:i1]
    
    pnl_gross = _compute_t1_pnl_gross(bank.df['open'].values[i0:i1], close, pos)
    
    out = pd.DataFrame({
        "date": dates,
        "close": close,
        "pos": pos,
        "pnl_gross": pnl_gross
    })
    
    return out

# ========= 评估 (计算 R2) =========
def compute_metrics(pnl_net: pd.Series):
    pnl_net = pnl_net.dropna()
    
    if len(pnl_net) == 0:
        return {"ann_ret": 0.0, "sharpe": 0.0, "mdd": 0.0, "calmar": 0.0, "r_squared": 0.0}
    
    if len(pnl_net) < 5:
        equity = (1 + pnl_net).cumprod()
        ann_ret = float(equity.iloc[-1] - 1.0) if len(equity) > 0 else 0.0
        return {"ann_ret": ann_ret, "sharpe": 0.0, "mdd": 0.0, "calmar": 0.0, "r_squared": 0.0}
    
    mu = pnl_net.mean() * 252
    sig = pnl_net.std(ddof=0) * np.sqrt(252)
    sharpe = mu / sig if sig > 1e-12 else 0.0
    
    equity = (1 + pnl_net).cumprod()
    peak = np.maximum.accumulate(equity.values)
    dd = equity.values / peak - 1.0
    mdd = dd.min() if len(dd) else 0.0
    
    days = len(equity)
    if days > 0:
        ann_ret = equity.values[-1] ** (252 / days) - 1
    else:
        ann_ret = 0.0
    
    calmar = (ann_ret / abs(mdd)) if (np.isfinite(mdd) and mdd < 0 and abs(mdd) > 1e-12) else 0.0
    if np.isfinite(mdd) and mdd == 0: 
        calmar = 0.0
    
    y = equity.values.astype(float)
    x = np.arange(len(y), dtype=np.float32)
    r_squared = 0.0
    if len(x) > 2:
        try:
            var_x = float(np.var(x))
            var_y = float(np.var(y))
            if var_x > 1e-12 and var_y > 1e-12:
                dx = x - x.mean()
                dy = y - y.mean()
                cov_xy = float(np.mean(dx * dy))
                corr = cov_xy / np.sqrt(var_x * var_y)
                if np.isfinite(corr):
                    r_squared = float(corr ** 2)
        except Exception:
            r_squared = 0.0

    return {"ann_ret": ann_ret, "sharpe": sharpe, "mdd": mdd, "calmar": calmar, "r_squared": r_squared}

def _count_trades_fast(pos_arr: np.ndarray)->int:
    if len(pos_arr)==0: return 0
    prev=np.concatenate(([0.0], pos_arr[:-1])); return int(((prev==0.0)&(pos_arr>0.0)).sum())

def _compute_pnl_net(sig_df: pd.DataFrame, fees_bps=2.0, slip_bps=3.0):
    trn = sig_df['pos'].diff().abs().fillna(sig_df['pos'].abs())
    return sig_df['pnl_gross'] - trn * (fees_bps + slip_bps) / 10000.0

def evaluate_once(df, params, fees_bps=2.0, slip_bps=3.0, need_trades=False, bank=None, drop_head:int=0):
    if bank is not None:
        sig = generate_signals_fast(df, bank, **params, risk=_RISK)
    else:
        sig = generate_bbands_macd_atr_signals(df, **params, risk=_RISK)
    pnl_net = _compute_pnl_net(sig, fees_bps, slip_bps)
    if int(drop_head) > 0 and len(sig) > int(drop_head):
        sig = sig.iloc[int(drop_head):].reset_index(drop=True)
        pnl_net = pnl_net.iloc[int(drop_head):].reset_index(drop=True)
    metrics = compute_metrics(pnl_net)
    if need_trades:
        sig = sig.copy(); sig['pnl_net'] = pnl_net
        trades_df = extract_trades(sig, fees_bps, slip_bps)
        hit_rate=float((trades_df['pnl_net']>0).mean()) if len(trades_df) else np.nan
        n_trades=len(trades_df)
    else:
        pos_arr = sig['pos'].to_numpy(dtype=np.float32); hit_rate=np.nan; n_trades=_count_trades_fast(pos_arr)
    metrics['hit_rate']=hit_rate; return metrics, pnl_net, n_trades

@dataclass
class WFSets:
    train_months: int = 18
    test_months: int = 3
    warmup_days: int = 60
    purged_horizon_days: int = 0
    embargo_days: int = 0

# 替换整个函数的判断逻辑，增加 pareto_calmar_ret 模式

GOAL_OPTION_TO_MODE = {
    1: "sharpe_first",
    2: "min_mdd",
    3: "pareto_calmar_ret",
}

GOAL_MODE_TO_LABEL = {
    "sharpe_first": "sharpe_first(夏普优先)",
    "min_mdd": "min_mdd(回撤优先)",
    "pareto_calmar_ret": "pareto(卡玛 & 年化)",
    "ann_only": "ann_only(最大收益)",
    "annret_drawdown": "annret_drawdown(年化 & 回撤)",
    "calmar": "calmar(卡玛优先)",
}

def resolve_goal_mode(goal_raw):
    try:
        goal = int(str(goal_raw).strip())
    except Exception:
        goal = 3
    if goal not in GOAL_OPTION_TO_MODE:
        goal = 3
    mode = GOAL_OPTION_TO_MODE[goal]
    return goal, mode, GOAL_MODE_TO_LABEL.get(mode, mode)

def objective_score(metrics, mode="calmar", floor_trades=None, n_trades=None):
    if floor_trades is not None and n_trades is not None and n_trades < floor_trades:
        return -1e9
    
    sharpe = metrics.get("sharpe", 0.0)
    calmar = metrics.get("calmar", 0.0)
    ann = metrics.get("ann_ret", 0.0)
    mdd = abs(metrics.get("mdd", 0.0))
    r2 = metrics.get("r_squared", 0.0)
    
    if not np.isfinite(sharpe): sharpe = 0.0
    if not np.isfinite(calmar): calmar = 0.0
    if not np.isfinite(ann): ann = 0.0
    if not np.isfinite(mdd): mdd = 0.0
    if not np.isfinite(r2): r2 = 0.0

    score = -1e9
    
    if mode == "sharpe_first":
        raw_score = sharpe * (r2 ** 0.5 if r2 > 0 else 0.01)
        score = raw_score

    elif mode == "calmar":
        raw_score = calmar * (r2 ** 0.5 if r2 > 0 else 0.01)
        score = raw_score
        
    elif mode == "annret_drawdown":
        if mdd == 0:
            score = ann * 100 if ann > 0 else 0.0
        else:
            score = (ann / mdd) * (r2 ** 0.5 if r2 > 0 else 0.01)
            
    elif mode == "ann_only":
        score = ann
        
    # [新增/修改] 选项2的新逻辑：帕累托前沿 (卡玛 & 收益)
    # 在需要单值评分进行排序时（如选出Best），优先看卡玛比率
    elif mode == "pareto_calmar_ret":
        score = calmar

    elif mode == "min_mdd":
        score = -mdd
    
    return score

def month_add(d: pd.Timestamp, m: int): return (pd.Timestamp(d) + relativedelta(months=m)).normalize()

def wf_splits(dates: pd.Series, cfg: WFSets):
    dates = pd.to_datetime(dates)
    start = dates.iloc[0] + pd.Timedelta(days=cfg.warmup_days)
    end   = dates.iloc[-1]
    t_train_start = start
    folds = []
    while True:
        t_train_end  = month_add(t_train_start, cfg.train_months)
        t_test_start = t_train_end
        t_test_end   = month_add(t_test_start, cfg.test_months)
        if t_train_end >= end: break
        folds.append((t_train_start, t_train_end, t_test_start, min(t_test_end, end)))
        t_train_start = (t_test_end + pd.Timedelta(days=int(max(0, cfg.embargo_days)))).normalize()
        if t_train_start >= end: break
    return folds

def _purged_train_slice(df, train_start, train_end, test_start, test_end, horizon_days):
    d = pd.to_datetime(df["date"])
    mask = (d >= train_start) & (d < train_end)
    if int(horizon_days) > 0:
        purge_from = (pd.to_datetime(test_start) - pd.Timedelta(days=int(horizon_days))).normalize()
        mask &= (d < purge_from)
    return df.loc[mask].reset_index(drop=True)

def evaluate_cv(df, params, wf_cfg=None, objective="calmar",
                fees_bps=2.0, slip_bps=3.0, floor_trades=5,
                need_trades=False, bank=None):
    wf_cfg = wf_cfg or WFSets()
    folds = wf_splits(df['date'], wf_cfg)
    
    if not folds:
        m, pnl, n = evaluate_once(df, params, fees_bps, slip_bps, need_trades=need_trades, bank=bank)
        score = objective_score(m, objective, floor_trades, n)
        return score, m, n, {"single_fold": True}

    scores, metrics_list, total_trades = [], [], 0
    
    for (tr_st, tr_ed, te_st, te_ed) in folds:
        if int(wf_cfg.purged_horizon_days) > 0:
            _ = _purged_train_slice(df, tr_st, tr_ed, te_st, te_ed, int(wf_cfg.purged_horizon_days))

        te = df[(pd.to_datetime(df['date'])>=te_st) & (pd.to_datetime(df['date'])<te_ed)].copy()
        if len(te) < 20: continue
        drop_head = int(max(0, wf_cfg.warmup_days))

        cut = max(50, int(len(te)*0.2))
        do_head = (cut - drop_head) >= 20
        if do_head:
            m_head, _, n_head = evaluate_once(te.iloc[:cut].copy(), params, fees_bps, slip_bps, bank=bank, drop_head=drop_head)
            sc_head = objective_score(m_head, objective, floor_trades=0, n_trades=n_head)
            
            bad_head = (not np.isfinite(sc_head)) or (objective in ("sharpe_first", "calmar", "annret_drawdown") and sc_head <= 0)
            if bad_head:
                scores.append(-1e9); metrics_list.append(m_head); continue

        if (len(te) - drop_head) < 20: continue
        
        m, pnl, n = evaluate_once(te, params, fees_bps, slip_bps, need_trades=need_trades, bank=bank, drop_head=drop_head)
        sc = objective_score(m, objective, floor_trades=0, n_trades=n)
        
        scores.append(sc)
        metrics_list.append(m)
        total_trades += n
    
    if not scores:
        m_fallback, _, n_fallback = evaluate_once(df, params, fees_bps, slip_bps, need_trades=need_trades, bank=bank, drop_head=0)
        score_fallback = objective_score(m_fallback, objective, floor_trades=floor_trades, n_trades=n_fallback)
        return score_fallback, m_fallback, n_fallback, {"folds": 0, "fallback": "single_window"}

    if total_trades < floor_trades:
        med = pd.DataFrame(metrics_list).median(numeric_only=True).to_dict()
        base_metrics = {
            "ann_ret": float(med.get("ann_ret", 0.0) or 0.0),
            "sharpe": float(med.get("sharpe", 0.0) or 0.0),
            "mdd":    float(med.get("mdd", 0.0) or 0.0),
            "calmar": float(med.get("calmar", 0.0) or 0.0),
            "r_squared": float(med.get("r_squared", 0.0) or 0.0),
        }
        return -1e9, base_metrics, total_trades, {"folds": len(scores), "reason": "low_total_trades"}

    mean_score = np.nanmean(scores)
    if not np.isfinite(mean_score):
        mean_score = -1e9
        
    med = pd.DataFrame(metrics_list).median(numeric_only=True).to_dict()
    return mean_score, med, total_trades, {"folds": len(scores)}


def _decode_vec_to_params(x01: np.ndarray, keys, choices):
    params={}
    for i,k in enumerate(keys):
        opts=choices[i]; idx=int(np.clip(round(x01[i]*(len(opts)-1)),0,len(opts)-1)); params[k]=opts[idx]
    if "macd_fast" in params and "macd_slow" in params:
        fast=int(params["macd_fast"])
        slow_opts=sorted(choices[keys.index("macd_slow")])
        low_bound=fast+3; feasible=[v for v in slow_opts if v>=low_bound]
        params["macd_slow"]=feasible[0] if feasible else slow_opts[-1]
    return params

def _encode_params_to_vec(params: dict, keys, choices) -> np.ndarray:
    x = []
    for i, k in enumerate(keys):
        opts = choices[i]
        v = params.get(k, opts[0])
        if v not in opts:
            try:
                arr = np.array(opts, dtype=np.float32)
                v = float(v)
                v = float(arr[np.argmin(np.abs(arr - v))])
            except Exception:
                v = opts[0]
        j = opts.index(v)
        x.append(0.0 if len(opts) == 1 else j / (len(opts) - 1))
    return np.asarray(x, dtype=np.float32)

# =========（B-1）GPU 粗筛 (CPU 实现修复) =========
def coarse_prescreen(df: pd.DataFrame, space: dict, *, top_k=500, short_frac=0.2) -> List[dict]:
    def _cpu_impl():
        close = df["close"].to_numpy(dtype=np.float32)
        T = int(close.shape[0]); 
        if T < 200: return []
        T_short = max(50, int(T * float(short_frac)))
        
        # 修复：完整的 CPU 实现逻辑
        macd_fast_list = sorted(set(map(int, _choices_of(space, "macd_fast", [12]))))
        macd_slow_list = sorted(set(map(int, _choices_of(space, "macd_slow", [26]))))
        atr_n_list     = sorted(set(map(int, _choices_of(space, "atr_n",    [14]))))
        
        ema_cache = {}
        for span in sorted(set(macd_fast_list + macd_slow_list)):
            ema_cache[span] = _ema1d_cpu(close, int(span)).astype(np.float32)
            
        dc = np.diff(np.concatenate(([close[0]], close)))
        dc_abs = np.abs(dc).astype(np.float32)
        
        def rolling_mean(x, n):
            c = np.concatenate(([0.0], np.cumsum(x)))
            out = np.empty_like(x); out[:] = np.nan
            if n <= 1: out[:] = x
            else: out[n-1:] = (c[n:] - c[:-n]) / float(n)
            return out
        
        defaults = { "bb_n":20, "bb_k":2.0, "bounce_days":2, "macd_signal":9, "macd_mode":"hist_up", "macd_window":2,
                     "a1":1.4, "b1":1.8, "b2":3.0, "add_on":True, "cooldown":2 } 
        
        ret = np.diff(np.concatenate(([close[0]], close))) / np.maximum(np.concatenate(([close[0]], close))[:-1], 1e-12)
        ret = np.concatenate(([0.0], ret))
        scored = []
        atr_map = {an: rolling_mean(dc_abs, int(an)) for an in atr_n_list}
        med_atr = np.nanmedian(dc_abs)
        
        for f in macd_fast_list:
            ef = ema_cache[int(f)]
            for s in macd_slow_list:
                if s <= f: continue
                es = ema_cache[int(s)]; dif = ef - es
                dif_diff = np.diff(np.concatenate(([dif[0]], dif)))
                for an in atr_n_list:
                    atrv = atr_map[int(an)]
                    # 简化逻辑：只看 MACD 金叉 + ATR 低波动
                    sig = (dif > 0) & (dif_diff > 0) & (atrv < (1.8 * med_atr))
                    pos = np.where(sig, 1.0, 0.0)
                    pnl = ret * np.concatenate(([0.0], pos[:-1]))
                    eq = np.cumsum(np.log1p(np.clip(pnl, -0.99, np.inf)))
                    s_short = eq[T_short-1] / float(T_short)
                    s_full  = eq[-1]        / float(T)
                    score = 0.7*float(s_short) + 0.3*float(s_full)
                    params = {**defaults, "macd_fast": int(f), "macd_slow": int(s), "atr_n": int(an)}
                    scored.append((score, params))
        scored.sort(key=lambda z: z[0], reverse=True)
        return [p for (_, p) in scored[:max(20, min(top_k, 2000))]]

    def _gpu_impl():
        if not (_HAS_CUPY and USE_GPU): return _cpu_impl()
        with GpuLockContext():
            try:
                close = cp.asarray(df["close"].to_numpy(dtype=np.float32))
                T = int(close.shape[0])
                if T < 200: return []
                T_short = max(50, int(T * float(short_frac)))
                
                macd_fast_list = sorted(set(map(int, _choices_of(space, "macd_fast", [12]))))
                macd_slow_list = sorted(set(map(int, _choices_of(space, "macd_slow", [26]))))
                atr_n_list     = sorted(set(map(int, _choices_of(space, "atr_n",    [14]))))
                
                ef_cpu = np.vstack([_ema1d_cpu(cp.asnumpy(close), int(f)).astype(np.float32) for f in macd_fast_list])
                es_cpu = np.vstack([_ema1d_cpu(cp.asnumpy(close), int(s)).astype(np.float32) for s in macd_slow_list])
                ef = cp.asarray(ef_cpu); es = cp.asarray(es_cpu)
                
                dif = ef[:, None, :] - es[None, :, :] # (F,S,T)
                dif_prev = cp.concatenate([dif[..., :1], dif[..., :-1]], axis=-1)
                dif_up   = (dif > 0) & ((dif - dif_prev) > 0)
                
                dc = cp.concatenate([close[:1], close[1:] - close[:-1]])
                dc_abs = cp.abs(dc)
                
                def rolling_mean_gpu(x, n):
                    c = cp.concatenate([cp.zeros((1,), dtype=cp.float32), cp.cumsum(x)])
                    out = cp.full_like(x, cp.nan, dtype=cp.float32)
                    if n <= 1: out = x.astype(cp.float32)
                    else: out[n-1:] = (c[n:] - c[:-n]) / float(n)
                    return out
                    
                ret = cp.concatenate([cp.zeros((1,), dtype=cp.float32), (close[1:] - close[:-1]) / cp.maximum(close[:-1], 1e-12)])
                
                defaults = { "bb_n":20, "bb_k":2.0, "bounce_days":2, "macd_signal":9, "macd_mode":"hist_up", "macd_window":2,
                             "a1":1.4, "b1":1.8, "b2":3.0, "add_on":True, "cooldown":2 }

                scored = []
                med_atr_global = cp.nanmedian(dc_abs)
                
                for an in atr_n_list:
                    atrv = rolling_mean_gpu(dc_abs, int(an))
                    atr_ok = atrv < (1.8 * med_atr_global)
                    sig = dif_up & atr_ok[None, None, :]
                    pos = sig.astype(cp.float32)
                    pnl = ret[None, None, :] * cp.concatenate([cp.zeros_like(pos[..., :1]), pos[..., :-1]], axis=-1)
                    eq  = cp.cumsum(cp.log1p(cp.clip(pnl, -0.99, None)), axis=-1)
                    s_short = eq[..., T_short-1] / float(T_short)
                    s_full  = eq[..., -1]        / float(T)
                    score = (0.7*s_short + 0.3*s_full)
                    
                    score_cpu = cp.asnumpy(score)
                    idx = np.dstack(np.meshgrid(np.arange(len(macd_fast_list)), np.arange(len(macd_slow_list)), indexing='ij')).reshape(-1,2)
                    for i_f, i_s in idx:
                        scored.append((
                            float(score_cpu[i_f, i_s]),
                            {**defaults, "macd_fast": int(macd_fast_list[i_f]),
                             "macd_slow": int(macd_slow_list[i_s]), "atr_n": int(an)}
                        ))
                
                scored.sort(key=lambda z: z[0], reverse=True)
                del close, ef, es, dif, dif_up, dc, dc_abs, ret, eq, pos, pnl
                cp.get_default_memory_pool().free_all_blocks()
                
                return [p for (_, p) in scored[:max(20, min(top_k, 2000))]]
            except Exception:
                return _cpu_impl()

    try:
        close_len = int(len(df))
        F = len(set(map(int, _choices_of(space, "macd_fast", [12]))))
        S = len(set(map(int, _choices_of(space, "macd_slow", [26]))))
        workload = close_len * F * S
        if (_HAS_CUPY and USE_GPU and workload >= 2_000_000):
            return _gpu_impl()
        else:
            return _cpu_impl()
    except Exception:
        return []

# =========（B-2）NSGA-II 搜索 =========
def nsga2_search(
    df, space,
    wf_cv=None,
    fees_bps=2.0, slip_bps=3.0, floor_trades=3,
    pop_size=1000, n_gen=30,
    seed=None, include_hit=False, progress=False, progress_every=5,
    show_gpu=True, shared_cache=None, warm_start_params=None,
    bank=None, objective_mode="annret_drawdown"
):
    if wf_cv is None: wf_cv = WFSets()
    wf_cfg = wf_cv

    if not _HAS_PYMOO: raise RuntimeError("pymoo 不可用")

    bank = bank if bank is not None else IndBank(df, space)
    keys, choices = _space_to_lists(space)
    _cache = shared_cache if shared_cache is not None else {}

    if warm_start_params is None:
        if os.environ.get("SKIP_COARSE", "0") == "1": warm_start_params = []
        else:
            try:
                warm_start_params = coarse_prescreen(df, space, top_k=min(2000, pop_size*2), short_frac=0.2)
            except Exception: warm_start_params = []

    class _Problem(ElementwiseProblem):
        def __init__(self):
            # 判断是否为新模式，设定 n_obj
            if objective_mode == "pareto_calmar_ret":
                n_obj = 2  # 目标1: 卡玛, 目标2: 年化
            elif objective_mode in ("ann_only", "min_mdd", "sharpe_first"):
                n_obj = 1
            else:
                n_obj = 2 # 默认为 annret_drawdown
            
            super().__init__(n_var=len(keys), n_obj=n_obj, n_constr=1, xl=0.0, xu=1.0)

        def _evaluate(self, x, out, *args, **kwargs):
            params = _decode_vec_to_params(x, keys, choices)
            try:
                d0 = str(pd.to_datetime(df['date'].iloc[0]).date())
                d1 = str(pd.to_datetime(df['date'].iloc[-1]).date())
                did = (d0, d1, int(len(df)))
            except:
                did = ("NA", "NA", len(df))

            pkey = (did,) + tuple(params[k] for k in keys)

            if pkey in _cache:
                m, n_trades = _cache[pkey]
            else:
                _, m, n_trades, _ = evaluate_cv(
                    df, params, wf_cv, # 使用闭包中的 wf_cv
                    objective=objective_mode,
                    fees_bps=fees_bps,
                    slip_bps=slip_bps,
                    floor_trades=floor_trades,
                    need_trades=False,
                    bank=bank,
                )
                _cache[pkey] = (m, n_trades)

            ann = m.get("ann_ret", np.nan)
            mdd = abs(m.get("mdd", np.nan))
            sharpe = m.get("sharpe", np.nan)
            calmar = m.get("calmar", np.nan) # 获取卡玛比率

            # 定义目标函数 (Pymoo 是最小化求解器，所以最大化目标需要取负值)
            if objective_mode == "sharpe_first":
                out["F"] = [-sharpe if np.isfinite(sharpe) else 1e6]

            elif objective_mode == "ann_only":
                out["F"] = [-ann if np.isfinite(ann) else 1e6]
                
            elif objective_mode == "min_mdd":
                out["F"] = [mdd if np.isfinite(mdd) else 1e6]
                
            elif objective_mode == "pareto_calmar_ret":
                # 新模式：目标1最大化卡玛，目标2最大化年化
                val_calmar = -calmar if np.isfinite(calmar) else 1e6
                val_ann = -ann if np.isfinite(ann) else 1e6
                out["F"] = [val_calmar, val_ann]
                
            else: # 默认 annret_drawdown
                out["F"] = [
                    -ann if np.isfinite(ann) else 1e6,
                    mdd if np.isfinite(mdd) else 1e6,
                ]

            out["G"] = [float(floor_trades - (n_trades if n_trades is not None else 0))]

    sampling_arr = None
    if warm_start_params:
        X0 = []
        for p in warm_start_params:
            try: X0.append(_encode_params_to_vec(p, keys, choices))
            except: pass
        if X0:
            X0 = np.vstack(X0)
            if len(X0) < pop_size:
                reps = int(np.ceil(pop_size / len(X0)))
                X0 = np.tile(X0, (reps, 1))[:pop_size]
            noise = 0.01 * np.random.uniform(-1, 1, size=X0.shape)
            sampling_arr = np.clip(X0 + noise, 0.0, 1.0)

    algo_kwargs = dict(pop_size=pop_size, eliminate_duplicates=True)
    if sampling_arr is not None: algo_kwargs["sampling"] = sampling_arr
    
    try: algo = NSGA2(**algo_kwargs)
    except TypeError: 
        algo_kwargs.pop("eliminate_duplicates", None)
        algo = NSGA2(**algo_kwargs)

    term = get_termination("n_gen", n_gen)
    
    _cb_bridge = (lambda algo: None) 
    
    _evaluator = None
    try:
        import inspect
        sig = inspect.signature(Evaluator)
        workers_env = int(os.environ.get("NSGA_WORKERS", "0"))
        if "n_processes" in sig.parameters:
            _evaluator = Evaluator(n_processes=1)
        else:
            _evaluator = Evaluator()
    except: _evaluator = None

    if _evaluator is not None:
        res = minimize(_Problem(), algo, term, seed=seed, verbose=False, callback=_cb_bridge, evaluator=_evaluator)
    else:
        res = minimize(_Problem(), algo, term, seed=seed, verbose=False, callback=_cb_bridge)

    rows = []
    candidates = []
    X = getattr(res, "X", None)
    
    if X is not None:
        X = np.asarray(X)
        if X.ndim == 1: candidates = [X]
        elif X.ndim == 2: candidates = [X[i, :] for i in range(X.shape[0])]
    
    if not candidates:
        try:
            last_pop = None
            if hasattr(res, "history") and res.history:
                pops = [h.pop for h in res.history if getattr(h, "pop", None) is not None]
                last_pop = pops[-1] if pops else None
            
            if last_pop is not None:
                Xp = last_pop.get("X")
                if Xp is not None and len(Xp) > 0:
                    candidates = [Xp[i] for i in range(min(5, len(Xp)))]
        except Exception:
            pass

    if not candidates:
        candidates = [np.full(len(keys), 0.5)]

    for x in candidates:
        p = _decode_vec_to_params(x, keys, choices)
        _, m, n_trades, _ = evaluate_cv(df, p, wf_cfg, objective=objective_mode, fees_bps=fees_bps, slip_bps=slip_bps, floor_trades=floor_trades, need_trades=True, bank=bank)
        ann = m.get("ann_ret", np.nan); mdd = abs(m.get("mdd", np.nan))
        hit = m.get("hit_rate", np.nan); r2 = m.get("r_squared", 0.0)
        
        score = objective_score(m, objective_mode, floor_trades, n_trades)
        rows.append({**m, "n_trades": n_trades, **p, "score": score})

    return pd.DataFrame(rows).sort_values("score", ascending=False).reset_index(drop=True)

# =========（A&B）多 seed 小预算池 =========
def nsga2_multi_seed(
    df, space, wf_cv=None, *, global_seed=None, seeds=(11,), repeats=1,
    top_n_per_seed=2, pop_size=1000, n_gen=30, floor_trades=3, include_hit=False,
    fees_bps=2.0, slip_bps=3.0, show_progress=False, progress_every=5,
    warm_start_params=None, shared_cache=None, bank=None, objective_mode="annret_drawdown"
):
    if not seeds:
        seeds = (42,)
    bank_shared = bank if bank is not None else IndBank(df, space)
    pools = []

    for s in seeds:
        for r in range(int(max(1, repeats))):
            try:
                res = nsga2_search(
                    df, space, wf_cv=(wf_cv if wf_cv else WFSets()),
                    fees_bps=fees_bps, slip_bps=slip_bps, floor_trades=floor_trades,
                    pop_size=int(pop_size), n_gen=int(n_gen),
                    seed=(None if global_seed is None else int((global_seed ^ (s*1000 + r)) & 0x7fffffff)),
                    include_hit=include_hit, progress=show_progress, progress_every=int(progress_every),
                    show_gpu=True, shared_cache=shared_cache, warm_start_params=warm_start_params,
                    bank=bank_shared, objective_mode=objective_mode
                )
            except Exception as e:
                print(f"[NSGA2 Seed Error] seed={s} repeat={r} 报错: {e}")
                traceback.print_exc()
                continue

            if res is None or res.empty:
                continue

            take = res.head(int(max(1, top_n_per_seed))).copy()
            take["seed"] = s
            take["repeat"] = r
            pools.append(take)
            
    pool_df = pd.concat(pools, ignore_index=True) if pools else pd.DataFrame()
    if pool_df.empty: raise RuntimeError("nsga2_multi_seed 未获得候选解")

    keys = list(space.keys())
    scored = []
    for _, row in pool_df.iterrows():
        p = {k: row[k] for k in keys if k in row}
        _, m, n_trades, _ = evaluate_cv(df, p, wf_cfg=wf_cv, objective=objective_mode, fees_bps=fees_bps, slip_bps=slip_bps, floor_trades=floor_trades, need_trades=True, bank=bank_shared)
        score = objective_score(m, objective_mode, floor_trades, n_trades)
        scored.append({"params": p, "metrics": m, "n_trades": n_trades, "score": score})
    
    best = max(scored, key=lambda z: z["score"])
    best_metrics = dict(best["metrics"])
    best_metrics["n_trades"] = int(best["n_trades"])
    return best["params"], best_metrics, pool_df

# ========= 并行 Worker 辅助函数 =========
def _worker_train_month_wrapper(args):
    
    (ms, tr_x_all, space, cand_Ls, warmup_days, cv_purged, cv_embargo, 
     fees, slip, floor, seed, pop, gen, hit, verbose, prog_every) = args
    
    best_tuple = None # (score, chosen_L, p, m, tr_st)
    
    try:
        if tr_x_all is None or len(tr_x_all) == 0:
            return (ms, None, None, None, None)
            
        me = tr_x_all['date'].iloc[-1] 
        shared_bank = None
        try:
            shared_bank = IndBank(tr_x_all, space)
        except Exception:
            shared_bank = None

        for Lx in cand_Ls:
            tr_st_x = (me - pd.DateOffset(months=int(Lx))).normalize()
            tr_x = tr_x_all[tr_x_all["date"] >= tr_st_x].copy()
            
            if len(tr_x) < (warmup_days + 20): continue
            
            cv_train = max(6, int(Lx)//2)
            test_m = 1 if Lx < 12 else 2
            
            wf_cv = WFSets(
                train_months=cv_train, test_months=test_m, warmup_days=warmup_days,
                purged_horizon_days=cv_purged, embargo_days=cv_embargo
            )
            
            try:
                p_x, m_x, _ = nsga2_multi_seed(
                    tr_x, space, wf_cv=wf_cv,
                    seeds=(11, 17), repeats=1,
                    global_seed=seed,
                    pop_size=pop, n_gen=gen, floor_trades=floor,
                    fees_bps=fees, slip_bps=slip,
                    show_progress=False, shared_cache=None,
                    objective_mode=os.environ.get("GOAL_MODE", "annret_drawdown"),
                    bank=shared_bank
                )
                
                n_trades = m_x.get("n_trades", 0)
                raw_score = objective_score(m_x, os.environ.get("GOAL_MODE", "annret_drawdown"), floor_trades=0, n_trades=n_trades)
                
                final_score = raw_score
                if n_trades < floor:
                    final_score -= 1000.0
                
                if best_tuple is None or final_score > best_tuple[0]:
                    best_tuple = (final_score, int(Lx), p_x, m_x, tr_st_x)
                    
            except Exception as e:
                print(f"[Worker Inner Error] 月份: {ms.date()}  L={Lx} 报错: {e}")
                traceback.print_exc()
                continue

        if best_tuple:
            return (ms, best_tuple[2], best_tuple[3], best_tuple[1], best_tuple[4])
        else:
            return (ms, None, None, None, None)

    except Exception as e:
        print(f"\n[Worker Error] 月份: {ms.date()} 报错: {e}")
        traceback.print_exc()
        return (ms, None, None, None, None)

# ========= 月度工具 =========
def _month_starts_on_trading_days(df: pd.DataFrame) -> list:
    d = pd.to_datetime(df["date"]).sort_values().reset_index(drop=True)
    dmin, dmax = d.iloc[0].normalize(), d.iloc[-1].normalize()
    
    month_ends = pd.date_range(dmin, dmax, freq="ME")
    arr = d.values
    starts = []
    
    if dmin in arr:
        starts.append(dmin)
    else:
        i = np.searchsorted(arr, np.datetime64(dmin), side="left")
        if i < len(arr):
            starts.append(pd.to_datetime(arr[i]).normalize())

    for me in month_ends:
        nxt = (me + pd.Timedelta(days=1)).normalize()
        i = np.searchsorted(arr, np.datetime64(nxt), side="left")
        if i < len(arr):
            dt = pd.to_datetime(arr[i]).normalize()
            if not starts or dt > starts[-1]:
                starts.append(dt)
                
    return sorted(set(starts))

def _param_fingerprint(p: dict) -> str:
    s = json.dumps(p, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]

# ========= 严格交接月度回测 (并行) =========
def monthly_roll_oos_backtest_strict(
    df: pd.DataFrame, space: dict, *, train_months: int=24, warmup_days: int=60,
    auto_train_months_per_month: "list[int]|None" = None,
    fees_bps: float=2.0, slip_bps: float=3.0, floor_trades: int=3,
    seeds=(11,), repeats: int=1, top_n_per_seed: int=2, pop_size: int=1000, n_gen: int=30,
    include_hit: bool=False, train_cv: "WFSets|None" = None, show_progress: bool=False,
    train_only_from: "pd.Timestamp|None" = None,
    cv_purged_horizon_days: int = 0, cv_embargo_days: int = 0,
    max_hold_days: int = 42,
    base_seed: "int|None" = None, seed_scope: str = "per_month",
    gpu_lock = None  # NEW: 接收外部传入的锁
) -> Tuple[pd.DataFrame, pd.DataFrame, dict, pd.DataFrame]:
    
    df = df.copy().sort_values("date").reset_index(drop=True)
    d_all = pd.to_datetime(df["date"])
    month_starts = _month_starts_on_trading_days(df)
    
    if train_only_from is not None:
        tlim = pd.to_datetime(train_only_from).normalize()
        month_starts = [m for m in month_starts if m >= tlim]
    if not month_starts: raise RuntimeError("无可用月度起点，检查数据范围。")

    tasks = []
    n_jobs = max(1, int(os.environ.get("NSGA_WORKERS", 4)))
    
    safe_buffer_days = int(warmup_days * 2.5)
    
    print(f"[Strict] 准备并行训练 {len(month_starts)} 个月份 (Jobs={n_jobs}, Buffer={safe_buffer_days}d)...")

    for ms in month_starts:
        me = (ms - pd.Timedelta(days=1)).normalize()
        
        if base_seed is not None:
            scope_tag = int(pd.Timestamp(ms).strftime("%Y%m")) if seed_scope=="per_month" else 0
            month_seed = int(np.random.SeedSequence([int(base_seed), scope_tag]).generate_state(1)[0])
        else:
            month_seed = int.from_bytes(os.urandom(4), "little")

        cand_Ls = sorted({int(x) for x in (auto_train_months_per_month or [int(train_months)])})
        max_L = max(cand_Ls)
        
        tr_st_limit = (me - pd.DateOffset(months=int(max_L)) - pd.Timedelta(days=safe_buffer_days)).normalize()
        tr_x = df[(df["date"] >= tr_st_limit) & (df["date"] <= me)].copy()
        
        if len(tr_x) < 100: continue 

        task_args = (
            ms, tr_x, space, 
            cand_Ls, 
            warmup_days, cv_purged_horizon_days, cv_embargo_days,
            fees_bps, slip_bps, floor_trades,
            month_seed, pop_size, n_gen, include_hit, show_progress, PROGRESS_EVERY
        )
        tasks.append(task_args)

    params_for_month = {}
    train_metrics = {}
    train_window = {}
    
    # 修复：不再每只股票创建 Manager，直接使用传入的 gpu_lock
    if gpu_lock is None:
        # Fallback，仅当未传入时创建（不建议）
        manager = multiprocessing.Manager()
        gpu_lock = manager.Lock()

    # [修改] 增加 maxtasksperchild=1，强制子进程做完一个任务就释放内存重启，防止内存泄漏
    with multiprocessing.Pool(processes=n_jobs, initializer=_init_worker_process, initargs=(gpu_lock,), maxtasksperchild=1) as pool:
        for res in pool.imap_unordered(_worker_train_month_wrapper, tasks):
            ms, best_p, best_m, chosen_L, tr_st = res
            if best_p is not None:
                params_for_month[ms] = best_p
                train_metrics[ms] = {**best_m, "chosen_L": chosen_L}
                me = (ms - pd.Timedelta(days=1)).normalize()
                train_window[ms] = (tr_st, me)
                if show_progress:
                    ann = best_m.get('ann_ret', 0.0)
                    print(f"  [Done] {ms.strftime('%Y-%m')} L={chosen_L} Ann={ann:.2%}")

    print(f"[Strict] 训练完成，开始生成 OOS 资金曲线...")
    
    bank_all = IndBank(df, space)
    all_oos, logs = [], []

    state = {
        "pos": 0.0, "full_flag": False, "cooldown_left": 0, "days_in": 0,
        "tp1_hit_entryref": False, "addon_allowed": True, "add_used": False, "entry_px": 0.0, "entry_atr": 0.0,
        "highest_close": 0.0, "pending_action": PENDING_NONE, "pending_entry_atr": 0.0
    }

    def _simulate_chunk(start_ts: pd.Timestamp, end_ts: pd.Timestamp, params: dict, state: dict):
        t0 = pd.to_datetime(start_ts)
        t1 = pd.to_datetime(end_ts) + pd.Timedelta(days=1)
        i0, i1 = bank_all.find_range(t0, t1)
        
        open_ = bank_all.df["open"].values[i0:i1]
        high  = bank_all.df["high"].values[i0:i1]
        low   = bank_all.df["low"].values[i0:i1]
        close = bank_all.df["close"].values[i0:i1]
        dates = bank_all.dates[i0:i1]

        bb_n   = int(params.get("bb_n", 20)); bb_k = float(params.get("bb_k", 2.0))
        bounce = int(params.get("bounce_days", 2))
        f = int(params.get("macd_fast", 12)); s = int(params.get("macd_slow", 26)); si = int(params.get("macd_signal", 9))
        macd_mode  = params.get("macd_mode", "hist_up"); macd_window = int(params.get("macd_window", 2))
        an = int(params.get("atr_n", 14)); a1 = float(params.get("a1", 1.4)); b1 = float(params.get("b1", 1.8)); b2 = float(params.get("b2", 3.0))
        add_on = bool(params.get("add_on", True)); cooldown = int(params.get("cooldown", 2))

        ma, up, lo = bank_all.get_bbands(bb_n, bb_k, i0, i1)
        dif, dea, hist = bank_all.get_macd(f, s, si, i0, i1)
        atrv = bank_all.get_atr(an, i0, i1)

        back_above = close > lo
        touched    = close <= lo
        
        run_id = (back_above.astype(np.int8) ^ np.concatenate(([0], back_above[:-1].astype(np.int8)))).cumsum()
        consec = np.zeros_like(run_id, dtype=np.int32); last=-1; cnt=0
        for i, rid in enumerate(run_id):
            if back_above[i]:
                if rid != last: cnt = 0; last = rid
                cnt += 1; consec[i] = cnt
            else:
                consec[i] = 0
        bounced = back_above & (consec >= bounce)
        
        idx = np.arange(close.shape[0])
        last_touch = np.where(touched, idx, np.nan)
        last_touch = pd.Series(last_touch).ffill().fillna(-1).to_numpy().astype(int)
        recent_touch = (idx - last_touch) <= max(5, bb_n)
        cond_price = bounced & recent_touch

        if macd_mode == "hist_up":
            hist_diff = np.diff(np.concatenate(([np.nan], hist))).astype(float)
            hist_up = (hist > 0) & (hist_diff > 0)
            macd_ok = pd.Series(hist_up).rolling(macd_window).sum().fillna(0).to_numpy() >= macd_window
            strong = ((np.concatenate(([np.nan], dif[:-1])) <= np.concatenate(([np.nan], dea[:-1]))) & (dif > dea))
        else:
            cross_up = ((np.concatenate(([np.nan], dif[:-1])) <= np.concatenate(([np.nan], dea[:-1]))) & (dif > dea))
            macd_ok = pd.Series(cross_up).rolling(macd_window).max().fillna(False).to_numpy(dtype=bool)
            hist_diff = np.diff(np.concatenate(([np.nan], hist))).astype(float)
            strong = (hist > 0) & (hist_diff > 0)

        m20,_,_ = bank_all.get_bbands(20, 0.0, i0, i1)
        m60,_,_ = bank_all.get_bbands(60, 0.0, i0, i1)
        slope_neg = np.zeros_like(close, dtype=bool)
        if _RISK.antitrend_on and _RISK.antitrend_lookback>0 and _RISK.antitrend_lookback < m20.shape[0]:
            sl = m20 - np.concatenate((np.full(_RISK.antitrend_lookback, np.nan), m20[:-_RISK.antitrend_lookback]))
            slope_neg = np.nan_to_num(sl < 0, nan=False)
        forbid = ((m20 < m60) & slope_neg) if _RISK.antitrend_on else np.zeros_like(close, dtype=bool)

        entry_half = (cond_price & macd_ok & (~forbid)).astype(np.bool_)
        strong_any = (pd.Series(strong).rolling(macd_window).max().fillna(False).to_numpy(dtype=bool) if add_on else np.zeros_like(entry_half, dtype=bool))

        use_prev_for_levels = bool(os.environ.get("EXEC_MODE", "orders_at_open") == "orders_at_open")

        (pos, stop, tp1, tp2, forced,
         last_pos, full_flag, cooldown_left, days_in,
         tp1_hit_entryref, addon_allowed, add_used, entry_px, entry_atr, highest_close,
         pending_action, pending_entry_atr) = _simulate_positions_stateful(
            open_.astype(np.float32), close.astype(np.float32), low.astype(np.float32), high.astype(np.float32), atrv.astype(np.float32),
            entry_half, strong_any, bool(add_on), int(cooldown),
            float(a1), float(b1), float(b2),
            float(_RISK.dd_pct_disable_addon), int(_RISK.fast_days), float(_RISK.fast_b1), float(_RISK.fast_b2),
            use_prev_for_levels,
            int(max_hold_days),
            float(state["pos"]), bool(state["full_flag"]), int(state["cooldown_left"]), int(state["days_in"]),
            bool(state["tp1_hit_entryref"]), bool(state["addon_allowed"]), bool(state["add_used"]),
            float(state["entry_px"]), float(state["entry_atr"]), float(state["highest_close"]),
            int(state.get("pending_action", PENDING_NONE)), float(state.get("pending_entry_atr", 0.0))
        )
        pnl_gross = _compute_t1_pnl_gross(open_.astype(np.float32), close.astype(np.float32), pos)
        
        out = pd.DataFrame({
            "date": pd.to_datetime(dates), "open": open_, "high": high, "low": low, "close": close,
            "pos": pos, "pnl_gross": pnl_gross, "stop": stop, "tp1": tp1, "tp2": tp2,
            "forced_exit": forced.astype(bool)
        })
        
        new_state = {
            "pos": float(last_pos), "full_flag": bool(full_flag), "cooldown_left": int(cooldown_left), "days_in": int(days_in),
            "tp1_hit_entryref": bool(tp1_hit_entryref), "addon_allowed": bool(addon_allowed), "add_used": bool(add_used),
            "entry_px": float(entry_px), "entry_atr": float(entry_atr), "highest_close": float(highest_close),
            "pending_action": int(pending_action), "pending_entry_atr": float(pending_entry_atr)
        }
        return out, new_state

    valid_starts = sorted(params_for_month.keys())
    if not valid_starts: 
        print("[Error] 并行训练未返回任何有效参数。")
        raise RuntimeError("并行训练未得到任何有效参数。")
    
    last_date = d_all.iloc[-1].normalize()
    
    for i, ms in enumerate(valid_starts):
        cur_params = params_for_month[ms]
        seg_start = ms
        seg_end = (valid_starts[i+1] - pd.Timedelta(days=1)).normalize() if (i+1) < len(valid_starts) else last_date
        
        seg_df, state = _simulate_chunk(seg_start, seg_end, cur_params, state) 
        
        seg_df["param_month"] = _month_from_ts(ms)
        seg_df["param_id"] = _param_fingerprint(cur_params)
        seg_df["handoff"] = "immediate"
        all_oos.append(seg_df)
        
        tr_st, tr_ed = train_window[ms]
        logs.append({
            "month": _month_from_ts(ms), "select_date": str((ms - pd.Timedelta(days=1)).date()),
            "train_start": str(tr_st.date()), "train_end": str(tr_ed.date()),
            "param": cur_params, "param_id": _param_fingerprint(cur_params),
            "oos_start": str(pd.to_datetime(seg_df["date"].iloc[0]).date()),
            "oos_end":   str(pd.to_datetime(seg_df["date"].iloc[-1]).date()),
            "handoff_status": "immediate"
        })

    oos_sig = pd.concat(all_oos, ignore_index=True)
    oos_sig["pnl_net"] = _compute_pnl_net(oos_sig, fees_bps, slip_bps)
    oos_metrics = compute_metrics(oos_sig["pnl_net"])
    oos_trades = extract_trades(oos_sig, fees_bps, slip_bps)
    month_log = pd.DataFrame(logs)
    
    return oos_sig, oos_trades, oos_metrics, month_log

# ========= 工具：根据 space 估计“指标追溯”天数 =========
def _estimate_warmback_days(space: dict)->int:
    bb_n = int(max(map(float, _choices_of(space, "bb_n", [20]))))
    atr_n = int(max(map(float, _choices_of(space, "atr_n", [14]))))
    macd_slow = int(max(map(float, _choices_of(space, "macd_slow", [26]))))
    return int(max(3*bb_n, 3*atr_n, 3*macd_slow) + 30)

# ========= 工具：Meta-Selection 逻辑 =========
def meta_select_train_months(df_all, space, L_list, cal_start, cal_end, warmup_days, fees_bps, slip_bps, floor_trades):
    cal_df = df_all[(df_all["date"] >= cal_start) & (df_all["date"] <= cal_end)].copy()
    if len(cal_df) < 100:
        return {"L": L_list[0], "score": -1e9}, pd.DataFrame()

    best_res = None
    results = []
    
    print(f"[Auto-L] 正在校准期 {cal_start.date()}~{cal_end.date()} 测试 L={L_list}...")
    
    for L in L_list:
        wf = WFSets(train_months=int(L), test_months=2, warmup_days=warmup_days)
        try:
            p, m, _ = nsga2_multi_seed(
                cal_df, space, wf_cv=wf,
                seeds=(42,), repeats=1, pop_size=400, n_gen=10,
                fees_bps=fees_bps, slip_bps=slip_bps, floor_trades=floor_trades,
                show_progress=False
            )
            score = objective_score(m, "calmar", floor_trades, m.get("n_trades", 0))
            
            res_item = {"L": L, "score": score, "metrics": m}
            results.append(res_item)
            
            if best_res is None or score > best_res["score"]:
                best_res = res_item
        except Exception as e:
            print(f"[Auto-L] L={L} failed: {e}")

    if not results:
        return {"L": L_list[0], "score": -1e9}, pd.DataFrame()
        
    return best_res, pd.DataFrame(results)

# ========= 列名标准化 =========
def standardize_ohlcv_columns(raw: pd.DataFrame) -> pd.DataFrame:
    colmap={"时间":"date","日期":"date","交易日期":"date","time":"date","datetime":"date",
            "开盘":"open","开盘价":"open","最高":"high","最高价":"high",
            "最低":"low","最低价":"low","收盘":"close","收盘价":"close","收":"close"}
    df=raw.copy()
    for k,v in list(colmap.items()):
        if k in df.columns and v not in df.columns: df=df.rename(columns={k:v})
    lower={str(c).lower():c for c in df.columns}
    def pick(cands):
        for c in cands:
            if c in df.columns: return c
            if c.lower() in lower: return lower[c.lower()]
        return None
    need={}
    need['date']=pick(['date','时间','日期','交易日期','time','datetime'])
    need['open']=pick(['open','开盘','开盘价'])
    need['high']=pick(['high','最高','最高价'])
    need['low'] =pick(['low','最低','最低价'])
    need['close']=pick(['close','收盘','收盘价','收'])
    miss=[k for k,v in need.items() if v is None]
    if miss: raise ValueError(f"缺少必要列：{miss}；实际列={list(df.columns)}")
    out=df[[need['date'],need['open'],need['high'],need['low'],need['close']]].copy()
    out.columns=['date','open','high','low','close']
    out['date']=pd.to_datetime(out['date'])
    return out.sort_values('date').reset_index(drop=True)

# ========= 数据加载与缓存 =========
def _load_ohlcv_with_cache(xlsx_path: Path, use_cache: bool) -> pd.DataFrame:
    xlsx_path = Path(xlsx_path)
    if not use_cache:
        raw = pd.read_excel(xlsx_path)
        return standardize_ohlcv_columns(raw)
    
    fpath = xlsx_path.with_suffix(".feather")
    mpath = xlsx_path.with_suffix(".feather.meta.json")
    
    try:
        if fpath.exists() and mpath.exists():
            meta = json.load(open(mpath, "r", encoding="utf-8"))
            st = xlsx_path.stat()
            if meta.get("xlsx_mtime") == st.st_mtime and meta.get("xlsx_size") == st.st_size:
                return pd.read_feather(fpath)
    except Exception:
        pass
        
    raw = pd.read_excel(xlsx_path)
    df  = standardize_ohlcv_columns(raw)
    try:
        df.to_feather(fpath)
        st = xlsx_path.stat()
        json.dump({"xlsx_mtime": st.st_mtime, "xlsx_size": st.st_size}, open(mpath, "w", encoding="utf-8"))
    except Exception:
        pass

    # ==== 降维到 Float32 ====
    fcols = df.select_dtypes(include=['float64']).columns
    if len(fcols) > 0:
        df[fcols] = df[fcols].astype(np.float32)
    return df

# ========= 逻辑封装：单只股票处理 =========
def run_one_stock(path, args, space, shared_gpu_lock, auto_L_list, per_month_L_list, wf_cfg, IO_LEVEL, SAVE_PROFILE, CUR, bt_start, bt_end, warmback_days, FLOOR_TRADES):
    """
    将单只股票的所有逻辑封装在此函数中。
    函数结束后，所有局部变量（df0, df, oos_sig_all等）都会出栈，便于 gc.collect() 回收。
    """
    symbol = path.stem
    print(f"\n==== [{symbol}] 实盘口径（严格月度交接） ====", flush=True)
    vprint(f"[{symbol}] 读取 Excel…")
    df0 = _load_ohlcv_with_cache(path, use_cache=bool(getattr(args, "cache_feather", False)))
    vprint(f"[{symbol}] 数据载入完成：{len(df0)} 行，日期 {df0['date'].iloc[0].date()} ~ {df0['date'].iloc[-1].date()}")

    if auto_L_list and not per_month_L_list:
        if args.cal_range:
            _cs, _ce = args.cal_range.split(":")
            cal_start = pd.to_datetime(_cs.strip())
            cal_end   = pd.to_datetime(_ce.strip())
        else:
            if bt_start is not None:
                cal_end = (pd.to_datetime(bt_start) - pd.Timedelta(days=1)).normalize()
                cal_start = (cal_end - pd.DateOffset(months=60)).normalize()
            else:
                n = len(df0); cut = max(1, int(n * 0.7))
                cal_start = pd.to_datetime(df0["date"].iloc[0]).normalize()
                cal_end   = pd.to_datetime(df0["date"].iloc[cut-1]).normalize()

        sel, table = meta_select_train_months(
            df_all=df0, space=space, L_list=auto_L_list,
            cal_start=cal_start, cal_end=cal_end,
            warmup_days=wf_cfg.warmup_days, fees_bps=2.0, slip_bps=3.0, floor_trades=FLOOR_TRADES
        )

        auto_train_rule = getattr(args, "auto_train_rule", "best")
        if auto_train_rule == "1se":
            best_score = float(sel["score"])
            sd = float(np.nanstd(table["score"].values, ddof=1))
            se = sd / max(1, np.sqrt(len(table)))
            cand = table[ table["score"] >= (best_score - se) ].sort_values("L")
            chosen_L = int(cand["L"].iloc[0]) if len(cand) else int(sel["L"])
        else:
            chosen_L = int(sel["L"])

        print(f"[Auto-L] {symbol}: L*={chosen_L}  (rule={auto_train_rule})  "
              f"cal=[{str(cal_start.date())} ~ {str(cal_end.date())}]")
        wf_cfg = WFSets(train_months=chosen_L, test_months=wf_cfg.test_months, warmup_days=wf_cfg.warmup_days)

    if bt_start is not None:
        max_L_for_start = (max(per_month_L_list) if per_month_L_list else wf_cfg.train_months)
        need_train_from = (bt_start - pd.DateOffset(months=max_L_for_start)).normalize()
        needed_start = min(need_train_from, bt_start) - pd.Timedelta(days=warmback_days)
    else:
        needed_start = df0['date'].iloc[0]
    
    df = df0.copy()
    df = df[(df['date'] >= needed_start) & ((df['date'] <= bt_end) if bt_end is not None else True)].reset_index(drop=True)
    if len(df)<150:
        raise RuntimeError("可用数据太短，无法完成月度训练+回测。")

    vprint(f"[{symbol}] 启动严格月度回测（train_months={wf_cfg.train_months}, per_month_L={per_month_L_list}）")
    with Heartbeat(f"{symbol} strict backtest"):
        oos_sig_all, oos_trades_all, oos_metrics_all, month_log = monthly_roll_oos_backtest_strict(
            df, space,
            train_months=wf_cfg.train_months, warmup_days=wf_cfg.warmup_days,
            auto_train_months_per_month=per_month_L_list,
            fees_bps=2.0, slip_bps=3.0, floor_trades=FLOOR_TRADES,
            seeds=(11,), repeats=1, top_n_per_seed=2,
            pop_size=int(getattr(args, "pop_size", 1000)), n_gen=int(getattr(args, "n_gen", 30)), include_hit=False,
            train_cv=None, show_progress=VERBOSE,
            train_only_from=bt_start, 
            cv_purged_horizon_days=wf_cfg.purged_horizon_days,
            cv_embargo_days=wf_cfg.embargo_days,
            max_hold_days=args.max_hold_days,
            base_seed=getattr(args,"base_seed",None),
            seed_scope=str(getattr(args,"seed_scope","per_month")),
            gpu_lock=shared_gpu_lock  # 关键修复：传入共享锁
        )
    vprint(f"[{symbol}] 严格回测完成，开始裁剪窗口/出表…")

    oos_sig = _clip_by_window(oos_sig_all, bt_start, bt_end)
    oos_trades = _clip_by_window(oos_trades_all, bt_start, bt_end)
    if len(oos_sig)==0:
        print(f"[{symbol}] 指定窗口内无数据/无交易。")
    
    metrics = compute_metrics(oos_sig['pnl_net'] if 'pnl_net' in oos_sig.columns else _compute_pnl_net(oos_sig))
    n_trades = len(oos_trades)
    period = {"start": str(oos_sig['date'].iloc[0].date()) if len(oos_sig)>0 else None,
              "end": str(oos_sig['date'].iloc[-1].date()) if len(oos_sig)>0 else None}

    if IO_LEVEL >= 2:
        ledger = oos_sig.copy()
        if 'pnl_net' not in ledger.columns: ledger['pnl_net']=_compute_pnl_net(ledger)
        eq=(1+ledger['pnl_net'].fillna(0.0)).cumprod()
        peak=np.maximum.accumulate(eq.values); dd=eq.values/peak-1.0
        ledger['equity']=eq; ledger['drawdown']=dd
        mret = _calc_monthly_returns(ledger)
        if SAVE_PROFILE.xlsx:
            excel_path = CUR / f"{symbol}_strict_daily.xlsx"
            with Heartbeat(f"{symbol} 写入 Excel"):
                with pd.ExcelWriter(excel_path, engine="xlsxwriter") as writer:
                    dash = pd.DataFrame([{
                        "symbol":symbol, "start":period["start"], "end":period["end"],
                        "ann_ret":metrics["ann_ret"], "sharpe":metrics["sharpe"], "mdd":metrics["mdd"], "calmar":metrics["calmar"],
                        "n_trades":n_trades
                    }])
                    dash.to_excel(writer, sheet_name="0_Dashboard", index=False)
                    ledger.to_excel(writer, sheet_name="1_Daily_Ledger", index=False)
                    oos_trades.to_excel(writer, sheet_name="2_Trades", index=False)
                    month_log.to_excel(writer, sheet_name="3_Monthly_Strict_Params", index=False)
                    mret.to_excel(writer, sheet_name="5_Monthly_Returns", index=False)
            print(f"[{symbol}] Excel 已保存：{excel_path.name}")

            try:
                # 1. 准备数据：确保有 OHLC 和 Pos
                base_cols = ['date', 'open', 'high', 'low', 'close']
                if not all(c in oos_sig.columns for c in base_cols):
                    strategy_df = pd.merge(oos_sig[['date', 'pos']], df[base_cols], on='date', how='left')
                else:
                    strategy_df = oos_sig[base_cols + ['pos']].copy()
                
                # 设置索引方便按日期赋值
                strategy_df = strategy_df.set_index('date').sort_index()
                full_price_df = df.set_index('date').sort_index() # 原始全量数据(用于计算指标)

                # 初始化指标列
                for col in ['ma_mid', 'up', 'lo', 'dif', 'dea', 'hist', 'atr']:
                    strategy_df[col] = np.nan

                # 2. 遍历参数日志，分段计算指标
                # 逻辑：对于 month_log 中的每一个月，用该月的参数，基于截止到该月底的历史数据重算指标
                for _, row in month_log.iterrows():
                    m_str = str(row['month'])  # 例如 '2023-01'
                    params = row['param']
                    if isinstance(params, str): params = eval(params)

                    # 找到该月在 strategy_df 中的行
                    mask = strategy_df.index.astype(str).str.startswith(m_str)
                    if not mask.any(): continue
                    
                    # 确定该月的结束日期
                    current_month_end = strategy_df.index[mask].max()
                    
                    # 从全量数据中截取截止到本月底的数据 (保证 MACD/EMA 有足够的预热数据)
                    sub_df = full_price_df.loc[:current_month_end]
                    if len(sub_df) < 50: continue

                    # 提取参数
                    p_bb_n = int(params.get('bb_n', 20))
                    p_bb_k = float(params.get('bb_k', 2.0))
                    p_macd_f = int(params.get('macd_fast', 12))
                    p_macd_s = int(params.get('macd_slow', 26))
                    p_macd_si = int(params.get('macd_signal', 9))
                    p_atr_n = int(params.get('atr_n', 14))

                    # 计算指标 (复用脚本中已有的函数)
                    # 注意：这些函数返回的数据长度与 sub_df 一致
                    _m, _up, _lo = bbands(sub_df['close'], p_bb_n, p_bb_k)
                    _dif, _dea, _hist = macd(sub_df['close'], p_macd_f, p_macd_s, p_macd_si)
                    _atr = atr(sub_df, p_atr_n)
                    
                    # 辅助函数：将计算结果对齐并切片
                    def get_vals(src, target_index):
                        # src 可能是 Series 或 numpy array，统一转 Series 并通过索引取值
                        if not hasattr(src, 'reindex'):
                            src = pd.Series(src, index=sub_df.index)
                        return src.reindex(target_index)

                    # 只将属于该月部分的计算结果赋值回去
                    target_idx = strategy_df.index[mask]
                    
                    strategy_df.loc[mask, 'ma_mid'] = get_vals(_m, target_idx)
                    strategy_df.loc[mask, 'up']     = get_vals(_up, target_idx)
                    strategy_df.loc[mask, 'lo']     = get_vals(_lo, target_idx)
                    strategy_df.loc[mask, 'dif']    = get_vals(_dif, target_idx)
                    strategy_df.loc[mask, 'dea']    = get_vals(_dea, target_idx)
                    strategy_df.loc[mask, 'hist']   = get_vals(_hist, target_idx)
                    strategy_df.loc[mask, 'atr']    = get_vals(_atr, target_idx)

                # 3. 还原索引并保存
                strategy_df = strategy_df.reset_index()
                out_strat_path = CUR / f"{symbol}_策略数据.xlsx"
                
                # 指定输出列顺序
                final_cols = ['date', 'open', 'high', 'low', 'close', 
                              'ma_mid', 'up', 'lo', 'dif', 'dea', 'hist', 'atr', 'pos']
                final_cols = [c for c in final_cols if c in strategy_df.columns]
                
                strategy_df[final_cols].to_excel(out_strat_path, index=False)
                print(f"[{symbol}] 策略数据已保存：{out_strat_path.name}")
                
            except Exception as e:
                print(f"[{symbol}] 生成策略数据失败: {e}")
                import traceback
                traceback.print_exc()

        if SAVE_PROFILE.plots:
            eq_png = CUR / f"{symbol}_strict_equity.png"
            vprint(f"[{symbol}] 绘图中…")
            plot_equity_curve(ledger, eq_png, title=f"{symbol} Equity (Monthly OOS, Strict)")
            pos_png = CUR / f"{symbol}_strict_positions.png"
            plot_positions_curve(ledger, pos_png, title=f"{symbol} Positions (Strict)")
            chart_png = CUR / f"{symbol}_strict_price_signals.png"
            src_price = _clip_by_window(df0, bt_start, bt_end)
            plot_price_bbands_signals(src_price, None, ledger, chart_png, title=f"{symbol} Price / Signals (Strict)")
            print(f"[{symbol}] 图表已保存：{eq_png.name}, {pos_png.name}, {chart_png.name}")

        if SAVE_PROFILE.registry:
            try:
                reg_rows = []
                for _, r in month_log.iterrows():
                    row = {"param_month": r.get("month"), "param_id": r.get("param_id"), "seed_month": r.get("seed_month")}
                    p = r.get("param")
                    if isinstance(p, dict):
                        row.update(p)
                    reg_rows.append(row)
                if reg_rows:
                    reg_df = pd.DataFrame(reg_rows).sort_values("param_month")
                    reg_csv  = CUR / f"{symbol}_strict_params_registry.csv"
                    reg_json = CUR / f"{symbol}_strict_params_registry.json"
                    reg_df.to_csv(reg_csv, index=False, encoding="utf-8-sig")
                    with open(reg_json, "w", encoding="utf-8") as f:
                        json.dump(_jsonify(reg_rows), f, ensure_ascii=False, indent=2)
                    print(f"[{symbol}] 参数登记已保存：{reg_csv.name}, {reg_json.name}")
            except Exception as _e:
                print(f"[{symbol}] 参数登记写入失败：{type(_e).__name__}: {_e}")

        if SAVE_PROFILE.report:
            report_json = CUR / f"{symbol}_report.json"
            with Heartbeat(f"{symbol} 写入 JSON 摘要"):
                with open(report_json, "w", encoding="utf-8") as f:
                    json.dump(_jsonify({
                        "symbol":symbol, "period":period, "metrics":metrics, "n_trades":n_trades,
                        "notes":"Strict monthly handoff; window-limited outputs.",
                        "param_logs": month_log.to_dict(orient="records")
                    }), f, ensure_ascii=False, indent=2)
            print(f"[{symbol}] 摘要已保存：{report_json.name}")
    elif IO_LEVEL == 1:
        try:
            reg_rows = []
            for _, r in month_log.iterrows():
                row = {"param_month": r.get("month"), "param_id": r.get("param_id")}
                p = r.get("param")
                if isinstance(p, dict): row.update(p)
                reg_rows.append(row)
            if SAVE_PROFILE.registry:
                best_json = Path(__file__).parent / f"{symbol}_best_params.json"
                with open(best_json, "w", encoding="utf-8") as f:
                    json.dump(_jsonify({
                        "symbol": symbol,
                        "period": period,
                        "metrics": metrics,
                        "param_registry": reg_rows
                    }), f, ensure_ascii=False, indent=2)
                print(f"[{symbol}] 已保存最佳结果：{best_json.name}")
            if SAVE_PROFILE.report:
                report_json = CUR / f"{symbol}_report.json"
                with open(report_json, "w", encoding="utf-8") as f:
                    json.dump(_jsonify({
                        "symbol":symbol, "period":period, "metrics":metrics,
                        "n_trades":len(oos_trades),
                        "notes":"Lite mode summary (no PNG/XLSX).",
                        "param_registry": reg_rows
                    }), f, ensure_ascii=False, indent=2)
                print(f"[{symbol}] 轻量摘要已保存：{report_json.name}")
        except Exception as _e:
            print(f"[{symbol}] 轻量输出失败：{type(_e).__name__}: {_e}")

    return {"symbol":symbol, **metrics, "n_trades":n_trades, "start":period["start"], "end":period["end"]}

# ========= (补全) 生产模式并行 Worker =========
def _production_worker(args):
    """
    生产模式子进程：为单只股票生成下个月的最佳参数
    """
    (path, space, lookback_months, fees_bps, slip_bps, pop_size, n_gen, gpu_lock, objective_mode) = args
    
    # 子进程初始化全局锁
    global _GLOBAL_GPU_LOCK
    _GLOBAL_GPU_LOCK = gpu_lock
    
    try:
        symbol = path.stem
        # 1. 读取数据
        df = _load_ohlcv_with_cache(path, use_cache=True)
        if len(df) < 100: return None

        # 2. 截取训练窗口 (最近 N 个月)
        last_date = df['date'].iloc[-1]
        start_date = (last_date - pd.DateOffset(months=lookback_months)).normalize()
        df_train = df[df['date'] >= start_date].copy()
        
        valid_len = len(df_train)
        if valid_len < 50: return None

        # 3. 设置交叉验证 (最后一段留作验证)
        # 生产模式下，我们希望用尽可能新的数据训练，但为了防过拟合，还是保留两段式验证
        if valid_len < 200:
            wf_prod = WFSets(train_months=lookback_months, test_months=0, warmup_days=60)
        else:
            wf_prod = WFSets(train_months=12, test_months=3, warmup_days=60, 
                             purged_horizon_days=0, embargo_days=0)

        # 4. 运行优化
        best_p, best_m, _ = nsga2_multi_seed(
            df_train, space, 
            wf_cv=wf_prod, 
            seeds=(42, 88), repeats=1, 
            pop_size=pop_size, n_gen=n_gen, 
            floor_trades=3,
            fees_bps=fees_bps, slip_bps=slip_bps,
            show_progress=False, 
            objective_mode=objective_mode
        )
        
        # 5. 显式清理
        del df, df_train
        gc.collect()
        
        return {
            "symbol": symbol,
            "data_end_date": str(last_date.date()),
            "next_month_params": best_p,
            "cv_avg_metrics": best_m,
            "n_trades": int(best_m.get("n_trades", 0)),
            "desc": f"{symbol}: 年化 {best_m.get('ann_ret',0):.1%} 夏普 {best_m.get('sharpe',0):.2f}"
        }

    except Exception as e:
        print(f"[{path.stem}] Error: {e}")
        return None

# ========= 生产模式主函数 =========
def run_production_mode(xlsx_paths, space, lookback_months=18, fees_bps=2.0, slip_bps=3.0, pop_size=1000, n_gen=30, objective_mode="pareto_calmar_ret"):
    """
    生产模式：批量生成所有股票的下月参数，并保存到 JSON/Excel
    """
    # 自动计算核数
    n_jobs = max(1, int(os.environ.get("NSGA_WORKERS", max(1, os.cpu_count() - 2))))
    
    print(f"\n======== 启动生产模式 (并行加速 x{n_jobs}) ========")
    print(f"待处理股票: {len(xlsx_paths)} 只")
    print(f"参数配置: 回看{lookback_months}月 | 种群{pop_size} | 代数{n_gen}\n")
    print(f"当前寻优风格: {GOAL_MODE_TO_LABEL.get(objective_mode, objective_mode)}\n")
    
    # 1. 初始化共享锁 (内存优化版)
    from multiprocessing import Manager
    m = Manager()
    shared_lock = m.Lock()

    # 2. 准备任务
    tasks = []
    for path in xlsx_paths:
        tasks.append((path, space, lookback_months, fees_bps, slip_bps, pop_size, n_gen, shared_lock, objective_mode))

    out_file = Path(__file__).parent / "PRODUCTION_PARAMS.json"
    excel_file = Path(__file__).parent / "PRODUCTION_PARAMS_REVIEW.xlsx"
    
    # 3. 并行执行
    results = []
    # 使用 imap_unordered 实时获取结果
    with multiprocessing.Pool(processes=n_jobs, maxtasksperchild=1) as pool:
        for res in pool.imap_unordered(_production_worker, tasks):
            if res is not None:
                results.append(res)
                print(f"  -> [完成] {res['desc']}")
                
                # --- 实时增量保存 JSON (防止跑一半断电) ---
                try:
                    # 读取旧数据
                    existing_data = []
                    if out_file.exists():
                        try:
                            with open(out_file, "r", encoding="utf-8") as f:
                                content = f.read()
                                if content.strip(): existing_data = json.loads(content)
                        except: pass
                    
                    # 构造新条目
                    new_entry = {
                        "symbol": res["symbol"],
                        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), 
                        "data_end_date": res["data_end_date"],
                        "next_month_params": res["next_month_params"],
                        "backtest_metrics": res["cv_avg_metrics"] 
                    }
                    
                    # 去重：如果同股票同日期已存在，覆盖之；否则追加
                    # 简单策略：先删掉旧的同名同日期记录
                    existing_data = [x for x in existing_data 
                                     if not (x["symbol"] == new_entry["symbol"] and x["data_end_date"] == new_entry["data_end_date"])]
                    existing_data.append(new_entry)
                    
                    # 写入
                    with open(out_file, "w", encoding="utf-8") as f:
                        json.dump(_jsonify(existing_data), f, ensure_ascii=False, indent=2)
                        
                except Exception as e:
                    print(f"  -> [保存出错] {e}")
            
            # 强制内存回收
            gc.collect()

    # 导出本次寻优的 年化收益 & 夏普比率 到独立Excel
    if results:
        try:
            summary_rows = []
            for r in results:
                # 1. 提取基础信息
                metrics = r.get("cv_avg_metrics", {})
                
                row = {
                    "股票代码": r["symbol"],
                    "数据截止日": r["data_end_date"],
                    # 2. 重点提取你关心的指标
                    "年化收益率": metrics.get("ann_ret", 0.0),
                    "夏普比率": metrics.get("sharpe", 0.0),
                    "最大回撤": metrics.get("mdd", 0.0), # 顺便带上回撤，参考价值大
                    "胜率": metrics.get("hit_rate", 0.0),
                    "交易次数": r.get("n_trades", metrics.get("n_trades", 0))
                }
                
                # 3. 附带上对应的参数 (方便看到好结果后知道参数是什么)
                params = r.get("next_month_params", {})
                row.update(params) # 把 {'bb_n': 20, ...} 展开进列里
                
                summary_rows.append(row)
            
            # 4. 转为 DataFrame 并排序
            df_res = pd.DataFrame(summary_rows)
            
            # 优先按夏普比率降序排列，方便你筛选优质标的
            if "夏普比率" in df_res.columns:
                df_res = df_res.sort_values(by="夏普比率", ascending=False)
            
            # 5. 保存文件 (文件名带时间戳，防止覆盖)
            timestamp = time.strftime('%Y%m%d_%H%M')
            # 文件名例如：本次寻优结果_20251231_1030.xlsx
            excel_path = Path(__file__).parent / f"本次寻优结果_{timestamp}.xlsx"
            
            df_res.to_excel(excel_path, index=False, float_format="%.4f")
            print(f"[OK] [统计] 本次结果已保存: {excel_path.name} (按夏普排序)")
            
        except Exception as e:
            print(f"[Error] [统计] Excel 保存失败: {e}")
            import traceback

            traceback.print_exc()
    # =======================================================        

    print(f"\n======== 生产模式完成 ========")
    print(f"JSON 参数表: {out_file.name}")
    
    # 4. 最后生成汇总 Excel
    try:
        if out_file.exists():
            with open(out_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data:
                df_review = pd.json_normalize(data)
                # 列名美化
                df_review.columns = [c.replace("next_month_params.", "").replace("backtest_metrics.", "M_") for c in df_review.columns]
                # 排序
                if "symbol" in df_review.columns and "data_end_date" in df_review.columns:
                    df_review = df_review.sort_values(by=["symbol", "data_end_date"], ascending=[True, False])
                
                df_review.to_excel(excel_file, index=False, float_format="%.4f")
                print(f"Excel 汇总表: {excel_file.name}")
    except Exception as e:
        print(f"Excel 生成失败: {e}")

# ========= 主程序 =========
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Strict monthly handoff backtest with custom window and slim outputs.")
    parser.add_argument("--goal", type=int, choices=[1,2,3], default=None, help="回测目标: 1=夏普优先 2=回撤优先 3=兼顾卡玛和年化")
    parser.add_argument("--floor-trades", type=int, default=1, help="每个CV窗口最低交易笔数...")
    parser.add_argument("--exec-mode", type=str, choices=["close2open","orders_at_open"], default="orders_at_open", help="执行口径...")
    parser.add_argument("--bt-start", type=str, default=None, help="回测起始日 YYYY-MM-DD")
    parser.add_argument("--bt-end",   type=str, default=None, help="回测结束日 YYYY-MM-DD（含当日）")
    parser.add_argument("--bt-range", type=str, default=None, help="回测区间...")
    parser.add_argument("--purged-horizon-days", type=int, default=0, help="PurgedKFold...")
    parser.add_argument("--embargo-days", type=int, default=0, help="Embargo...")
    parser.add_argument("--auto-train-months", type=str, default=None, help="候选训练窗...")
    parser.add_argument("--cal-range", type=str, default=None, help="校准区间...")
    parser.add_argument("--auto-train-rule", type=str, default="best", choices=["best","1se"], help="选择规则...")
    parser.add_argument("--auto-train-months-per-month", type=str, default="18,21,24", help="逐月候选训练窗...")
    parser.add_argument("--verbose", action="store_true", default=True, help="显示详细进度...")
    parser.add_argument("--no-verbose", action="store_false", dest="verbose", help="关闭详细进度...")
    parser.add_argument("--progress-every", type=int, default=5, help="NSGA-II 进度...")
    parser.add_argument("--heartbeat-sec", type=int, default=120, help="长任务心跳...")
    parser.add_argument("--nsga-workers", type=int, default=28, help="NSGA-II 并行...")
    parser.add_argument("--no-io", action="store_true", help="关闭 Excel/PNG/JSON...")
    parser.add_argument("--io-level", type=int, choices=[0,1,2], default=2, help="I/O 等级...")
    parser.add_argument("--save-level", choices=["full","lite","summary","none"], default=None, help="保存等级...")
    parser.add_argument("--no-plots", action="store_true", help="强制不画图...")
    parser.add_argument("--no-xlsx",  action="store_true", help="强制不导出Excel")
    parser.add_argument("--cache-feather", action="store_true", help="启用 .feather 缓存...")
    parser.add_argument("--bt-warmback-days", type=int, default=None, help="指标预热天数...")
    parser.add_argument("--max-hold-days", type=int, default=42, help="持仓最长天数...")
    parser.add_argument("--base-seed", type=int, default=None, help="可复现随机模式...")
    parser.add_argument("--seed-scope", type=str, choices=["per_month","per_run"], default="per_month", help="种子作用域...")
    parser.add_argument("--deterministic", action="store_true", help="更强可复现...")
    parser.add_argument("--production", action="store_true", help="启用生产模式...")
    parser.add_argument("--lookback-months", type=int, default=None, help="生产模式回溯月份")
    parser.add_argument("--pop-size", type=int, default=1000, help="遗传算法种群大小 (默认1000)")
    parser.add_argument("--n-gen", type=int, default=30, help="遗传算法迭代代数 (默认30)")

    args = parser.parse_args()

    # 1. 扫描文件 (files)
    CUR = Path(__file__).parent
    files = sorted([
        p for p in CUR.glob("*.xlsx")
        if (not p.name.startswith("~$"))
        and ("_strict_" not in p.stem.lower())
        and (not p.name.startswith("本次寻优结果")) # [新增] 排除结果文件
        and (not p.name.startswith("PRODUCTION_PARAMS")) # [新增] 排除参数文件
    ])
    if not files: raise SystemExit(f"当前文件夹没有 .xlsx 文件：{CUR.resolve()}")

    # 2. 定义参数空间 (space)
    space = {
        "bb_n":        [18,21,24,27,30],
        "bb_k":        {"type":"float","low":1.2,"high":2.0,"step":0.2},
        "bounce_days": [2,3,4],
        "macd_fast":   {"type":"int","low":8,"high":16,"step":2},
        "macd_slow":   {"type":"int","low":20,"high":36,"step":2},
        "macd_signal": {"type":"int","low":6,"high":12,"step":2},
        "macd_mode":   ["hist_up","golden_cross"],
        "macd_window": [2,3],
        "atr_n":       {"type":"int","low":12,"high":30,"step":2},
        "a1":          {"type":"float","low":1.0,"high":1.8,"step":0.2},
        "b1":          {"type":"float","low":1.4,"high":2.4,"step":0.2},
        "b2":          {"type":"float","low":2.4,"high":3.6,"step":0.2},
        "add_on":      [True, False],
        "cooldown":    {"type":"int","low":3,"high":5,"step":1},
    }

    # ==========================================
    # 交互式模式选择
    # ==========================================
    import sys
    
    # 默认模式
    mode_choice = "1" if getattr(args, "production", False) else "2"

    # 如果没有在命令行指定 --production，且处于交互终端，则询问
    if not getattr(args, "production", False):
        try:
            print("\n========================================")
            print("  请选择运行模式 (Run Mode):")
            print("  1. 生成下月参数 (生产模式 - Production)")
            print("  2. 历史回测 (Backtest Mode)")
            print("========================================")
            user_input = input("请输入 1 或 2 (默认 2): ").strip()
            if user_input == "1":
                mode_choice = "1"
            else:
                mode_choice = "2"
        except Exception:
            pass

    g_raw = getattr(args, "goal", None)
    if g_raw is None:
        if not sys.stdin or not sys.stdin.isatty():
            g_raw = "3"
        else:
            try:
                print("[交互] 请选择寻优风格：")
                print(" 1 = 夏普优先")
                print(" 2 = 回撤优先")
                print(" 3 = 兼顾卡玛和年化")
                g_raw = input("请输入 1 / 2 / 3（默认 3）: ").strip() or "3"
            except Exception:
                g_raw = "3"

    GOAL, GOAL_MODE, GOAL_LABEL = resolve_goal_mode(g_raw)
    os.environ["GOAL_MODE"] = GOAL_MODE
    print(f"[Goal] 当前目标：{GOAL} -> {GOAL_LABEL}", flush=True)

    # 执行生产模式
    if mode_choice == "1":
        # 如果是生产模式，直接调用
        lookback_months = getattr(args, "lookback_months", None)
        if lookback_months is None:
            if not sys.stdin or not sys.stdin.isatty():
                lookback_months = 18
            else:
                try:
                    lookback_months = int(input("生产模式回溯月份（默认 18）: ").strip() or "18")
                except Exception:
                    lookback_months = 18
        run_production_mode(files, space, lookback_months=lookback_months, pop_size=1000, n_gen=30, objective_mode=GOAL_MODE)
        sys.exit(0)
    
    # ==========================================
    # 历史回测逻辑
    # ==========================================

    IO_LEVEL = 0 if getattr(args, "no_io", False) else int(getattr(args, "io_level", 2))
    if getattr(args, "save_level", None):
        if args.save_level == "full":
            IO_LEVEL = 2
        elif args.save_level in ("lite", "summary"):
            IO_LEVEL = 1
        else:
            IO_LEVEL = 0

    SAVE_PROFILE = resolve_save_profile(args)

    VERBOSE = bool(getattr(args, "verbose", False))
    PROGRESS_EVERY = int(getattr(args, "progress_every", 5))
    HEARTBEAT_SEC = int(getattr(args, "heartbeat_sec", 120))

    if int(getattr(args, "purged_horizon_days", 0) or 0) <= 0:
        args.purged_horizon_days = int(max(1, getattr(args, "max_hold_days", 42)))
        print(f"[CV] PurgedKFold ON: purged_horizon_days={args.purged_horizon_days} (≈ max_hold_days)", flush=True)
    if int(getattr(args, "embargo_days", 0) or 0) <= 0:
        args.embargo_days = 5
        print(f"[CV] Embargo ON: embargo_days={args.embargo_days}", flush=True)
    FLOOR_TRADES = int(getattr(args, "floor_trades", 6))
    EXEC_MODE = getattr(args, "exec_mode", "orders_at_open")
    os.environ["EXEC_MODE"] = EXEC_MODE

    if args.bt_start is None and args.bt_end is None and args.bt_range is None:
        try:
            print("[交互] 未提供 --bt-start/--bt-end/--bt-range，将进入交互模式。直接回车表示不限制。")
            s = input("回测起始日 YYYY-MM-DD（如 2018-01-01，空=按数据最早）: ").strip()
            e = input("回测结束日 YYYY-MM-DD（如 2024-09-30，空=按数据最晚）: ").strip()
            if s or e:
                args.bt_start = s or None
                args.bt_end   = e or None
        except Exception:
            pass

    bt_start, bt_end = _parse_bt_range(args.bt_start, args.bt_end, args.bt_range)

    print(f"[GPU] USE_GPU={USE_GPU}, CuPy={_HAS_CUPY}, THRESHOLD(N)={_GPU_MIN_N}, NUMBA={_HAS_NUMBA}", flush=True)
    if _HAS_CUPY and USE_GPU:
        try:
            dev = cp.cuda.Device()
            free_b,total_b = cp.cuda.runtime.memGetInfo()
            print(f"[GPU] device={int(dev)}  total={total_b/1e9:.2f} GB  free={free_b/1e9:.2f} GB", flush=True)
        except Exception as _ge:
            print(f"[GPU] 查询显存失败：{_ge}", flush=True)

    # 预热 Numba (可选，防止并行时第一次编译卡顿)
    try:
        _ = _simulate_positions(
            np.zeros(64), np.zeros(64), np.zeros(64), np.zeros(64), np.ones(64),
            np.zeros(64, dtype=np.bool_), np.zeros(64, dtype=np.bool_),
            False, 2, 1.0, 1.0, 1.0,
            0.0, 0, 0.0, 0.0, False
        )
    except Exception:
        pass
    
    wf_cfg = WFSets(
        train_months=24, test_months=3, warmup_days=60,
        purged_horizon_days=int(getattr(args, "purged_horizon_days", 0)),
        embargo_days=int(getattr(args, "embargo_days", 0))
    )

    auto_L_list = None
    per_month_L_list = None
    auto_train_months = getattr(args, "auto_train_months", None)
    if auto_train_months:
        auto_L_list = [int(x) for x in auto_train_months.split(",") if x.strip()]
        auto_L_list = sorted(set(auto_L_list))
    per_month_arg = getattr(args, "auto_train_months_per_month", None)
    if per_month_arg:
        per_month_L_list = sorted({int(x) for x in per_month_arg.split(",") if x.strip()})
        print(f"[Auto-L/Monthly] candidates = {per_month_L_list}")

    DEFAULT_PER_MONTH_LS = []
    if (per_month_L_list is None) and (auto_L_list is None):
        per_month_L_list = DEFAULT_PER_MONTH_LS

    auto_warmback = _estimate_warmback_days(space)
    warmback_arg = getattr(args, "bt_warmback_days", None)
    warmback_days = int(warmback_arg) if warmback_arg is not None else auto_warmback
    
    if getattr(args, "deterministic", False):
        os.environ["NSGA_WORKERS"] = "1"  
        print("[NSGA] deterministic mode -> n_processes = 1", flush=True)
    else:
        workers = (int(args.nsga_workers)
                   if getattr(args, "nsga_workers", None) is not None
                   else max(1, (os.cpu_count() or 4) - 2))
        os.environ["NSGA_WORKERS"] = str(max(1, workers))
        print(f"[NSGA] n_processes = {os.environ['NSGA_WORKERS']}", flush=True)

    print(f"[Backtest] window=({bt_start} ~ {bt_end}), warmback_days={warmback_days} (auto={auto_warmback})", flush=True)

    summary_rows=[]
    from multiprocessing import Manager
    
    # 关键修改 1: 在循环外初始化进程管理器和共享锁
    # 这样所有子进程复用同一个锁管理器，不会产生进程泄露
    with Manager() as manager:
        shared_gpu_lock = manager.Lock()
        
        for path in files:
            try:
                # 关键修改 2: 调用 run_one_stock 函数
                # 这样所有临时变量在函数返回后都会失效，便于 GC 回收
                res_row = run_one_stock(
                    path, args, space, shared_gpu_lock, 
                    auto_L_list, per_month_L_list, wf_cfg, 
                    IO_LEVEL, SAVE_PROFILE, CUR, 
                    bt_start, bt_end, warmback_days, FLOOR_TRADES
                )
                summary_rows.append(res_row)
                
                # 关键修改 3: 显式强制清理内存
                gc.collect()
                if _HAS_CUPY and USE_GPU:
                    try:
                        cp.get_default_memory_pool().free_all_blocks()
                        cp.get_default_pinned_memory_pool().free_all_blocks()
                    except: pass
                    
            except Exception as e:
                import traceback
                print(f"[{path.name}] 处理失败：{e}")
                traceback.print_exc()

    if summary_rows and IO_LEVEL >= 1 and (SAVE_PROFILE is None or SAVE_PROFILE.summary):
        summary_df=pd.DataFrame(summary_rows)
        out_sum=Path(__file__).parent / "strict_summary.csv"
        summary_df.to_csv(out_sum, index=False, encoding="utf-8-sig", float_format="%.10g")
        print(f"\n[汇总] 已保存: {out_sum.name}")
