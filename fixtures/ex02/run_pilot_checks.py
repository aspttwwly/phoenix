"""Fixed EX02 synthetic normalized-accounting checks; no market data or research entry point."""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import math
import sys
import types
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CODE = "execute.py"
CONTRACTS = "contracts.py"
ENGINE = "engine.py"
COMMAND = "mr_ex02_checks_v1"
SCHEMA = "phoenix_mr_ex02_checks_v1"
EX01_BASE = (
    "normal_cash_entry", "pending_stop_open_proceeds", "old_position_tp1_only",
    "old_position_both_targets", "same_day_t1_no_sale", "close_stop_next_open",
    "same_day_replay_no_duplicate", "missing_bar_preserves_position", "cash_and_shares_conserved",
)
EX01_CAUSAL = (
    "ex01_high_cannot_fund_open", "ex01_low_cannot_fund_open", "ex01_high_low_open_invariant",
    "ex01_partial_intraday_proceeds_cannot_fund_open", "entry_precedes_intraday_sale",
    "phase_order_matches_causality",
)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def captured_modules():
    # Four exact original function ASTs are the complete dependency surface of
    # execute.py. No NumPy stub is installed and the research replay is not run.
    for name in ("osc_optimizer", "osc_optimizer.mr_paper", "osc_optimizer.mr_structure"):
        module = types.ModuleType(name)
        module.__path__ = []
        sys.modules[name] = module
    original = ast.parse((ROOT / ENGINE).read_text(encoding="utf-8-sig"))
    wanted = ("cents", "price", "quantity", "geometry")
    functions = [node for node in original.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    if tuple(node.name for node in functions) != wanted:
        raise ValueError("Frozen engine helper extraction mismatch")
    engine = types.ModuleType("osc_optimizer.mr_structure.engine")
    engine.__dict__.update(Decimal=Decimal, ROUND_HALF_UP=ROUND_HALF_UP, math=math)
    sys.modules[engine.__name__] = engine
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(ROOT / ENGINE), "exec"), engine.__dict__)
    contract = load_module("osc_optimizer.mr_paper.contracts", ROOT / CONTRACTS)
    execute = load_module("osc_optimizer.mr_paper.execute", ROOT / CODE)
    return contract, execute


class ZeroFee:
    def charge(self, side, amount, day):
        return 0


class ProportionalFee:
    def charge(self, side, amount, day):
        return amount * Decimal("0.001")


def factor_checks(contract, execute):
    """Independent fixed arithmetic witnesses, never a replacement run_day."""
    day, previous, later = "20260828", "20260827", "20260831"
    old, new = "300001.SZ", "300002.SZ"
    results, observations = {}, {}

    def near(actual, expected):
        return math.isfinite(actual) and abs(actual - expected) < 1e-7

    def fb(o=5., h=5.2, low=4.8, c=5., factor=2.):
        return dict(open=o, high=h, low=low, close=c, factor=factor, tradable=True)

    def pos(symbol=old, entry_factor=1., entry=10., **overrides):
        values = dict(plan_id="factor:"+symbol, symbol=symbol, entry_day="20260826",
            entry_price=entry, quantity=300, remaining=300, leg1=200, stop=9., tp1=11.,
            tp2=12., last_mark=entry, entry_factor=entry_factor)
        values.update(overrides)
        return contract.PlanState(**values)

    def row(symbol):
        return contract.ParamRow(symbol=symbol, status="SELECTED", target_month="202608",
            effective_from="2026-08-03T09:00:00+08:00", effective_to="2026-10-01T09:00:00+08:00",
            generated_at="2026-07-31T18:00:00+08:00", published_at="2026-07-31T18:05:00+08:00",
            package_id="A", parameter_id="A_"+symbol, n=60, m=14, entry=.5, stop=1., a=0., b=1., h=5, u=0.)

    def setup(market=None, position=None, *, cash=97000., params=None, feature=None, fee=None):
        state = contract.AccountState(account_id="ex02_synthetic", cash=cash, initial_cash=100000.,
            last_processed_day=previous, equity=100000., positions={old: position or pos()})
        bars = {(day, old): market or fb()}
        ctx = execute.Context(calendar=[previous, day, later, "20260901", "20260902"],
            bar=lambda s,d: bars.get((d,s)), feature=feature or (lambda s,d: None),
            allowed=lambda s: True, params=params or {}, fee=fee or ZeroFee(), package_id="A")
        return state, ctx, bars

    def sales(events):
        return [e for e in events if e.get("kind") == "fill" and e.get("side") == "SELL"]

    def stable(state, events, expected=100000.):
        return old in state.positions and not sales(events) and near(state.equity, expected) \
            and state.positions[old].pending_stop is None and near(state.positions[old].last_mark, 10.)

    forward, fc, fbars = setup()
    original_bars = copy.deepcopy(fbars)
    fe = execute.run_day(forward, day, fc)
    results["ex02_factor_increase_no_false_loss_or_stop"] = stable(forward, fe)
    observations["factor_increase"] = dict(equity=forward.equity,
        mark=forward.positions[old].last_mark if old in forward.positions else None,
        pending=forward.positions[old].pending_stop if old in forward.positions else None, events=fe)

    inverse, ic, _ = setup(fb(20., 20.8, 19.2, 20., .5))
    ie = execute.run_day(inverse, day, ic)
    results["ex02_factor_decrease_no_false_profit_or_sale"] = stable(inverse, ie)
    nonone, nc, _ = setup(fb(factor=4.), pos(entry_factor=2.))
    ne = execute.run_day(nonone, day, nc)
    results["ex02_non_one_entry_factor"] = stable(nonone, ne) and nonone.positions[old].entry_factor == 2.
    unchanged, uc, _ = setup(fb(10.,10.4,9.6,10.,2.),pos(entry_factor=2.))
    ue = execute.run_day(unchanged, day, uc)
    results["ex02_unchanged_factor_control"] = stable(unchanged, ue)

    loss, lc, lb = setup(fb(5.,5.1,4.3,4.4))
    le = execute.run_day(loss, day, lc)
    marked = old in loss.positions and loss.positions[old].pending_stop == day and not sales(le)
    lb[(later,old)] = fb(4.3,4.4,4.1,4.2)
    lex = execute.run_day(loss,later,lc)
    results["ex02_real_loss_still_stops_next_open"] = marked and old not in loss.positions \
        and len(sales(lex)) == 1 and near(sales(lex)[0]["price"],8.59) and near(loss.cash,99577.)

    pending, pc, _ = setup(fb(4.5,4.8,4.4,4.6),pos(pending_stop=previous))
    pex = execute.run_day(pending,day,pc)
    results["ex02_pending_stop_normalized_open"] = old not in pending.positions and len(sales(pex)) == 1 \
        and near(sales(pex)[0]["price"],8.99) and near(pending.cash,99697.)

    partial, tc, tb = setup(fb(5.,5.6,4.9,5.5))
    te = execute.run_day(partial,day,tc)
    results["ex02_partial_tp1_normalized_basis"] = old in partial.positions and len(sales(te)) == 1 \
        and partial.positions[old].remaining == 100 and partial.positions[old].sold1 == 200 \
        and near(partial.cash,99196.) and near(partial.equity,100296.) \
        and near(sales(te)[0]["price"],10.98)
    tb[(later,old)] = fb(2.8,3.1,2.7,3.,4.)
    t2e = execute.run_day(partial,later,tc)
    results["ex02_remaining_tp2_after_factor_change"] = old not in partial.positions and len(sales(t2e)) == 1 \
        and sales(t2e)[0]["reason"] == "TP2" and sales(t2e)[0]["quantity"] == 100 \
        and near(sales(t2e)[0]["price"],11.98) and near(partial.cash,100394.)
    both, bc, _ = setup(fb(5.,6.1,4.9,6.))
    be = execute.run_day(both,day,bc)
    results["ex02_both_targets_use_normalized_high"] = old not in both.positions \
        and [e["reason"] for e in sales(be)] == ["TP1","TP2"] and near(both.cash,100394.)

    # Factors change twice. The multiplier remains relative to entry, never to the last mark.
    consecutive, cc, cb = setup()
    ce1 = execute.run_day(consecutive,day,cc)
    cb[(later,old)] = fb(2.5,2.6,2.4,2.5,4.)
    ce2 = execute.run_day(consecutive,later,cc)
    results["ex02_multiple_factor_changes_do_not_compound"] = stable(consecutive,ce1+ce2) \
        and consecutive.positions[old].entry_factor == 1.
    before = asdict(consecutive)
    replay = execute.run_day(consecutive,later,cc)
    results["ex02_adjusted_day_replay_is_idempotent"] = replay == [] and asdict(consecutive) == before
    results["ex02_input_bars_and_entry_basis_unchanged"] = fbars == original_bars \
        and old in forward.positions and forward.positions[old].entry_factor == 1.

    monthly, mc, mb = setup(fb(factor=4.),pos(entry_factor=2.),params={old:row(old)},
        feature=lambda s,d: dict(center=24.,mad=2.,repair=False))
    monthly.last_processed_day = "20260831"
    mb[("20260901",old)] = mb.pop((day,old))
    mx = execute.run_day(monthly,"20260901",mc)
    revisions = [e for e in mx if e.get("kind") == "revisions" and e.get("status") == "APPLIED"]
    results["ex02_month_revision_uses_entry_factor"] = old in monthly.positions and len(revisions) == 1 \
        and (monthly.positions[old].stop,monthly.positions[old].tp1,monthly.positions[old].tp2) == (9.,12.,13.) \
        and monthly.positions[old].revision == 1 and near(monthly.equity,100000.)
    observations["month_revision"] = mx
    blocked, bmc, bmb = setup(fb(factor=4.),pos(entry_factor=2.,pending_stop=previous),
        params={old:row(old)},feature=lambda s,d: dict(center=24.,mad=2.,repair=False))
    blocked.last_processed_day = "20260831"
    bmb[("20260901",old)] = bmb.pop((day,old))
    bmx = execute.run_day(blocked,"20260901",bmc)
    results["ex02_pending_stop_survives_month_revision"] = old not in blocked.positions \
        and any(e.get("kind") == "revisions" and e.get("status") == "SKIPPED_PENDING_STOP" for e in bmx) \
        and not any(e.get("kind") == "revisions" and e.get("status") == "APPLIED" for e in bmx) \
        and len(sales(bmx)) == 1 and near(sales(bmx)[0]["price"],9.99) and near(blocked.cash,99997.)

    mixed, dc, db = setup(cash=91000.)
    mixed.positions[new] = pos(new,entry_factor=2.,entry=20.,stop=18.,tp1=22.,tp2=24.)
    db[(day,new)] = fb(20.,20.8,19.2,20.,2.)
    de = execute.run_day(mixed,day,dc)
    results["ex02_each_position_has_independent_basis"] = len(mixed.positions) == 2 and not sales(de) \
        and near(mixed.equity,100000.) and near(mixed.positions[old].last_mark,10.) \
        and near(mixed.positions[new].last_mark,20.)

    fresh, ec, eb = setup(cash=100000.,params={new:row(new)})
    fresh.positions.clear()
    fresh.intents[new] = dict(execute_day=day,order_id="ex02:new",center=24.,mad=2.,factor=1.)
    eb[(day,new)] = fb(10.,10.4,9.6,10.,2.)
    ee = execute.run_day(fresh,day,ec)
    buys = [e for e in ee if e.get("kind") == "fill" and e.get("side") == "BUY"]
    results["ex02_new_entry_uses_raw_price_and_current_factor"] = len(buys) == 1 \
        and near(buys[0]["price"],10.) and new in fresh.positions \
        and near(fresh.positions[new].entry_price,10.) and fresh.positions[new].entry_factor == 2. \
        and near(fresh.equity,100000.)
    eb[(later,new)] = fb(5.,5.2,4.8,5.,4.)
    e2 = execute.run_day(fresh,later,ec)
    results["ex02_new_entry_survives_later_factor_change"] = new in fresh.positions \
        and not sales(e2) and near(fresh.positions[new].last_mark,10.) and near(fresh.equity,100000.)

    replacement, rc, rb = setup(position=pos(pending_stop=previous),cash=47003.,params={old:row(old)})
    replacement.intents[old] = dict(execute_day=day,order_id="ex02:replace",center=24.,mad=2.,factor=1.)
    rx = execute.run_day(replacement,day,rc)
    replacements = [e for e in rx if e.get("kind") == "fill"]
    results["ex02_same_symbol_open_exit_then_raw_reentry"] = old in replacement.positions \
        and len(replacements) == 2 and [e["side"] for e in replacements] == ["SELL","BUY"] \
        and [e["phase"] for e in replacements] == [1,2] \
        and near(replacements[0]["price"],9.99) and near(replacements[1]["price"],5.) \
        and replacement.positions[old].entry_factor == 2. and replacement.positions[old].entry_day == day \
        and near(replacement.positions[old].entry_price,5.) and near(replacement.positions[old].last_mark,5.) \
        and near(replacement.cash,0.) and near(replacement.equity,50000.)

    cached, cache_ctx, cache_bars = setup()
    calls = []
    def changing_bar(symbol, requested_day):
        calls.append((symbol,requested_day))
        return cache_bars[(day,old)] if len(calls) == 1 else fb(factor=4.)
    cache_ctx.bar = changing_bar
    cache_events = execute.run_day(cached,day,cache_ctx)
    results["ex02_one_bar_snapshot_per_symbol_per_day"] = calls == [(old,day)] and stable(cached,cache_events)

    charged, qc, _ = setup(fb(4.5,4.8,4.4,4.6),pos(pending_stop=previous),fee=ProportionalFee())
    qe = execute.run_day(charged,day,qc)
    results["ex02_fees_cash_and_units_share_one_basis"] = len(sales(qe)) == 1 \
        and near(sales(qe)[0]["price"],8.99) and sales(qe)[0]["quantity"] == 300 \
        and near(sales(qe)[0]["fee"],2.70) and near(sales(qe)[0]["cash_delta"],2694.30) \
        and near(charged.cash,99694.30)

    # Each rejection is observed on a fresh day with state and market snapshots.
    # repr preserves NaN/inf evidence as strings and supports strict JSON receipts.
    bad_values = (None,"2",True,False,0.,-1.,float("nan"),float("inf"),float("-inf"),"MISSING")
    invalid_observations = []

    def rejects_atomically(state, ctx, bars, label):
        state_before, bars_before = repr(asdict(state)), repr(bars)
        error = None
        try:
            execute.run_day(state,day,ctx)
        except Exception as exc:
            error = exc
        passed = isinstance(error,contract.ContractError) and repr(asdict(state)) == state_before and repr(bars) == bars_before
        invalid_observations.append(dict(case=label,passed=passed,
            error=type(error).__name__ if error is not None else None,
            state_unchanged=repr(asdict(state)) == state_before, bars_unchanged=repr(bars) == bars_before))
        return passed

    outcomes = []
    for value in bad_values:
        state, ctx, bars = setup()
        if value == "MISSING":
            bars[(day,old)].pop("factor")
        else:
            bars[(day,old)]["factor"] = value
        outcomes.append(rejects_atomically(state,ctx,bars,"current:"+repr(value)))
    results["ex02_invalid_current_factor_rejected_atomically"] = all(outcomes)
    outcomes = []
    for value in bad_values[:-1]:
        state, ctx, bars = setup(position=pos(entry_factor=value))
        outcomes.append(rejects_atomically(state,ctx,bars,"entry:"+repr(value)))
    state, ctx, bars = setup(position=pos(entry_factor=0.))
    bars.clear()
    outcomes.append(rejects_atomically(state,ctx,bars,"entry:invalid with missing bar"))
    results["ex02_invalid_entry_factor_rejected_atomically"] = all(outcomes)

    state, ctx, bars = setup(fb(10.,13.,9.5,10.,1.))
    state.positions[new] = pos(new)
    bars[(day,new)] = fb(factor=0.)
    results["ex02_all_factors_preflight_before_any_position_mutation"] = rejects_atomically(state,ctx,bars,"later position invalid after earlier TP")
    state, ctx, bars = setup(fb(10.,10.4,9.6,10.,1.),params={old:row(old),new:row(new)},
        feature=lambda s,d: dict(center=12.,mad=1.,repair=False))
    state.last_processed_day = "20260731"
    state.positions[new] = pos(new)
    bars[(day,new)] = fb(factor=0.)
    results["ex02_invalid_factor_cannot_partially_apply_month_revision"] = rejects_atomically(state,ctx,bars,"monthly revision before later invalid factor")
    outcomes = []
    for kind in ("entry_intent","signal"):
        state, ctx, bars = setup(fb(10.,13.,9.5,10.,1.),params={new:row(new)},
            feature=lambda s,d: dict(center=12.,mad=1.,repair=True))
        bars[(day,new)] = fb(10.,10.4,9.6,10.,0.)
        if kind == "entry_intent":
            state.intents[new] = dict(execute_day=day,order_id="badfactor",center=12.,mad=1.,factor=1.)
        outcomes.append(rejects_atomically(state,ctx,bars,kind+":invalid current factor"))
    results["ex02_entry_and_signal_factor_preflight"] = all(outcomes)
    outcomes = []
    for factor, entry_factor, value, label in ((1e308,1e-308,5.,"ratio overflow"),
            (1e-308,1e308,5.,"ratio underflow"),(2.,1.,1e308,"scaled OHLC overflow")):
        state, ctx, bars = setup(fb(value,value,value,value,factor),pos(entry_factor=entry_factor))
        outcomes.append(rejects_atomically(state,ctx,bars,label))
    results["ex02_nonfinite_or_zero_scaled_prices_rejected_atomically"] = all(outcomes)
    observations["invalid_cases"] = invalid_observations
    observations["units"] = "Fixed entry-basis normalized units; not actual corporate-action shares, dividends or raw executions"
    return results, observations


def main():
    if len(sys.argv) != 4 or sys.argv[1] != COMMAND:
        return 2
    code_hash = hashlib.sha256((ROOT / CODE).read_bytes()).hexdigest()
    if sys.argv[2] != code_hash:
        return 2
    output = Path(sys.argv[3])
    output.mkdir(parents=True, exist_ok=True)
    contract, execute = captured_modules()
    day, previous, later = "20260828", "20260827", "20260831"
    old, new = "300001.SZ", "300002.SZ"

    def row(symbol):
        return contract.ParamRow(symbol=symbol, status="SELECTED", target_month="202608",
            effective_from="2026-08-03T09:00:00+08:00", effective_to="2026-09-01T09:00:00+08:00",
            generated_at="2026-07-31T18:00:00+08:00", published_at="2026-07-31T18:05:00+08:00",
            package_id="A", parameter_id="A_" + symbol, n=60, m=14, entry=.5, stop=1., a=0., b=1., h=5, u=0.)

    def bar(o=8., h=12., low=7.5, c=8., tradable=True):
        return dict(open=o, high=h, low=low, close=c, factor=1., tradable=tradable)

    def position(entry_day="20260826", pending=None):
        return contract.PlanState(plan_id="old", symbol=old, entry_day=entry_day, entry_price=8.,
            quantity=6000, remaining=6000, leg1=3000, stop=7., tp1=10., tp2=11.,
            last_mark=8., pending_stop=pending)

    def scenario(cash=0., high=12., pending=None, entry_day="20260826", new_intent=True, old_bar=True):
        state = contract.AccountState(account_id="ex01_synthetic", cash=cash, initial_cash=cash+48000.,
            last_processed_day=previous, positions={old: position(entry_day, pending)})
        if new_intent:
            state.intents[new] = dict(execute_day=day, order_id="new:B", center=12., mad=1., factor=1.)
        bars = {(day, new): bar(10., 14., 9.8, 10.)}
        if old_bar:
            bars[(day, old)] = bar(h=high)
        ctx = execute.Context(calendar=[previous, day, later], bar=lambda s,d: bars.get((d,s)),
            feature=lambda s,d: None, allowed=lambda s: s == new, params={new:row(new)},
            fee=ZeroFee(), package_id="A")
        events = execute.run_day(state, day, ctx)
        return state, events, ctx, bars

    def buys(events):
        return [e for e in events if e.get("kind") == "fill" and e.get("side") == "BUY"]

    def sales(events):
        return [e for e in events if e.get("kind") == "fill" and e.get("side") == "SELL"]

    def rejected(events):
        return any(e.get("status") == "REJECTED" and e.get("reason") == "CASH_INSUFFICIENT" for e in events)

    high, he, _, _ = scenario()
    low, le, _, _ = scenario(high=9.)
    partial, pe, _, _ = scenario(cash=25000., high=10.5)
    normal, ne, _, _ = scenario(cash=50000.)
    stopped, se, _, _ = scenario(cash=3000., pending=previous)
    one, oe, _, _ = scenario(high=10.5, new_intent=False)
    both, be, _, _ = scenario(new_intent=False)
    same, te, _, _ = scenario(entry_day=day, new_intent=False)
    missing, me, _, _ = scenario(new_intent=False, old_bar=False)
    replay, re, rctx, _ = scenario(cash=50000.)
    before = asdict(replay)
    repeated = execute.run_day(replay, day, rctx)

    # The stop is observed at today's close and may only sell on the next day.
    delayed, de, dctx, dbars = scenario(high=9., new_intent=False)
    dbars[(day,old)]["close"] = 6.
    delayed.last_processed_day = previous
    de = execute.run_day(delayed, day, dctx)
    marked = delayed.positions[old].pending_stop == day and not sales(de)
    dbars[(later,old)] = bar(6., 6.5, 5.8, 6.)
    next_events = execute.run_day(delayed, later, dctx)

    original_results = {
        "normal_cash_entry": len(buys(ne)) == 1 and buys(ne)[0]["quantity"] == 5000 and new in normal.positions,
        "pending_stop_open_proceeds": len(buys(se)) == 1 and any(e.get("reason") == "CLOSE_STOP_NEXT_OPEN" for e in sales(se)),
        "old_position_tp1_only": len(sales(oe)) == 1 and one.positions[old].remaining == 3000 and one.positions[old].sold1 == 3000,
        "old_position_both_targets": len(sales(be)) == 2 and old not in both.positions,
        "same_day_t1_no_sale": not sales(te) and same.positions[old].remaining == 6000,
        "close_stop_next_open": marked and old not in delayed.positions and len(sales(next_events)) == 1 and sales(next_events)[0]["reason"] == "CLOSE_STOP_NEXT_OPEN",
        "same_day_replay_no_duplicate": repeated == [] and before == asdict(replay),
        "missing_bar_preserves_position": old in missing.positions and missing.positions[old].remaining == 6000 and not sales(me),
        "cash_and_shares_conserved": abs(normal.cash - (50000. + sum(e["cash_delta"] for e in ne if e.get("kind") == "fill"))) < 1e-8 and abs(normal.equity-normal.cash-sum(p.remaining*p.last_mark for p in normal.positions.values())) < 1e-8,
    }
    buy_indices = [i for i,e in enumerate(ne) if e.get("kind") == "fill" and e.get("side") == "BUY"]
    intraday_indices = [i for i,e in enumerate(ne) if e.get("kind") == "fill" and e.get("reason") in {"TP1","TP2"}]
    open_phases = [ne[i].get("phase") for i in buy_indices]
    intraday_phases = [ne[i].get("phase") for i in intraday_indices]
    oracle_results = {
        "ex01_high_cannot_fund_open": new not in high.positions and not buys(he) and rejected(he),
        "ex01_low_cannot_fund_open": new not in low.positions and not buys(le) and rejected(le),
        "ex01_high_low_open_invariant": [(e["symbol"],e["quantity"]) for e in buys(he)] == [(e["symbol"],e["quantity"]) for e in buys(le)],
        "ex01_partial_intraday_proceeds_cannot_fund_open": new not in partial.positions and not buys(pe) and rejected(pe),
        "entry_precedes_intraday_sale": bool(buy_indices and intraday_indices) and max(buy_indices) < min(intraday_indices),
        "phase_order_matches_causality": bool(open_phases and intraday_phases)
            and all(type(value) is int for value in open_phases+intraday_phases)
            and max(open_phases) < min(intraday_phases),
    }
    original_results.update(oracle_results)
    originals = [dict(name=name,passed=bool(original_results[name])) for name in EX01_BASE+EX01_CAUSAL]
    ex02_results, ex02_observations = factor_checks(contract, execute)
    oracles = [dict(name=name,passed=bool(passed)) for name,passed in ex02_results.items()]
    failures = sum(not item["passed"] for item in originals+oracles)
    result = dict(schema=SCHEMA, command_id=COMMAND, code_hash=code_hash, checks=len(originals+oracles),
        failed=failures, success=failures == 0, original_tests=originals, oracle_checks=oracles,
        scope="EX02 entry-factor normalized accounting units and accepted EX01 causality; exact four original helper ASTs; no raw market data, corporate-action shares/dividends or research backtest",
        observations=dict(ex02=ex02_observations,high_case=he,low_case=le,partial_case=pe,normal_case=ne,open_stop_case=se))
    for item in originals+oracles:
        print(item["name"] + (" PASS" if item["passed"] else " FAILED"),file=sys.stderr)
    (output/"pilot_result.json").write_text(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=True,sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
