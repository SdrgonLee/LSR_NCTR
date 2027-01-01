from __future__ import annotations

import json
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "nctr60wifi"
TRANSLATION_FILES = (
    COMPONENT / "strings.json",
    COMPONENT / "translations" / "en.json",
    COMPONENT / "translations" / "ko.json",
)


def flatten(value: object, prefix: str = "") -> dict[str, object]:
    if not isinstance(value, dict):
        return {prefix: value}
    result: dict[str, object] = {}
    for key, item in value.items():
        result.update(flatten(item, f"{prefix}.{key}" if prefix else str(key)))
    return result


class AssetTests(unittest.TestCase):
    def test_translation_files_parse_and_match_keys(self) -> None:
        base = json.loads(TRANSLATION_FILES[0].read_text(encoding="utf-8"))
        base_keys = set(flatten(base))
        self.assertIn("exceptions.schedule_clear_incomplete.message", base_keys)
        for path in TRANSLATION_FILES[1:]:
            with self.subTest(path=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(set(flatten(data)), base_keys)

    def test_config_description_does_not_claim_read_only(self) -> None:
        for path in TRANSLATION_FILES:
            with self.subTest(path=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                description = data["config"]["step"]["user"]["description"]
                self.assertNotIn("read-only", description.lower())
                self.assertNotIn("읽기 전용", description)


if __name__ == "__main__":
    unittest.main()
