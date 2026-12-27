import json
import os
import tempfile
import unittest
from unittest import mock

import config
import property_profile as pp


class ProfileTests(unittest.TestCase):
    def write(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        self.addCleanup(os.unlink, f.name)
        with f:
            json.dump(data, f)
        return f.name

    def test_file_is_used(self):
        p = pp.load_profile(self.write({"name": "Villa X", "facts": {"Havuz": "Var", "Boş": " "},
                                        "privacy_url": "https://example.com/kvkk"}))
        self.assertEqual((p.name, p.facts, p.privacy_url), ("Villa X", {"Havuz": "Var"}, "https://example.com/kvkk"))

    def test_setting_comes_before_the_file(self):
        with mock.patch.multiple(config, PROPERTY_PROFILE_JSON='{"name": "Villa Y"}',
                                 PROPERTY_PROFILE_PATH=self.write({"name": "Villa X"})):
            self.assertEqual(pp.load_profile().name, "Villa Y")

    def test_example_is_only_used_with_the_trial_calendar(self):
        with mock.patch.object(config, "AVAILABILITY_BACKEND", "mock"):
            self.assertEqual(pp.load_profile("yok.json").name, "Örnek Villa")
        with mock.patch.object(config, "AVAILABILITY_BACKEND", "otel"), self.assertLogs("property_profile", "WARNING"):
            self.assertEqual(pp.load_profile("yok.json"), pp.PropertyProfile())

    def test_site_details_are_added_but_the_file_wins(self):
        info = {"name": "Site Adı", "location": "Fethiye", "max_guests": 6, "min_stay": 3,
                "amenities": [{"name": "Havuz"}, {"name": "Wifi"}, "bozuk"]}
        p = pp.PropertyProfile(facts={"En az gece": "Yazın 5"}).merged_with(info)
        self.assertEqual(p.name, "Site Adı")
        self.assertEqual(p.facts["Özellikler"], "Havuz, Wifi")
        self.assertEqual(p.facts["En az gece"], "Yazın 5")
        self.assertEqual(p.merged_with(None), p)

    def test_bad_files_are_rejected(self):
        for data in ([], {"facts": ["x"]}, {"privacy_url": "http://example.com"}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                pp.parse_profile(data)


if __name__ == "__main__":
    unittest.main()
