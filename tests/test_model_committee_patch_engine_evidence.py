import json
import tempfile
import unittest
from pathlib import Path

from model_committee_patch_engine import FunctionPatchEdit, MaterializedPatch
from model_committee_patch_engine_evidence import (
    PATCH_ENGINE_MATERIALIZATION_SCHEMA,
    PatchEngineEvidenceStore,
)


class PatchEngineEvidenceStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = PatchEngineEvidenceStore(self.root)
        self.session_id = "patch_test"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def materialized(self) -> MaterializedPatch:
        return MaterializedPatch(
            True,
            "Function patch materialized to a local unified diff.",
            diff="diff --git a/a.py b/a.py\n",
            touched_files=["a.py"],
            edits=[FunctionPatchEdit(file="a.py", symbol="target", replacement="def target():\n    return 2\n")],
            package={"schema": "phoenix_function_patch_v1", "edits": [{"file": "a.py", "symbol": "target"}]},
            verification=[{"ok": True, "file": "a.py"}],
            strategy="function_replace",
            source_schema="phoenix_function_patch_v1",
            source_index=0,
            candidate_count=1,
            attempts=[{"ok": True, "strategy": "function_replace", "diff": "<redacted>"}],
        )

    def test_materialization_record_writes_json_and_markdown(self) -> None:
        record = self.store.build_materialization_record(
            self.materialized(),
            allowed_paths=["a.py"],
            report_path="runs/report.md",
            check_result={"ok": True, "message": "Patch check passed."},
        )

        paths = self.store.write_materialization_record(self.session_id, record)

        json_path = Path(paths["json_path"])
        md_path = Path(paths["summary_path"])
        self.assertTrue(json_path.exists())
        self.assertTrue(md_path.exists())
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], PATCH_ENGINE_MATERIALIZATION_SCHEMA)
        self.assertEqual(payload["engine"]["strategy"], "function_replace")
        self.assertEqual(payload["package"]["schema"], "phoenix_function_patch_v1")
        self.assertIn("Patch Engine Materialization", md_path.read_text(encoding="utf-8"))

    def test_materialization_record_blocks_session_path_escape(self) -> None:
        record = self.store.build_materialization_record(self.materialized())

        with self.assertRaises(ValueError):
            self.store.write_materialization_record("../escape", record)


if __name__ == "__main__":
    unittest.main()
