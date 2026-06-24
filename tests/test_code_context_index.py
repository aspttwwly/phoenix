import tempfile
import unittest
from pathlib import Path

from code_context_index import build_code_context_pack, extract_query_terms, index_python_symbols
from model_committee import CommitteeRunner


class CodeContextIndexTests(unittest.TestCase):
    def test_python_index_extracts_symbols_and_calls(self) -> None:
        source = """
def helper(x):
    return x + 1

def target(value):
    return helper(value)

class Runner:
    def run(self):
        return target(1)
"""
        symbols = index_python_symbols("sample.py", source)
        by_name = {symbol.qualified_name: symbol for symbol in symbols}

        self.assertIn("helper", by_name)
        self.assertIn("target", by_name)
        self.assertIn("Runner", by_name)
        self.assertIn("Runner.run", by_name)
        self.assertIn("helper", by_name["target"].calls)
        self.assertIn("target", by_name["Runner.run"].calls)

    def test_context_pack_includes_call_graph_neighbors(self) -> None:
        source = "\n".join(
            [
                "def helper(x):",
                "    return x + 1",
                "",
                "def unrelated():",
                "    return 0",
                "",
                "def target(value):",
                "    return helper(value)",
                "",
                "def caller():",
                "    return target(3)",
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.py"
            path.write_text(source, encoding="utf-8")

            pack = build_code_context_pack([path], query="优化 target 缓存", max_snippets=4, context_radius=1)

        selected = {symbol.qualified_name for symbol in pack.symbols}
        self.assertIn("target", selected)
        self.assertIn("helper", selected)
        self.assertIn("caller", selected)
        markdown = pack.to_markdown()
        self.assertIn("Code Index Context", markdown)
        self.assertIn("target", markdown)
        self.assertIn("helper", markdown)

    def test_committee_context_prepends_code_index(self) -> None:
        source = "def quick_estimate_fitness(df):\n    return len(df)\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strategy.py"
            path.write_text(source, encoding="utf-8")
            runner = CommitteeRunner(
                {
                    "settings": {
                        "code_index_enabled": True,
                        "code_index_max_snippets": 2,
                        "code_index_context_radius": 0,
                    },
                    "providers": {},
                    "models": {},
                    "roles": {},
                }
            )

            context = runner._build_context([str(path)], query="quick_estimate_fitness 性能优化")

        self.assertIn("## Code Index Context", context)
        self.assertLess(context.index("## Code Index Context"), context.index("## File:"))
        self.assertIn("quick_estimate_fitness", context)

    def test_extract_query_terms_keeps_symbol_names(self) -> None:
        terms = extract_query_terms("请优化 quick_estimate_fitness 和 _gpu_fold_plan 缓存")

        self.assertIn("quick_estimate_fitness", terms)
        self.assertIn("_gpu_fold_plan", terms)


if __name__ == "__main__":
    unittest.main()
