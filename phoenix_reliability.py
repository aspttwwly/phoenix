import datetime as _dt
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any


class ProviderReliabilityStore:
    def __init__(self, root: Path, folder_name: str = "provider_health") -> None:
        self.root = Path(root)
        self.folder = self.root / folder_name
        self.history_path = self.folder / "history.jsonl"

    def record_health(self, cycle_id: str, health_entries: Iterable[dict[str, Any]]) -> int:
        entries = list(health_entries or [])
        if not entries:
            return 0
        self.folder.mkdir(parents=True, exist_ok=True)
        now = _dt.datetime.now().isoformat(timespec="seconds")
        count = 0
        with self.history_path.open("a", encoding="utf-8") as fh:
            for item in entries:
                record = {
                    "timestamp": now,
                    "cycle_id": cycle_id,
                    "provider": str(item.get("provider") or ""),
                    "ok": bool(item.get("ok")),
                    "selected": bool(item.get("selected")),
                    "local": bool(item.get("local")),
                    "model_count": int(item.get("model_count") or 0),
                    "error": str(item.get("error") or ""),
                    "diagnosis": str(item.get("diagnosis") or ""),
                }
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
        return count

    def read_history(self, provider_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if not self.history_path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self.history_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if provider_id and item.get("provider") != provider_id:
                    continue
                records.append(item)
        return records[-max(1, int(limit)) :]

    def summarize_provider(self, provider_id: str, limit: int = 20) -> dict[str, Any]:
        records = self.read_history(provider_id, limit=limit)
        total = len(records)
        ok_count = sum(1 for item in records if item.get("ok"))
        last = records[-1] if records else {}
        success_rate = round(ok_count / total, 3) if total else None
        if total:
            label = f"{ok_count}/{total} recent health checks OK"
            if success_rate is not None:
                label += f" ({success_rate:.0%})"
            label += f"; last={'OK' if last.get('ok') else 'ERROR'}"
            if last.get("error"):
                label += f"; last_error={last.get('error')}"
        else:
            label = "unmeasured"
        return {
            "provider": provider_id,
            "sample_size": total,
            "ok_count": ok_count,
            "success_rate": success_rate,
            "last_ok": bool(last.get("ok")) if last else None,
            "last_cycle_id": last.get("cycle_id", ""),
            "label": label,
        }

    def enrich_config(self, config: dict[str, Any], limit: int = 20) -> dict[str, Any]:
        copied = json.loads(json.dumps(config))
        providers = copied.setdefault("providers", {})
        for provider_id, provider in providers.items():
            summary = self.summarize_provider(provider_id, limit=limit)
            if summary.get("sample_size"):
                provider["reliability"] = summary["label"]
                provider["reliability_history"] = summary
        return copied
