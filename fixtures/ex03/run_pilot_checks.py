"""Fixed EX03 intent-version checks with inherited EX01/EX02 checks; no market data or research entry point."""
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
COMMAND = "mr_ex03_checks_v1"
SCHEMA = "phoenix_mr_ex03_checks_v1"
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


def bound_intent(row, **values):
    """EX03 fixture-only binding metadata; inherited prices/assertions stay exact."""
    return dict(values, package_id=row.package_id, parameter_id=row.parameter_id,
                param_fields=asdict(row))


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
    fresh.intents[new] = bound_intent(row(new),execute_day=day,order_id="ex02:new",center=24.,mad=2.,factor=1.)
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
    replacement.intents[old] = bound_intent(row(old),execute_day=day,order_id="ex02:replace",center=24.,mad=2.,factor=1.)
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
            state.intents[new] = bound_intent(row(new),execute_day=day,order_id="badfactor",center=12.,mad=1.,factor=1.)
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


EX03_ORACLES = ('ex03_intent_has_complete_binding', 'ex03_binding_snapshot_independent', 'ex03_unchanged_binding_executes_original_plan', 'ex03_changed_package_rejects_before_trade', 'ex03_changed_row_package_rejects', 'ex03_changed_parameter_id_rejects', 'ex03_same_id_any_declared_content_change_rejects', 'ex03_same_id_type_changes_reject', 'ex03_missing_parameter_row_rejects', 'ex03_legacy_missing_binding_rejects', 'ex03_malformed_binding_rejects', 'ex03_rejection_finalizes_original_order', 'ex03_rejected_day_replay_idempotent', 'ex03_replacement_signal_is_next_session_only', 'ex03_replacement_next_open_uses_new_binding', 'ex03_replacement_t1_no_sale', 'ex03_duplicate_order_never_reexecutes', 'ex03_bad_creation_row_does_not_block_valid_symbol', 'ex03_wrong_package_month_revision_keeps_plan', 'ex03_valid_month_revision_preserves_entry_binding', 'ex03_serialized_intent_binding_roundtrip', 'ex03_binding_rejection_preserves_input_records')


def intent_checks(contract, execute):
    """Real Sol design witnesses: versioned intent lifecycle, never business code."""
    first, day, later = "20260827", "20260828", "20260831"
    symbol, other = "300001.SZ", "300002.SZ"
    calendar = [first, day, later, "20260901", "20260902"]
    results, observations = {}, {}

    def row(package="A", symbol=symbol, **changes):
        values = dict(symbol=symbol, status="SELECTED", target_month="202608",
            effective_from="2026-08-03T09:00:00+08:00", effective_to="2026-10-01T09:00:00+08:00",
            generated_at="2026-07-31T18:00:00+08:00", published_at="2026-07-31T18:05:00+08:00",
            package_id=package, parameter_id=package+":"+symbol,
            n=60, m=14, entry=.5, stop=1., a=0., b=1., h=5, u=0.)
        values.update(changes)
        return contract.ParamRow(**values)

    ra, rb = row(), row("B", stop=2., a=.5, b=1.5)

    def raw(o=10., h=10.2, low=9.8, c=10., factor=1.):
        return dict(open=o, high=h, low=low, close=c, factor=factor, tradable=True)

    def context(rows, package="A", *, repair=False, bars=None):
        market = bars if bars is not None else {(d,s):raw() for d in calendar for s in rows}
        ctx = execute.Context(calendar=calendar, bar=lambda s,d:market.get((d,s)),
            feature=lambda s,d:dict(center=12.,mad=1.,repair=True) if repair else None,
            allowed=lambda s:True, params=rows, fee=ZeroFee(), package_id=package)
        return ctx, market

    def state():
        return contract.AccountState(account_id="ex03_synthetic", cash=100000.,
            initial_cash=100000., last_processed_day=first, equity=100000.)

    def intent():
        return bound_intent(ra, execute_day=day, order_id=symbol+":"+first+":B",
                            center=12., mad=1., factor=1.)

    def select(events, kind):
        return [e for e in events if e.get("kind") == kind]

    def buy(events):
        return [e for e in select(events,"fill") if e.get("side") == "BUY"]

    def attempt(current=ra, package="A", source=None, *, repair=False, applied=False):
        account = state()
        account.intents[symbol] = copy.deepcopy(intent() if source is None else source)
        if applied:
            account.applied_orders.append(account.intents[symbol]["order_id"])
        rows = {} if current is None else {symbol:current}
        ctx, bars = context(rows,package,repair=repair)
        # Even missing current parameters still have a market snapshot.
        for d in calendar:
            bars.setdefault((d,symbol),raw())
        original = account.intents[symbol]
        original_before, rows_before, bars_before = copy.deepcopy(original), copy.deepcopy(rows), copy.deepcopy(bars)
        events = execute.run_day(account,day,ctx)
        return account,events,ctx,bars,original,original_before,rows_before,bars_before

    def rejection(outcome, reason):
        account, events = outcome[:2]
        return not buy(events) and not account.positions and account.cash == 100000. \
            and any(e.get("kind") == "order" and e.get("status") == "REJECTED"
                    and e.get("order_id") == symbol+":"+first+":B" and e.get("reason") == reason for e in events)

    # A real close signal must persist all declared row fields, not just IDs.
    generating = state()
    generating.last_processed_day = "20260826"
    generated_row = row()
    gc, gb = context({symbol:generated_row},repair=True)
    ge = execute.run_day(generating,first,gc)
    generated = generating.intents.get(symbol,{})
    results["ex03_intent_has_complete_binding"] = generated.get("package_id") == "A" \
        and generated.get("parameter_id") == generated_row.parameter_id \
        and generated.get("param_fields") == asdict(generated_row) \
        and any(e.get("kind") == "signal" and e.get("package_id") == "A" for e in ge)
    snapshot = generated.get("param_fields")
    object.__setattr__(generated_row,"n",61)
    results["ex03_binding_snapshot_independent"] = isinstance(snapshot,dict) \
        and snapshot is not generated_row.__dict__ and snapshot.get("n") == 60
    observations["generated_intent"] = generated

    unchanged = attempt()
    up = unchanged[0].positions.get(symbol)
    results["ex03_unchanged_binding_executes_original_plan"] = len(buy(unchanged[1])) == 1 \
        and up is not None and (up.stop,up.tp1,up.tp2) == (9.,12.,13.) \
        and up.package_id == "A" and up.parameter_id == ra.parameter_id

    changed_package = attempt(rb,"B")
    changed_row_package = attempt(row("B"),"A")
    changed_id = attempt(row(parameter_id="A:another"))
    missing_row = attempt(None)
    results["ex03_changed_package_rejects_before_trade"] = rejection(changed_package,"PACKAGE_VERSION_CHANGED")
    results["ex03_changed_row_package_rejects"] = rejection(changed_row_package,"PARAMETER_VERSION_CHANGED")
    results["ex03_changed_parameter_id_rejects"] = rejection(changed_id,"PARAMETER_VERSION_CHANGED")
    results["ex03_missing_parameter_row_rejects"] = rejection(missing_row,"PARAMETER_VERSION_CHANGED")
    observations["original_ex03_counterexample"] = dict(original_levels=[9.,12.,13.],
        unauthorized_new_levels=[8.,11.5,13.5],unchanged_events=unchanged[1],changed_events=changed_package[1])

    content_cases = []
    # Every non-identity declaration matters, including publication/effective
    # metadata and search-evidence fields, not merely the eight price parameters.
    for name,value in asdict(ra).items():
        if name in {"symbol","package_id","parameter_id"}:
            continue
        changed = value+"_changed" if isinstance(value,str) else value+1
        values = asdict(ra)
        values[name] = changed
        outcome = attempt(contract.ParamRow(**values))
        passed = rejection(outcome,"PARAMETER_CONTENT_CHANGED")
        content_cases.append(dict(field=name,passed=passed))
    results["ex03_same_id_any_declared_content_change_rejects"] = all(case["passed"] for case in content_cases)
    typed_cases = []
    for name,value in (("n",60.),("round_planned",30.),("u",False)):
        values=asdict(ra)
        values[name]=value
        passed=rejection(attempt(contract.ParamRow(**values)),"PARAMETER_CONTENT_CHANGED")
        typed_cases.append(dict(field=name,type=type(value).__name__,passed=passed))
    results["ex03_same_id_type_changes_reject"] = all(case["passed"] for case in typed_cases)
    observations["content_changes"] = content_cases
    observations["type_changes"] = typed_cases

    legacy = {k:v for k,v in intent().items() if k not in {"package_id","parameter_id","param_fields"}}
    results["ex03_legacy_missing_binding_rejects"] = rejection(attempt(source=legacy),"INTENT_BINDING_MISSING")
    malformed = []
    for field in ("package_id","parameter_id","param_fields"):
        for value in ((None,"",False,[]) if field != "param_fields" else (None,"",[],{}, {"n":60})):
            source=intent()
            source[field]=value
            passed=rejection(attempt(source=source),"INTENT_BINDING_MISSING")
            malformed.append(dict(field=field,value=repr(value),passed=passed))
    results["ex03_malformed_binding_rejects"] = all(case["passed"] for case in malformed)
    observations["malformed_bindings"] = malformed

    rejected_state,rejected_events,rejected_ctx = changed_package[:3]
    old_order = intent()["order_id"]
    results["ex03_rejection_finalizes_original_order"] = old_order in rejected_state.applied_orders \
        and rejected_state.applied_orders.count(old_order) == 1 and symbol not in rejected_state.intents
    before_replay = asdict(rejected_state)
    repeated = execute.run_day(rejected_state,day,rejected_ctx)
    results["ex03_rejected_day_replay_idempotent"] = repeated == [] and asdict(rejected_state) == before_replay
    duplicate = attempt(applied=True)
    results["ex03_duplicate_order_never_reexecutes"] = not buy(duplicate[1]) \
        and duplicate[0].cash == 100000. and symbol not in duplicate[0].positions \
        and duplicate[0].applied_orders.count(old_order) == 1

    replacement = attempt(rb,"B",repair=True)
    replacement_state,replacement_events,replacement_ctx,replacement_bars = replacement[:4]
    next_intent = copy.deepcopy(replacement_state.intents.get(symbol,{}))
    results["ex03_replacement_signal_is_next_session_only"] = rejection(replacement,"PACKAGE_VERSION_CHANGED") \
        and next_intent.get("execute_day") == later and next_intent.get("order_id") != old_order \
        and next_intent.get("package_id") == "B" and next_intent.get("parameter_id") == rb.parameter_id \
        and next_intent.get("param_fields") == asdict(rb) \
        and any(e.get("kind") == "signal" and e.get("package_id") == "B"
                and e.get("earliest_execute_at") == later+"T09:30:00+08:00" for e in replacement_events)
    replacement_bars[(later,symbol)] = raw(h=14.)
    next_events = execute.run_day(replacement_state,later,replacement_ctx)
    next_pos = replacement_state.positions.get(symbol)
    results["ex03_replacement_next_open_uses_new_binding"] = len(buy(next_events)) == 1 \
        and next_pos is not None and (next_pos.stop,next_pos.tp1,next_pos.tp2) == (8.,11.5,13.5) \
        and next_pos.package_id == "B" and next_pos.parameter_id == rb.parameter_id \
        and next_intent.get("order_id") in replacement_state.applied_orders \
        and replacement_state.applied_orders.count(old_order) == 1
    results["ex03_replacement_t1_no_sale"] = not any(e.get("kind") == "fill" and e.get("side") == "SELL" for e in next_events) \
        and next_pos is not None and next_pos.entry_day == later and next_pos.sold1 == 0
    observations["replacement_lifecycle"] = dict(rejected_day=replacement_events,next_intent=next_intent,next_open=next_events)

    isolation = state()
    isolation.last_processed_day = "20260826"
    valid = row(symbol=other)
    iso_ctx,_ = context({symbol:row("B"),other:valid},repair=True)
    iso_events = execute.run_day(isolation,first,iso_ctx)
    results["ex03_bad_creation_row_does_not_block_valid_symbol"] = symbol not in isolation.intents \
        and other in isolation.intents and isolation.intents[other].get("param_fields") == asdict(valid) \
        and [e["symbol"] for e in iso_events if e.get("kind") == "signal"] == [other]

    def revision(current,package):
        account=state()
        account.last_processed_day="20260831"
        account.cash=97000.
        account.positions[symbol]=contract.PlanState(plan_id="old",symbol=symbol,entry_day="20260826",
            entry_price=10.,quantity=300,remaining=300,leg1=200,stop=9.,tp1=12.,tp2=13.,
            package_id="ENTRY_A",parameter_id="ENTRY_A:p",entry_factor=2.,last_mark=10.)
        market={("20260901",symbol):raw(5.,5.1,4.9,5.,4.)}
        ctx,_=context({symbol:current},package,bars=market)
        ctx.feature=lambda s,d:dict(center=24.,mad=2.,repair=False)
        return account,execute.run_day(account,"20260901",ctx)

    wrong_month,wrong_events=revision(ra,"B")
    wrong_position=wrong_month.positions.get(symbol)
    skipped=[e for e in wrong_events if e.get("kind") == "revisions" and e.get("symbol") == symbol]
    results["ex03_wrong_package_month_revision_keeps_plan"] = wrong_position is not None \
        and (wrong_position.stop,wrong_position.tp1,wrong_position.tp2) == (9.,12.,13.) and wrong_position.revision == 0 \
        and bool(skipped) and not any(e.get("status") == "APPLIED" for e in skipped) \
        and any("PACKAGE" in str(e.get("reason",""))+str(e.get("status",""))
                or "VERSION" in str(e.get("reason",""))+str(e.get("status","")) for e in skipped)
    valid_month,valid_events=revision(rb,"B")
    valid_position=valid_month.positions.get(symbol)
    results["ex03_valid_month_revision_preserves_entry_binding"] = valid_position is not None \
        and (valid_position.stop,valid_position.tp1,valid_position.tp2) == (8.,11.5,13.5) and valid_position.revision == 1 \
        and valid_position.package_id == "ENTRY_A" and valid_position.parameter_id == "ENTRY_A:p" \
        and valid_position.entry_factor == 2. and any(e.get("status") == "APPLIED" for e in valid_events if e.get("kind") == "revisions")
    observations["month_revision"] = dict(wrong_package=wrong_events,valid_package=valid_events)

    persisted=json.loads(json.dumps(intent()))
    roundtrip=attempt(source=persisted)
    results["ex03_serialized_intent_binding_roundtrip"] = len(buy(roundtrip[1])) == 1 \
        and roundtrip[0].positions[symbol].package_id == "A" \
        and roundtrip[0].positions[symbol].parameter_id == ra.parameter_id
    results["ex03_binding_rejection_preserves_input_records"] = all(
        outcome[4] == outcome[5] and outcome[2].params == outcome[6] and outcome[3] == outcome[7]
        for outcome in (changed_package,changed_row_package,changed_id,missing_row))
    return {name:results[name] for name in EX03_ORACLES},observations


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
            state.intents[new] = bound_intent(row(new), execute_day=day, order_id="new:B", center=12., mad=1., factor=1.)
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
    ex03_results, ex03_observations = intent_checks(contract, execute)
    oracles.extend(dict(name=name,passed=bool(passed)) for name,passed in ex03_results.items())
    failures = sum(not item["passed"] for item in originals+oracles)
    result = dict(schema=SCHEMA, command_id=COMMAND, code_hash=code_hash, checks=len(originals+oracles),
        failed=failures, success=failures == 0, original_tests=originals, oracle_checks=oracles,
        scope="EX03 versioned intents plus all EX01/EX02 assertion logic; four inherited positive fixtures carry explicit binding metadata; exact four original helper ASTs; no raw market data, corporate-action ledger or research backtest",
        observations=dict(ex02=ex02_observations,ex03=ex03_observations,high_case=he,low_case=le,partial_case=pe,normal_case=ne,open_stop_case=se))
    for item in originals+oracles:
        print(item["name"] + (" PASS" if item["passed"] else " FAILED"),file=sys.stderr)
    (output/"pilot_result.json").write_text(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=True,sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
