"""Daily execution state machine (FRAMEWORK §4).

Separated from the research replay on purpose: signals produced after the close
may only execute at the next tradable open, never at the close that produced
them. The state machine is re-entrant — replaying a day re-reads stored state and
skips orders that already exist.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Callable

from osc_optimizer.mr_structure.engine import cents, geometry, price, quantity

from .contracts import (AccountState, ContractError, Fill, Order, ParamRow, PlanState, Signal)

EPS = 1e-9


@dataclass
class Context:
    """Everything the state machine may know on `day` (no look-ahead)."""
    calendar: list[str]
    bar: Callable[[str, str], dict | None]
    feature: Callable[[str, str], dict | None]
    allowed: Callable[[str], bool]
    params: dict[str, ParamRow]
    fee: object
    package_id: str
    board: str = "chinext"
    exchange: str = "SZ"
    slippage: float = 0.001
    rule_book: object | None = None


class LotRule:
    """Fallback lot rule; the real run must pass the frozen RuleBook."""

    def __init__(self, step: int = 100, minimum: int = 100):
        self.step, self.minimum = step, minimum

    def round_buy(self, value: int) -> int:
        return max(self.minimum, int(value) // self.step * self.step)

    def valid(self, value: int) -> bool:
        return value >= self.minimum and value % self.step == 0


def _rule(ctx: Context, day: str):
    if ctx.rule_book is not None:
        return ctx.rule_book.resolve(ctx.exchange, ctx.board, day)
    return LotRule()


def next_session(calendar: list[str], day: str) -> str | None:
    try:
        index = calendar.index(day)
    except ValueError:
        raise ContractError(f"日历中没有 {day}") from None
    return calendar[index + 1] if index + 1 < len(calendar) else None


def _lots(position: PlanState) -> int:
    return 200 if position.quantity == 300 else position.leg1


def _iso_day(day: str) -> str:
    """FeeSchedule 的有效期是 YYYY-MM-DD；用 YYYYMMDD 比较会永远判超范围。"""
    text = str(day).replace("-", "")[:8]
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}"


def _sell(state: AccountState, day: str, symbol: str, quantity: int, px: float,
          reason: str, fee, events: list[dict], phase: int) -> None:
    position = state.positions[symbol]
    quantity = min(quantity, position.remaining)
    if quantity <= 0:
        return
    notional = cents(px * quantity)
    charge = cents(fee.charge("SELL", Decimal(notional) / 100, _iso_day(day)))
    flow = notional - charge
    state.cash += flow / 100
    position.remaining -= quantity
    fill = Fill(fill_id=f"{symbol}:{position.plan_id}:{day}:S:{reason}", order_id=f"{position.plan_id}:{reason}",
                day=day, symbol=symbol, side="SELL", quantity=quantity, price=px,
                fee=charge / 100, cash_delta=flow / 100, reason=reason, plan_id=position.plan_id)
    events.append(dict(kind="fill", phase=phase, **fill.__dict__))
    if position.remaining == 0:
        del state.positions[symbol]


def run_day(state: AccountState, day: str, ctx: Context) -> list[dict]:
    """Process one market day: exits first, then queued entries, then new intents.

    Input unit contract (engineering normalization only):

    - ``bars[symbol]`` supplies raw OHLC (open/high/low/close) plus an
      explicit positive finite ``factor``. A ``None`` bar or an empty dict
      means 行情不可用 and the symbol is skipped; neither is treated as a
      missing-factor violation.
    - ``feature.center`` / ``feature.mad`` must come from the same adjusted
      price basis as ``rawclose * adj_factor`` (for example the original
      ``FeatureStore.get`` VWAP/MAD, strictly T-1). Unverified raw-feature
      CSVs must not be fed in directly: the production CSV path does not
      record its unit provenance.
    - Existing positions freeze ``entry_factor`` at entry; their
      thresholds, fills, stop checks, marks and valuation use
      ``raw_price * (current_factor / entry_factor)``. New positions fill
      at the same day's raw open and capture that day's factor.
    - EX01 open-to-intraday causality is preserved: signals produced after
      the close only execute at the next tradable open, and intraday
      take-profit happens after the open buy without retroactively funding
      an order that the open cash could not support.
    - This freezes normalized engineering units only. It does not
      implement real dividends, share adjustments, cash distributions or a
      corporate-action ledger, and must not be read as matching real
      broker accounting.
    """
    events: list[dict] = []
    if state.last_processed_day and day <= state.last_processed_day:
        return events
    rule = _rule(ctx, day)

    symbols = []
    for symbol in state.positions:
        if symbol not in symbols:
            symbols.append(symbol)
    for symbol in state.intents:
        if symbol not in symbols:
            symbols.append(symbol)
    for symbol in ctx.params:
        if symbol not in symbols:
            symbols.append(symbol)
    bars = {}
    for symbol in symbols:
        bars[symbol] = ctx.bar(symbol, day)

    for symbol in state.positions:
        factor = state.positions[symbol].entry_factor
        if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not math.isfinite(factor) or factor <= 0:
            raise ContractError(f"持仓 entry_factor 非法：{symbol}")
    for symbol in symbols:
        bar = bars[symbol]
        if not bar:
            continue
        factor = bar.get("factor")
        if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not math.isfinite(factor) or factor <= 0:
            raise ContractError(f"行情 factor 非法：{symbol}")
        for name in ("open", "high", "low", "close"):
            value = bar[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ContractError(f"行情价格非法：{symbol}.{name}")
        if symbol in state.positions:
            position = state.positions[symbol]
            ratio = factor / position.entry_factor
            if not math.isfinite(ratio) or ratio <= 0:
                raise ContractError(f"归一化比例非法：{symbol}")
            for name in ("open", "high", "low", "close"):
                scaled = bar[name] * ratio
                if not math.isfinite(scaled) or scaled <= 0:
                    raise ContractError(f"归一化价格非法：{symbol}.{name}")

    # 月度计划修订：进入新月份后，若有该股当月合格参数且无待止损，按新参数重算
    # stop/tp1/tp2；几何无效则保留旧计划并留事件。已触发的待止损不得被撤销。
    month = day[:6]          # YYYYMM；用 day[:7] 会在每跨 10 天时误判新月
    prev_month = state.last_processed_day[:6] if state.last_processed_day else ""
    if month != prev_month:
        for symbol, position in list(state.positions.items()):
            base = dict(kind="revisions", day=day, symbol=symbol, plan_id=position.plan_id,
                        prev_day=state.last_processed_day)
            if position.pending_stop:
                events.append(dict(base, status="SKIPPED_PENDING_STOP"))
                continue
            row = ctx.params.get(symbol)
            if row is None or row.status != "SELECTED":
                events.append(dict(base, status="NO_QUALIFIED_PARAMETER"))
                continue
            context = ctx.feature(symbol, day)
            bar = bars[symbol]
            if context is None or not bar or not bar.get("tradable", True):
                events.append(dict(base, status="FEATURE_UNAVAILABLE"))
                continue
            plan = geometry(position.entry_price, context["center"] / position.entry_factor,
                            context["mad"] / position.entry_factor, row, revision=True)
            if not plan:
                events.append(dict(base, status="INVALID_KEEP_PREVIOUS"))
                continue
            old = (position.stop, position.tp1, position.tp2)
            position.stop, position.tp1, position.tp2 = plan
            position.revision += 1
            events.append(dict(base, revision=position.revision, parameter_id=row.parameter_id,
                               old=old, new=plan, status="APPLIED"))

    # 开盘事件：先执行前一日确认的止损卖出，其净收入在当日开盘即可用于买入。
    for symbol in list(state.positions):
        position = state.positions[symbol]
        bar = bars[symbol]
        if not bar or not bar.get("tradable", True):
            continue
        if position.pending_stop and position.pending_stop < day:
            ratio = bar["factor"] / position.entry_factor
            _sell(state, day, symbol, position.remaining,
                  price(bar["open"] * ratio * (1 - ctx.slippage)),
                  "CLOSE_STOP_NEXT_OPEN", ctx.fee, events, 1)

    for symbol in list(state.intents):
        intent = state.intents[symbol]
        if intent["execute_day"] != day:
            continue
        order_id = intent["order_id"]
        if order_id in state.applied_orders:
            state.intents.pop(symbol, None)
            continue
        row: ParamRow | None = ctx.params.get(symbol)
        bar = bars[symbol]
        if row is None or row.status != "SELECTED" or not bar or not bar.get("tradable", True):
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="PARAM_OR_BAR_UNAVAILABLE"))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        if symbol in state.positions or not ctx.allowed(symbol):
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="POOL_OR_HOLDING"))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        entry = bar["open"]
        factor = bar["factor"]
        center = intent.get("center")
        mad = intent.get("mad")
        if center is None or mad is None:
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="FEATURE_UNAVAILABLE"))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        plan = geometry(entry, center / factor, mad / factor, row)
        if not plan:
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="INVALID_PRICE_GEOMETRY"))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        shares = quantity(entry, rule)
        notional = cents(entry * shares)
        charge = cents(ctx.fee.charge("BUY", Decimal(notional) / 100, _iso_day(day)))
        if shares <= 0:
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="LOT_OR_CAP"))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        if state.cash < (notional + charge) / 100:
            events.append(dict(kind="order", day=day, symbol=symbol, order_id=order_id,
                               status="REJECTED", reason="CASH_INSUFFICIENT",
                               required=(notional + charge) / 100, cash=state.cash))
            state.intents.pop(symbol, None)
            state.applied_orders.append(order_id)
            continue
        state.cash -= (notional + charge) / 100
        first = 200 if shares == 300 else rule.round_buy(shares // 2)
        state.positions[symbol] = PlanState(
            plan_id=f"{day}:{symbol}", symbol=symbol, entry_day=day, entry_price=entry,
            quantity=shares, remaining=shares, leg1=first, stop=plan[0], tp1=plan[1], tp2=plan[2],
            parameter_id=row.parameter_id, package_id=ctx.package_id, entry_factor=factor,
            last_mark=entry)
        fill = Fill(fill_id=f"{symbol}:{day}:B", order_id=order_id, day=day, symbol=symbol,
                    side="BUY", quantity=shares, price=entry, fee=charge / 100,
                    cash_delta=-(notional + charge) / 100, reason="ENTRY", plan_id=f"{day}:{symbol}")
        events.append(dict(kind="fill", phase=2, **fill.__dict__))
        state.applied_orders.append(order_id)
        state.intents.pop(symbol, None)

    # 盘中止盈：此时开盘买入已完成，止盈收入不得反过来为当日开盘买单提供资金。
    for symbol in list(state.positions):
        position = state.positions[symbol]
        bar = bars[symbol]
        if not bar or not bar.get("tradable", True):
            continue
        if position.pending_stop and position.pending_stop < day:
            continue
        if position.entry_day >= day or position.remaining <= 0:
            continue
        high = bar["high"] * (bar["factor"] / position.entry_factor)
        first = min(_lots(position) - position.sold1, position.remaining)
        if first > 0 and high + EPS >= position.tp1:
            _sell(state, day, symbol, first, price(position.tp1 * (1 - ctx.slippage)), "TP1",
                  ctx.fee, events, 3)
            if symbol in state.positions:
                state.positions[symbol].sold1 += first
        if symbol in state.positions and state.positions[symbol].remaining > 0 and high + EPS >= position.tp2:
            _sell(state, day, symbol, state.positions[symbol].remaining,
                  price(position.tp2 * (1 - ctx.slippage)), "TP2", ctx.fee, events, 3)

    for symbol, position in state.positions.items():
        bar = bars[symbol]
        if bar and bar.get("tradable", True):
            close = bar["close"] * (bar["factor"] / position.entry_factor)
            position.last_mark = close
            if position.remaining > 0 and position.entry_day < day and close + EPS <= position.stop:
                position.pending_stop = day
                events.append(dict(kind="stop_marked", day=day, symbol=symbol, close=close,
                                   stop=position.stop))

    if not state.intents:
        state.intents = {}
    execute_day = next_session(ctx.calendar, day)
    if execute_day:
        for symbol, row in ctx.params.items():
            if symbol in state.positions or symbol in state.intents:
                continue
            if row.status != "SELECTED" or not ctx.allowed(symbol):
                continue
            bar = bars[symbol]
            if not bar or not bar.get("tradable", True):
                continue
            context = ctx.feature(symbol, day)
            if context is None or not context.get("repair", False):
                continue
            factor = bar["factor"]
            entry = bar["close"]
            allowed_px = min(context["center"] / factor - row.entry * context["mad"] / factor,
                             context["center"] / factor - row.a * context["mad"] / factor - 0.01)
            if entry > allowed_px:
                continue
            plan = geometry(entry, context["center"] / factor, context["mad"] / factor, row)
            if not plan:
                continue
            signal = Signal(signal_at=f"{day}T15:05:00+08:00", decision_at=f"{day}T15:05:00+08:00",
                            earliest_execute_at=f"{execute_day}T09:30:00+08:00", symbol=symbol,
                            action="BUY", reason="ENTRY_INTENT", parameter_id=row.parameter_id,
                            package_id=ctx.package_id, reference_price=entry,
                            entry_upper=allowed_px, levels=dict(stop=plan[0], tp1=plan[1], tp2=plan[2]))
            signal.validate()
            order = Order(order_id=f"{symbol}:{day}:B", signal_at=signal.signal_at,
                          earliest_execute_at=signal.earliest_execute_at, symbol=symbol, side="BUY",
                          quantity=0, status="PENDING", reason="ENTRY_INTENT", plan_id=None,
                          package_id=ctx.package_id)
            state.intents[symbol] = dict(execute_day=execute_day, order_id=order.order_id,
                                        center=context["center"], mad=context["mad"],
                                        factor=factor)
            events.append(dict(kind="signal", **signal.__dict__))
            events.append(dict(kind="order", **order.__dict__))

    state.last_processed_day = day
    state.last_package_id = ctx.package_id
    marks = sum(p.last_mark * p.remaining for p in state.positions.values())
    state.equity = state.cash + marks
    events.append(dict(kind="equity", day=day, cash=state.cash, market_value=marks, equity=state.equity,
                       positions=len(state.positions)))
    return events
