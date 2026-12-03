"""9950 Multi-Core WFO Acceleration Benchmark & Bit-Exact Parity Verifier.

Benchmarks the DeepInfer-inspired Numba `@njit(nogil=True, fastmath=False)` fused kernel,
16-core deterministic parallel sweep, and 2-stage speculative precision funnel directly on
Phoenix's real 120-stock WFO universe (read-only) while verifying:
  1. Max absolute floating-point difference vs Python reference <= 1e-12
  2. 1-core vs 16-core SHA-256 surface digest 100% BIT-IDENTICAL
  3. 2-stage speculative funnel speedup & top-plateau recall vs exhaustive sweep
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.walk_forward_verifier import (
    _fast_stock_window_score,
    _precompute_wfo_features,
    _resolve_train_start_index,
    load_wfo_dataset,
)
from collaboration.wfo_fast_kernel import (
    NUMBA_AVAILABLE,
    NUMBA_VERSION,
    fused_stock_window_score_nb,
    parallel_stock_grid_sweep_9950,
    two_stage_funnel_sweep,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stocks", type=int, default=60, help="Number of stocks from WFO universe (default 60)")
    parser.add_argument("--workers", type=int, default=16, help="Parallel worker threads on 9950 (default 16)")
    parser.add_argument("--json", action="store_true", help="Print JSON output only")
    args = parser.parse_args(argv)

    ds, src = load_wfo_dataset(None)
    feats = _precompute_wfo_features(ds, truncate_before=None)
    cal = feats["calendar"]
    cut_day = cal[min(len(cal) - 1, 900)]
    syms = [s for s in sorted(feats["syms"].keys()) if cut_day in feats["syms"][s]["idx"]][: args.stocks]

    cycles = (10, 20, 40, 60, 90)
    th_grid = (0.45, 0.55, 0.65, 0.75, 0.85, 0.95, 1.05, 1.15, 1.25)
    tr_grid = (0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20)
    grid = [(cw, th, tr) for cw in cycles for th in th_grid for tr in tr_grid]  # 5 * 9 * 8 = 360 combos!
    weights = (0.38, 0.28, 0.13, 0.21)

    stock_slices = {}
    for sym in syms:
        sf = feats["syms"][sym]
        si = sf["idx"][cut_day]
        per_c = {}
        for cw in cycles:
            start_i = _resolve_train_start_index(sf, si, 480, cw, None)
            if si - start_i < 45:
                continue
            cyc = sf["by_cycle"][cw]
            comp = (
                weights[0] * cyc["i_mom"][start_i : si + 1]
                + weights[1] * cyc["i_ma"][start_i : si + 1]
                + weights[2] * cyc["i_vwap"][start_i : si + 1]
                + weights[3] * sf["i_quiet"][start_i : si + 1]
            )
            per_c[cw] = (comp, sf["ac"][start_i : si + 1], cyc["ma_s"][start_i : si + 1])
        stock_slices[sym] = per_c

    # 1) Warm up Numba JIT compilation (excluded from steady-state timing)
    first_sym = syms[0]
    first_sl = stock_slices[first_sym][20]
    _ = fused_stock_window_score_nb(first_sl[0], first_sl[1], first_sl[2], 0.85, 0.14, style="trend", opt_objective="sharpe")
    _ = parallel_stock_grid_sweep_9950({first_sym: stock_slices[first_sym]}, grid[:10], max_workers=1)
    _ = two_stage_funnel_sweep({first_sym: stock_slices[first_sym]}, grid[:20], max_workers=1)

    # 2) Parity check + Python reference baseline on first 10 stocks x full 360 grid (3,600 evals), extrapolated cleanly
    sample_syms = syms[:10]
    max_abs_diff = 0.0
    trade_mismatches = 0
    t_py0 = time.monotonic()
    for sym in sample_syms:
        sf = feats["syms"][sym]
        si = sf["idx"][cut_day]
        for cw, th, tr in grid:
            sl = stock_slices[sym].get(cw)
            if sl is None:
                continue
            sc_py, tr_py = _fast_stock_window_score(
                sf, si, 480, cw, th, tr, weights, "trend", opt_objective="sharpe", precomputed_slice=sl, use_numba=False
            )
            sc_nb, tr_nb = fused_stock_window_score_nb(sl[0], sl[1], sl[2], th, tr, style="trend", opt_objective="sharpe")
            diff = abs(sc_py - sc_nb)
            if diff > max_abs_diff:
                max_abs_diff = diff
            if tr_py != tr_nb:
                trade_mismatches += 1
    py_sample_ms = (time.monotonic() - t_py0) * 1000.0
    # Subtract Numba time inside loop (negligible) & scale to full stock count for apples-to-apples comparison
    t_nb_sample0 = time.monotonic()
    for sym in sample_syms:
        for cw, th, tr in grid:
            sl = stock_slices[sym].get(cw)
            if sl is not None:
                fused_stock_window_score_nb(sl[0], sl[1], sl[2], th, tr, style="trend", opt_objective="sharpe")
    nb_sample_ms = (time.monotonic() - t_nb_sample0) * 1000.0
    pure_py_sample_ms = max(0.1, py_sample_ms - nb_sample_ms)
    est_py_full_ms = pure_py_sample_ms * (len(syms) / max(1, len(sample_syms)))

    # 3) Exhaustive 1-core vs N-core Numba sweep on full 60 stocks x 360 grid = 21,600 evals
    res_1c = parallel_stock_grid_sweep_9950(stock_slices, grid, style="trend", opt_objective="sharpe", max_workers=1)
    res_nc = parallel_stock_grid_sweep_9950(stock_slices, grid, style="trend", opt_objective="sharpe", max_workers=args.workers)

    # 4) Speculative 2-stage funnel sweep on full 60 stocks x 360 grid
    res_funnel = two_stage_funnel_sweep(stock_slices, grid, style="trend", opt_objective="sharpe", keep_ratio=0.25, max_workers=args.workers)

    report = {
        "dataset": src,
        "stocks": len(syms),
        "grid_size": len(grid),
        "total_stock_param_evals": len(syms) * len(grid),
        "numba_available": NUMBA_AVAILABLE,
        "numba_version": NUMBA_VERSION,
        "parity": {
            "sample_evals": len(sample_syms) * len(grid),
            "max_abs_score_diff": max_abs_diff,
            "trade_count_mismatches": trade_mismatches,
            "bit_exact_1c_vs_nc": res_1c["surface_sha256"] == res_nc["surface_sha256"],
            "sha256_1c": res_1c["surface_sha256"][:16],
            "sha256_nc": res_nc["surface_sha256"][:16],
            "funnel_matches_exhaustive_best": res_funnel["best_cfg"] == res_nc["best_cfg"],
        },
        "timings_ms": {
            "python_reference_est_full": round(est_py_full_ms, 2),
            "numba_1core_exhaustive": res_1c["elapsed_ms"],
            "numba_multicore_exhaustive": res_nc["elapsed_ms"],
            "numba_multicore_2stage_funnel": res_funnel["elapsed_ms"],
        },
        "speedup_vs_python": {
            "numba_1core_x": round(est_py_full_ms / max(0.01, res_1c["elapsed_ms"]), 1),
            "numba_multicore_x": round(est_py_full_ms / max(0.01, res_nc["elapsed_ms"]), 1),
            "numba_2stage_funnel_x": round(est_py_full_ms / max(0.01, res_funnel["elapsed_ms"]), 1),
        },
        "funnel_stats": {
            "pruned_pct": res_funnel["pruned_pct"],
            "survivors": res_funnel["survivor_count"],
            "best_cfg_exhaustive": res_nc["best_cfg"],
            "best_cfg_funnel": res_funnel["best_cfg"],
            "best_score_exhaustive": res_nc["best_dense_score"],
            "best_score_funnel": res_funnel["best_dense_score"],
        },
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"=== Phoenix 9950 WFO Fused Kernel Benchmark (Numba {NUMBA_VERSION}) ===")
    print(f"Workload: {report['stocks']} stocks x {report['grid_size']} grid = {report['total_stock_param_evals']:,} stock-window evals")
    print(f"Parity  : max_abs_diff={max_abs_diff:.2e} | trade_mismatches={trade_mismatches} | 1c=={args.workers}c SHA256={report['parity']['bit_exact_1c_vs_nc']} ({report['parity']['sha256_nc']})")
    print(f"Python ref (est)        : {report['timings_ms']['python_reference_est_full']:>9.2f} ms (1.0x)")
    print(f"Numba 1-core exhaustive : {report['timings_ms']['numba_1core_exhaustive']:>9.2f} ms ({report['speedup_vs_python']['numba_1core_x']}x)")
    print(f"Numba {args.workers}-core exhaustive: {report['timings_ms']['numba_multicore_exhaustive']:>9.2f} ms ({report['speedup_vs_python']['numba_multicore_x']}x)")
    print(f"Numba {args.workers}-core 2-stage   : {report['timings_ms']['numba_multicore_2stage_funnel']:>9.2f} ms ({report['speedup_vs_python']['numba_2stage_funnel_x']}x, pruned {res_funnel['pruned_pct']*100:.1f}%, best_match={report['parity']['funnel_matches_exhaustive_best']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
