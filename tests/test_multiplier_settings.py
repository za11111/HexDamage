import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from damage_data import apply_multiplier, parse_multiplier

from multiplier_settings import MultiplierSettings, lookup_multiplier, normalize_rules


class MultiplierSettingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "倍率设置.json"
        self.settings = MultiplierSettings(self.path)

    def tearDown(self):
        self.directory.cleanup()

    def test_missing_file_has_no_personal_rules_and_does_not_write(self):
        loaded = self.settings.load()
        self.assertEqual(loaded, {})
        self.assertFalse(self.path.exists())
        loaded["Example#1"] = "1.2"
        self.assertEqual(self.settings.rules, {})
        self.assertEqual(lookup_multiplier("Example#1", self.settings.rules), "1.00")

    def test_add_edit_remove_and_empty_table_persist(self):
        rules = self.settings.save({"示例队员甲#10001": "1.20", "ExampleB#10002": "1.20"})
        rules[" 新队员#1 "] = "125%"
        rules["ExampleB#10002"] = "1.5x"
        del rules["示例队员甲#10001"]
        saved = self.settings.save(rules)
        self.assertEqual(saved["新队员#1"], "1.25")
        self.assertEqual(saved["ExampleB#10002"], "1.50")
        self.assertNotIn("示例队员甲#10001", saved)
        loaded = MultiplierSettings(self.path).load()
        self.assertEqual(loaded, saved)
        self.settings.save({})
        self.assertEqual(MultiplierSettings(self.path).load(), {})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"version": 1, "player_multipliers": {}, "bomb_threshold": 50000})

    def test_legacy_settings_preserve_players_and_invalid_threshold_cannot_overwrite(self):
        self.path.write_text('{"version": 1, "player_multipliers": {"Alpha#1": "1.2"}}', encoding="utf-8")
        self.assertEqual(self.settings.load(), {"Alpha#1": "1.20"})
        self.assertEqual(self.settings.bomb_threshold, 50000)
        self.settings.save(self.settings.rules, "2.5万")
        for invalid in ("", "-1", "oops"):
            with self.assertRaises(ValueError):
                self.settings.save({}, invalid)
        restarted = MultiplierSettings(self.path)
        self.assertEqual(restarted.load(), {"Alpha#1": "1.20"})
        self.assertEqual(restarted.bomb_threshold, 25000)

    def test_formats_preserve_precision_and_lookup_requires_exact_full_name(self):
        rules = normalize_rules({" Player#123 ": "120%", "Other#123": "1.2345x",
                                 "Tiny#123": "0.0001%", "Zero#0": 0})
        self.assertEqual(rules, {"Player#123": "1.20", "Other#123": "1.2345",
                                 "Tiny#123": "0.000001", "Zero#0": "0.00"})
        self.assertEqual(lookup_multiplier(" player#123 ", rules), "1.20")
        self.assertEqual(lookup_multiplier("Player", rules), "1.00")
        self.assertEqual(lookup_multiplier("Player#999", rules), "1.00")

    def test_small_percentage_can_be_saved_loaded_and_used_as_a_multiplier(self):
        self.settings.save({"Tiny#1": "0.0001%", "Precise#1": "1.234567x"})
        rules = MultiplierSettings(self.path).load()
        self.assertEqual(rules, {"Tiny#1": "0.000001", "Precise#1": "1.234567"})
        self.assertEqual(parse_multiplier(rules["Tiny#1"]), parse_multiplier("0.0001%"))
        self.assertEqual(apply_multiplier(1_000_000, rules["Tiny#1"]), 1)
        self.assertEqual(apply_multiplier(1_000_000, rules["Precise#1"]), 1_234_567)
        self.assertEqual(normalize_rules(rules), rules)
        for value in ("0.00001%", "0.0000001", "1.2345678x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_multiplier(value)

    def test_rejects_duplicates_blank_names_controls_and_invalid_values(self):
        invalid = [[], {"": "1"}, {"  ": "1"}, {1: "1"},
                   {"A\nB": "1"}, {"A\t": "1"}, {"A\x7fB": "1"},
                   {"Player#1": "1", " player#1 ": "1.2"},
                   {"A": ""}, {"A": " "}, {"A": None}, {"A": "-1"},
                   {"A": "nan"}, {"A": "101"}, {"A": True}]
        for rules in invalid:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                normalize_rules(rules)

    def test_corrupted_file_does_not_replace_in_memory_rules(self):
        self.settings.save({"Custom#1": "1.25"})
        for raw in ("{", "[]", "{}", '{"version":2,"player_multipliers":{}}',
                    '{"version":true,"player_multipliers":{}}',
                    '{"version":1,"player_multipliers":[]}',
                    '{"version":1,"player_multipliers":{"A":"bad"}}'):
            self.path.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.settings.load()
            self.assertEqual(self.settings.rules, {"Custom#1": "1.25"})

    def test_failed_atomic_replace_keeps_previous_file_rules_and_cleans_temp(self):
        self.settings.save({"Original#1": "1.20"})
        previous = self.path.read_bytes()
        with patch("multiplier_settings.os.replace", side_effect=PermissionError("file is busy")):
            with self.assertRaises(PermissionError):
                self.settings.save({"Changed#1": "1.50"})
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(self.settings.rules, {"Original#1": "1.20"})
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_invalid_save_keeps_previous_file_and_rules(self):
        self.settings.save({"Original#1": "1.20"})
        previous = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.settings.save({"Broken#1": ""})
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(self.settings.rules, {"Original#1": "1.20"})


if __name__ == "__main__":
    unittest.main()
