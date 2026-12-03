"""Fixed EX01 synthetic invariant checks; no market data or research entry point."""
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
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CODE = "osc_optimizer/src/osc_optimizer/mr_paper/execute.py"
CONTRACTS = "osc_optimizer/src/osc_optimizer/mr_paper/contracts.py"
ENGINE = "osc_optimizer/src/osc_optimizer/mr_structure/engine.py"
COMMAND = "mr_ex01_checks_v1"
SCHEMA = "phoenix_mr_ex01_checks_v1"
ORIGINAL = (
    "normal_cash_entry", "pending_stop_open_proceeds", "old_position_tp1_only",
    "old_position_both_targets", "same_day_t1_no_sale", "close_stop_next_open",
    "same_day_replay_no_duplicate", "missing_bar_preserves_position", "cash_and_shares_conserved",
)
ORACLES = (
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

    def bar(o=8., h=12., l=7.5, c=8., tradable=True):
        return dict(open=o, high=h, low=l, close=c, factor=1., tradable=tradable)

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
    originals = [dict(name=name,passed=bool(original_results[name])) for name in ORIGINAL]
    oracles = [dict(name=name,passed=bool(oracle_results[name])) for name in ORACLES]
    failures = sum(not item["passed"] for item in originals+oracles)
    result = dict(schema=SCHEMA, command_id=COMMAND, code_hash=code_hash, checks=len(originals+oracles),
        failed=failures, success=failures == 0, original_tests=originals, oracle_checks=oracles,
        scope="EX01 synthetic execution invariants; exact four original helper ASTs; no research/data access; EX02/EX03 excluded",
        observations=dict(high_case=he,low_case=le,partial_case=pe,normal_case=ne,open_stop_case=se))
    for item in originals+oracles:
        print(item["name"] + (" PASS" if item["passed"] else " FAILED"),file=sys.stderr)
    (output/"pilot_result.json").write_text(json.dumps(result,ensure_ascii=True,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=True,sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
