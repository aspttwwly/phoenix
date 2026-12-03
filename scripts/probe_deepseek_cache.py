"""Zero-cost CLI probe for DeepSeek KV Prefix Cache, TTFT, TTL & Determinism.

Uses Phoenix's managed profile/credential resolver (never prints secrets) and
ApiChatRunner (read-only, zero tools) to measure whether the configured
`deepseek-flash` endpoint actually reports & honors prompt prefix caching.

Usage:
  python -B scripts/probe_deepseek_cache.py
  python -B scripts/probe_deepseek_cache.py --route dsh-deepseek-flash --delay 60
  python -B scripts/probe_deepseek_cache.py --seed 42 --repeat-check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collaboration.studio_templates import DEFAULT_INDICATOR_PERIODS, STRATEGY_MONTHLY_WFO_PROTOCOL
from phoenix_cost import calculate_usage_cost
from runners.api import ApiChatRunner
from runners.base import RunnerRequest
from runners.factory import create_runner
from runners.profiles import load_profiles


def _build_stable_prefix() -> str:
    ind_lines = "\n".join(f"- {k}: {v}" for k, v in DEFAULT_INDICATOR_PERIODS.items())
    rule_lines = "\n".join(f"- {r}" for r in STRATEGY_MONTHLY_WFO_PROTOCOL)
    clauses = "\n".join(
        f"- 条款 P-{i:02d}：严格 T-1 因果窗口内，所有截面均值、标准差、分位数与选股排名必须采用 float64 双精度并附带固定代码平手键，严禁跨期引入未来信息；A 股涨跌停/停牌/整手与 1.5x/2.0x 成本全开。"
        for i in range(1, 25)
    )
    return (
        "# Phoenix Research Studio · DeepInfer 前缀缓存 CLI 实测基座\n"
        f"## Walk-Forward 滚动回测规则\n{rule_lines}\n\n"
        f"## 中频默认指标周期\n{ind_lines}\n\n"
        f"## 固定长上下文缓存对照段\n{clauses}\n\n"
        "请用不超过 20 个字直接回答用户问题。"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", default="", help="Phoenix profile_id (auto-picks Direct API api-deepseek_flash_remote first, else dsh-deepseek-flash)")
    parser.add_argument("--delay", type=float, default=0.0, help="Seconds to wait between Round 1 and Round 2 (TTL test)")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic seed (default: 42)")
    parser.add_argument("--repeat-check", action="store_true", help="Send Round 2 twice with identical prompt to test determinism")
    parser.add_argument("--json", action="store_true", help="Output raw JSON summary")
    args = parser.parse_args(argv)

    profiles = load_profiles(ROOT)
    route_id = args.route.strip()
    if not route_id:
        preferred = next(
            (p for p in profiles if p.get("enabled") and p.get("runner") == "api_chat" and "deepseek" in str(p.get("profile_id", "")).lower() and not str(p.get("profile_id", "")).endswith(("-ex02", "-ex03"))),
            None,
        ) or next((p for p in profiles if p.get("profile_id") == "dsh-deepseek-flash"), None)
        route_id = preferred["profile_id"] if preferred else "dsh-deepseek-flash"
    profile = next((p for p in profiles if p.get("profile_id") == route_id), None)
    if profile is None:
        print(f"ERROR: Profile '{route_id}' not found. Available: {[p.get('profile_id') for p in profiles]}", file=sys.stderr)
        return 2
    if not profile.get("enabled"):
        print(f"ERROR: Profile '{route_id}' is disabled: {profile.get('blocked_reasons')}", file=sys.stderr)
        return 2

    stable_system = _build_stable_prefix()
    prefix_hash = hashlib.sha256(stable_system.encode("utf-8")).hexdigest()[:16]
    turns = [
        ("round_1_cold", "ATR 默认周期是多少天？中频长均线默认用多少日替代 120 日？"),
        ("round_2_warm", "G7 通道 C 组合增厚的默认合成权重是多少？"),
    ]
    if args.repeat_check:
        turns.append(("round_3_det_repeat", turns[1][1]))

    parent_tmp = ROOT / ".model_committee_backups" / "probe_tmp"
    parent_tmp.mkdir(parents=True, exist_ok=True)
    results = []
    runner = create_runner(profile, ROOT)
    role = (profile.get("roles") or ["planner"])[0]

    with tempfile.TemporaryDirectory(dir=parent_tmp, prefix="p_", ignore_cleanup_errors=True) as tmpdir:
        data_root = Path(tmpdir).resolve()
        for idx, (tag, question) in enumerate(turns):
            if idx == 1 and args.delay > 0:
                print(f"Waiting {args.delay:.1f}s before warm turn (TTL check)...", file=sys.stderr)
                time.sleep(args.delay)
            sess_id = f"probe_{idx + 1}"
            work_dir = data_root / "collaboration_data" / "agent_workspaces" / sess_id
            work_dir.mkdir(parents=True, exist_ok=True)
            req = RunnerRequest(
                run_id=f"probe_run_{idx + 1}",
                task_id="probe_task",
                session_id=sess_id,
                role=role,
                profile=profile,
                native_session_id=None,
                prompt=stable_system + "\n\n" + question,
                messages=[
                    {"role": "system", "content": stable_system},
                    {"role": "user", "content": question},
                ],
                work_dir=work_dir,
                timeout_seconds=60,
                data_root=data_root,
                deterministic=True,
                seed=args.seed,
            )
            res = runner.run(req, emit=lambda _ev: None, cancelled=lambda: False)
            cost_info = calculate_usage_cost(str(res.actual_model or profile.get("model") or ""), res.usage)
            results.append(
                {
                    "turn": tag,
                    "status": res.status,
                    "actual_model": res.actual_model,
                    "ttft_ms": res.ttft_ms,
                    "elapsed_ms": res.elapsed_ms,
                    "system_fingerprint": res.system_fingerprint,
                    "usage": res.usage,
                    **cost_info,
                    "reply": res.text[:160],
                    "error": res.error,
                }
            )

    r1, r2 = results[0], results[1]
    det_identical = (results[1]["reply"] == results[2]["reply"]) if len(results) >= 3 else None
    payload = {
        "route": route_id,
        "runner": profile.get("runner"),
        "model": profile.get("model"),
        "prefix_hash": prefix_hash,
        "prefix_chars": len(stable_system),
        "delay_seconds": args.delay,
        "cache_confirmed": bool(r2.get("cached_tokens", 0) > 0),
        "determinism_exact_match": det_identical,
        "rounds": results,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"=== Phoenix DeepSeek Prefix-Cache Probe ({route_id} / {profile.get('runner')} / {profile.get('model')}) ===")
    print(f"Prefix Hash: {prefix_hash} | Prefix Chars: {len(stable_system)} | Delay: {args.delay}s | Seed: {args.seed}")
    for r in results:
        print(
            f"  [{r['turn']}] status={r['status']} prompt={r['prompt_tokens']} "
            f"cached={r['cached_tokens']} ({r['cache_hit_rate']*100:.1f}%) "
            f"ttft={r['ttft_ms']}ms total={r['elapsed_ms']}ms "
            f"cost=${r['cost_usd']:.6f} saved=${r['savings_usd']:.6f} fp={r['system_fingerprint']}"
        )
    if det_identical is not None:
        print(f"Determinism Repeat Match (R2 == R3): {det_identical}")
    print(f"Verdict: {'PREFIX_CACHE_CONFIRMED' if payload['cache_confirmed'] else 'CACHE_NOT_REPORTED'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
