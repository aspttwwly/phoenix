"""Check active Flash routing; --live makes one tiny, bounded official API request."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from deepseek_model_policy import DEEPSEEK_FLASH_MODEL_ID, DEEPSEEK_FLASH_MODEL_LABEL
    from providers.openai_compatible import OpenAICompatibleClient
    from runners.profiles import load_profiles, public_profile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    config = json.loads((ROOT / "committee_config.json").read_text(encoding="utf-8-sig"))
    model = config["models"]["deepseek_flash_remote"]
    assert model["model"] == DEEPSEEK_FLASH_MODEL_ID
    provider_name = model["provider"]
    provider = config["providers"][provider_name]
    profiles = load_profiles(ROOT)
    selected = [public_profile(item) for item in profiles if str(item.get("model") or "").startswith("deepseek")]
    result = {
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "configured_model": DEEPSEEK_FLASH_MODEL_ID,
        "official_current_release": DEEPSEEK_FLASH_MODEL_LABEL,
        "profiles": selected,
        "official_source": "https://api-docs.deepseek.com/updates/",
        "live_request_count": 0,
        "pro_request_count": 0,
    }
    result["routing_ok"] = all(not p["enabled"] for p in selected if "pro" in p["model"]) and all(
        next(p for p in selected if p["profile_id"] == identifier)["enabled"]
        for identifier in ("api-deepseek_flash_remote", "qwen-deepseek-flash-committee")
    )
    if args.live:
        assert urlsplit(provider["base_url"]).hostname == "api.deepseek.com", (
            "Live probe only targets the configured official host."
        )
        client = OpenAICompatibleClient(provider_name, {**provider, "timeout_seconds": 20})
        result["live_request_count"] = 1
        try:
            response = client._request_json(
                "/chat/completions",
                {
                    "model": DEEPSEEK_FLASH_MODEL_ID,
                    "messages": [{"role": "user", "content": "Reply with FLASH_OK only."}],
                    "max_tokens": 16,
                    "thinking": {"type": "disabled"},
                    "stream": False,
                },
            )
            result["observed_model"] = response.get("model")
            result["reply"] = client._parse_chat_response(response)[:80]
            result["usage"] = {
                key: value
                for key, value in (response.get("usage") or {}).items()
                if isinstance(value, int) and not isinstance(value, bool)
            }
            result["live_ok"] = (
                result["reply"].strip() == "FLASH_OK" and result["observed_model"] == DEEPSEEK_FLASH_MODEL_ID
            )
        except Exception as error:
            # Never copy vendor exception bodies, URLs or credentials into verification output.
            result.update(live_ok=False, error_type=type(error).__name__)
    destination = ROOT / ".model_committee_backups/deepseek_flash_verification"
    destination.mkdir(parents=True, exist_ok=True)
    (destination / ("live.json" if args.live else "routing.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: value for key, value in result.items() if key != "profiles"}, ensure_ascii=False))
    raise SystemExit(0 if result["routing_ok"] and result.get("live_ok", True) else 1)


if __name__ == "__main__":
    main()
