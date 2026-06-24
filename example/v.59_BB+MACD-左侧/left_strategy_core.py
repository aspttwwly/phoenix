from __future__ import annotations

import numpy as np
import pandas as pd


ANTITREND_ON = True
ANTITREND_LOOKBACK = 5
DD_PCT_DISABLE_ADDON = 0.08
FAST_DAYS = 10
FAST_B1 = 1.4
FAST_B2 = 2.0
MAX_HOLD_DAYS = 42


def bbands(close, n=20, k=2.0):
    s = pd.Series(close)
    m = s.rolling(n).mean()
    sd = s.rolling(n).std(ddof=0)
    return m.values, (m + k * sd).values, (m - k * sd).values


def macd(close, fast=12, slow=26, signal=9):
    s = pd.Series(close)
    ema_fast = s.ewm(span=fast, adjust=False).mean()
    ema_slow = s.ewm(span=slow, adjust=False).mean()
    dif = ema_fast - ema_slow
    dea = dif.ewm(span=signal, adjust=False).mean()
    hist = dif - dea
    return dif.values, dea.values, hist.values


def atr(high, low, close, n=14):
    h, l, c = pd.Series(high), pd.Series(low), pd.Series(close)
    tr1 = h - l
    tr2 = (h - c.shift(1)).abs()
    tr3 = (l - c.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(n).mean().values


def rolling_window_all_true(arr_bool, window):
    arr = np.asarray(arr_bool, dtype=bool)
    n = len(arr)
    out = np.zeros(n, dtype=bool)
    if window <= 0 or window > n:
        return out
    curr = int(arr[:window].sum())
    if curr == window:
        out[window - 1] = True
    for i in range(window, n):
        curr += int(arr[i]) - int(arr[i - window])
        if curr == window:
            out[i] = True
    return out


def rolling_window_any_true(arr_bool, window):
    arr = np.asarray(arr_bool, dtype=bool)
    n = len(arr)
    out = np.zeros(n, dtype=bool)
    if window <= 0 or window > n:
        return out
    curr = int(arr[:window].sum())
    if curr > 0:
        out[window - 1] = True
    for i in range(window, n):
        curr += int(arr[i]) - int(arr[i - window])
        if curr > 0:
            out[i] = True
    return out


def compute_left_strategy_features(df, params):
    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)

    bb_n = int(params.get("bb_n", 20))
    bb_k = float(params.get("bb_k", 2.0))
    bounce_days = int(params.get("bounce_days", 2))
    macd_f = int(params.get("macd_fast", 12))
    macd_s = int(params.get("macd_slow", 26))
    macd_si = int(params.get("macd_signal", 9))
    macd_mode = params.get("macd_mode", "hist_up")
    macd_window = int(params.get("macd_window", 2))
    atr_n = int(params.get("atr_n", 14))
    add_on = bool(params.get("add_on", True))

    ma_mid, up, lo = bbands(close, bb_n, bb_k)
    dif, dea, hist = macd(close, macd_f, macd_s, macd_si)
    atrv = atr(high, low, close, atr_n)

    touched = np.nan_to_num(close <= lo, nan=False)
    back_above = np.nan_to_num(close > lo, nan=False)

    consec = np.zeros(len(close), dtype=np.int32)
    cnt = 0
    for i in range(len(close)):
        if back_above[i]:
            cnt += 1
            consec[i] = cnt
        else:
            cnt = 0
    bounced = back_above & (consec >= bounce_days)

    dif_prev = np.concatenate(([np.nan], dif[:-1]))
    dea_prev = np.concatenate(([np.nan], dea[:-1]))
    hist_diff = np.concatenate(([np.nan], hist[1:] - hist[:-1]))
    hist_up = np.nan_to_num((hist > 0) & (hist_diff > 0), nan=False)
    cross_up = np.nan_to_num((dif_prev <= dea_prev) & (dif > dea), nan=False)

    if macd_mode == "hist_up":
        macd_ok = rolling_window_all_true(hist_up, macd_window)
        strong = cross_up
    else:
        macd_ok = rolling_window_any_true(cross_up, macd_window)
        strong = hist_up

    m20, _, _ = bbands(close, 20, 0.0)
    m60, _, _ = bbands(close, 60, 0.0)
    slope_neg = np.zeros(len(close), dtype=bool)
    if ANTITREND_ON and ANTITREND_LOOKBACK > 0 and len(close) > ANTITREND_LOOKBACK:
        slope_neg[ANTITREND_LOOKBACK:] = (
            m20[ANTITREND_LOOKBACK:] - m20[:-ANTITREND_LOOKBACK]
        ) < 0
    forbid = ((m20 < m60) & slope_neg) if ANTITREND_ON else np.zeros(len(close), dtype=bool)
    forbid = np.nan_to_num(forbid, nan=False)

    idx = np.arange(len(close))
    last_touch_idx = np.where(touched, idx, 0)
    last_touch_idx = np.maximum.accumulate(last_touch_idx)
    has_touched = np.maximum.accumulate(touched.astype(np.int8)).astype(bool)
    recent_touch = has_touched & ((idx - last_touch_idx) <= max(5, bb_n))
    cond_price = bounced & recent_touch

    entry_half = cond_price & macd_ok & (~forbid)
    strong_any = rolling_window_any_true(strong, macd_window) if add_on else np.zeros(len(close), dtype=bool)

    return {
        "close": close,
        "high": high,
        "low": low,
        "ma_mid": ma_mid,
        "up": up,
        "lo": lo,
        "dif": dif,
        "dea": dea,
        "hist": hist,
        "atr": atrv,
        "touched": touched,
        "recent_touch": recent_touch,
        "bounced": bounced,
        "macd_ok": macd_ok,
        "strong_any": strong_any,
        "forbid": forbid,
        "entry_half": entry_half,
    }


def simulate_reference_positions(df, features, params):
    open_ = df["open"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    atrv = np.asarray(features["atr"], dtype=float)
    entry_half = np.asarray(features["entry_half"], dtype=bool)
    strong_any = np.asarray(features["strong_any"], dtype=bool)

    add_on = bool(params.get("add_on", True))
    cooldown = int(params.get("cooldown", 2))
    a1 = float(params.get("a1", 1.4))
    b1 = float(params.get("b1", 1.8))
    b2 = float(params.get("b2", 3.0))

    close_ref = np.concatenate((close[:1], close[:-1]))
    atr_ref = np.concatenate((atrv[:1], atrv[:-1]))

    n = len(close)
    pos = np.zeros(n, dtype=float)
    stop = np.full(n, np.nan, dtype=float)
    tp1 = np.full(n, np.nan, dtype=float)
    tp2 = np.full(n, np.nan, dtype=float)
    forced_exit = np.zeros(n, dtype=bool)

    cooldown_left = 0
    days_in = 0
    tp1_hit_entryref = False
    addon_allowed = True
    add_used = False
    entry_px = 0.0
    entry_atr = 0.0
    highest_close = 0.0
    pending_action = ""
    pending_entry_atr = 0.0

    for i in range(n):
        prev_pos = pos[i - 1] if i > 0 else 0.0
        nxt = prev_pos
        did_partial_exit = False
        partial_exec_today = False

        if pending_action == "BUY_HALF":
            nxt = 0.5
            add_used = False
            addon_allowed = True
            tp1_hit_entryref = False
            entry_px = float(open_[i])
            entry_atr = pending_entry_atr if pending_entry_atr > 0.0 else (
                atr_ref[i] if not np.isnan(atr_ref[i]) else 0.0
            )
            if highest_close <= 0.0 and i > 0:
                highest_close = float(close[i - 1])
        elif pending_action == "BUY_ADD":
            nxt = 1.0
            add_used = True
        elif pending_action == "SELL_HALF":
            nxt = 0.5
            add_used = True
            partial_exec_today = True
        elif pending_action == "SELL_ALL":
            nxt = 0.0
            cooldown_left = cooldown
            addon_allowed = True
            add_used = False
            tp1_hit_entryref = False
            entry_px = 0.0
            entry_atr = 0.0
            highest_close = 0.0
            days_in = 0

        pending_action = ""
        pending_entry_atr = 0.0

        if nxt > 0.0:
            days_in = days_in + 1 if prev_pos > 0.0 else 1
        else:
            days_in = 0
            highest_close = 0.0

        signal_high = highest_close
        b1_eff, b2_eff = b1, b2
        if nxt > 0.0 and FAST_DAYS > 0 and days_in >= FAST_DAYS and not tp1_hit_entryref:
            if 0 < FAST_B1 < b1_eff:
                b1_eff = FAST_B1
            if 0 < FAST_B2 < b2_eff:
                b2_eff = FAST_B2

        if nxt > 0.0 and not np.isnan(atr_ref[i]):
            stop[i] = signal_high - a1 * atr_ref[i]
            tp1[i] = close_ref[i] + b1_eff * atr_ref[i]
            tp2[i] = close_ref[i] + b2_eff * atr_ref[i]

        if nxt > 0.0:
            if not tp1_hit_entryref:
                base_atr = entry_atr if entry_atr > 0.0 else 1e-12
                if high[i] >= (entry_px + b1 * base_atr):
                    tp1_hit_entryref = True
            if addon_allowed and DD_PCT_DISABLE_ADDON > 0.0 and entry_px > 0.0:
                if (entry_px - low[i]) / max(entry_px, 1e-12) >= DD_PCT_DISABLE_ADDON:
                    addon_allowed = False

        if nxt > 0.0 and MAX_HOLD_DAYS > 0 and days_in >= MAX_HOLD_DAYS and not partial_exec_today:
            pending_action = "SELL_ALL"
            forced_exit[i] = True
        elif nxt >= 1.0:
            if not np.isnan(tp1[i]) and high[i] >= tp1[i]:
                pending_action = "SELL_HALF"
                did_partial_exit = True
            elif (not partial_exec_today) and (not np.isnan(stop[i])) and low[i] <= stop[i]:
                pending_action = "SELL_ALL"
        elif nxt > 0.0 and not np.isnan(stop[i]):
            if add_used:
                if (not partial_exec_today) and low[i] <= stop[i]:
                    pending_action = "SELL_ALL"
            else:
                if low[i] <= stop[i]:
                    pending_action = "SELL_ALL"
                elif (not np.isnan(tp2[i])) and high[i] >= tp2[i]:
                    pending_action = "SELL_ALL"

        if not pending_action:
            if nxt <= 1e-12:
                if cooldown_left == 0 and entry_half[i]:
                    pending_action = "BUY_HALF"
                    pending_entry_atr = atrv[i] if not np.isnan(atrv[i]) else 0.0
                    highest_close = float(close[i])
            elif add_on and addon_allowed and (not add_used) and abs(nxt - 0.5) < 1e-12 and strong_any[i] and not did_partial_exit and not partial_exec_today:
                pending_action = "BUY_ADD"

        if nxt > 0.0 and close[i] > highest_close:
            highest_close = float(close[i])

        pos[i] = nxt
        if cooldown_left > 0 and nxt <= 1e-12:
            cooldown_left -= 1

    return {
        "pos": pos,
        "stop": stop,
        "tp1": tp1,
        "tp2": tp2,
        "forced_exit": forced_exit,
    }
