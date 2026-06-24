import unittest

from ollama_model_profiles import (
    alias_for_model,
    apply_ollama_model_profiles,
    is_cloud_model,
    recommend_num_ctx,
    recommend_release_after_call,
)


def record(name: str, params: str, size: int, capabilities=None, family: str = ""):
    return {
        "name": name,
        "model": name,
        "size": size,
        "details": {
            "parameter_size": params,
            "quantization_level": "Q4_K_M",
            "context_length": 262144,
            "family": family,
            "families": [family] if family else [],
        },
        "capabilities": capabilities or ["completion", "thinking"],
    }


class OllamaModelProfileTests(unittest.TestCase):
    def test_recommends_balanced_context_by_model_size(self) -> None:
        self.assertEqual(16384, recommend_num_ctx(record("gemma4:12b", "11.9B", 7_500_000_000)))
        self.assertEqual(24576, recommend_num_ctx(record("gpt-oss:20b", "20.9B", 13_800_000_000, family="gptoss")))
        self.assertEqual(12288, recommend_num_ctx(record("qwen3.5:27b", "27.8B", 17_400_000_000)))
        self.assertEqual(8192, recommend_num_ctx(record("qwen3.6:latest", "36.0B", 23_900_000_000)))

    def test_vision_and_cloud_profiles_are_special_cased(self) -> None:
        vision = record(
            "qwen3-vl:30b", "31.1B", 19_500_000_000, capabilities=["vision", "completion"], family="qwen3vlmoe"
        )
        cloud = record("glm-5.1:cloud", "", 327)
        cloud["remote_model"] = "glm-5.1"

        self.assertEqual("qwen3_vl_30b_vision", alias_for_model(vision))
        self.assertEqual(8192, recommend_num_ctx(vision))
        self.assertTrue(is_cloud_model(cloud))
        self.assertEqual(32768, recommend_num_ctx(cloud))
        self.assertFalse(recommend_release_after_call(cloud))

    def test_apply_profiles_adds_missing_models_and_updates_existing(self) -> None:
        config = {
            "providers": {"ollama_local": {"local": True}},
            "models": {
                "gpt_oss_20b_code_logic": {
                    "provider": "ollama_local",
                    "model": "gpt-oss:20b",
                    "roles": ["code_reviewer"],
                    "extra_body": {"options": {"num_ctx": 16384}},
                }
            },
        }
        records = [
            record("gpt-oss:20b", "20.9B", 13_800_000_000, family="gptoss"),
            record("gemma4:12b", "11.9B", 7_500_000_000),
        ]

        updated, report = apply_ollama_model_profiles(config, records)

        self.assertIn("gemma4_12b_reviewer", updated["models"])
        self.assertEqual(["gemma4_12b_reviewer"], report["added"])
        self.assertIn("gpt_oss_20b_code_logic", report["updated"])
        gpt = updated["models"]["gpt_oss_20b_code_logic"]
        self.assertEqual(24576, gpt["extra_body"]["options"]["num_ctx"])
        self.assertTrue(gpt["release_after_call"])
        self.assertTrue(gpt["resource_profile"]["patch_lab_suitable"])


if __name__ == "__main__":
    unittest.main()
