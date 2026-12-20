import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from source.config_storage import LoadStatus, load_config


class ConfigStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"

    def check_failure(self, data, status):
        self.path.write_bytes(data)
        result = load_config(self.path)
        self.assertEqual(result.status, status)
        self.assertIsNone(result.config)
        self.assertEqual(self.path.read_bytes(), data)

    def test_missing(self):
        result = load_config(self.path)
        self.assertEqual(result.status, LoadStatus.MISSING)
        self.assertIsNone(result.config)
        self.assertFalse(self.path.exists())

    def test_empty(self):
        for data in (b"", b" \n\t", b"\xef\xbb\xbf"):
            with self.subTest(data=data):
                self.check_failure(data, LoadStatus.EMPTY)

    def test_corrupt(self):
        self.check_failure(b'{"pages":', LoadStatus.CORRUPT)

    def test_invalid_utf8(self):
        self.check_failure(b'{"pages":{},"note":"\xff"}', LoadStatus.CORRUPT)

    def test_duplicate_key(self):
        self.check_failure(b'{"pages":{"p1":{}},"pages":{}}', LoadStatus.INVALID)

    def test_unsafe_extension_values(self):
        for value in (b'"\\ud800"', b'1e999', b'NaN'):
            with self.subTest(value=value):
                self.check_failure(b'{"pages":{},"extra":' + value + b'}', LoadStatus.CORRUPT)

    def test_invalid_structure(self):
        for cfg in (None, [], {}, {"pages": []}, {"pages": {"p1": []}},
                    {"pages": {}, "pc_ip": 123}, {"pages": {}, "current_page": True},
                    {"pages": {}, "current_page": 11}, {"pages": {"p0": {}}},
                    {"pages": {"p1": {"b16": {}}}}):
            with self.subTest(cfg=cfg):
                self.check_failure(json.dumps(cfg).encode(), LoadStatus.INVALID)

    def test_invalid_slots(self):
        for slot in ([], {}, {"type": 123}, {"type": "open_app", "path": 123},
                     {"type": "open_url"}, {"type": "hotkey", "keys": ["CTRL", 1]},
                     {"type": "goto_page", "page": 0}, {"type": "other", "icon": []}):
            with self.subTest(slot=slot):
                cfg = {"pages": {"p1": {"b1": slot}}}
                self.check_failure(json.dumps(cfg).encode(), LoadStatus.INVALID)

    def test_permission_denied(self):
        with patch.object(Path, "read_text", side_effect=PermissionError()):
            result = load_config(self.path)
        self.assertEqual(result.status, LoadStatus.PERMISSION_DENIED)
        self.assertIsNone(result.config)

    def test_read_error(self):
        with patch.object(Path, "read_text", side_effect=OSError("erro de leitura")):
            result = load_config(self.path)
        self.assertEqual(result.status, LoadStatus.READ_ERROR)
        self.assertIsNone(result.config)

    def test_valid_extensions(self):
        cfg = {"current_page": 10, "extra": {"nome": "Ação"},
               "pages": {"p10": {"b15": {"type": "future", "data": [None, 2]}}}}
        data = json.dumps(cfg, ensure_ascii=False).encode("utf-8-sig")
        self.path.write_bytes(data)
        result = load_config(self.path)
        self.assertEqual(result.status, LoadStatus.VALID)
        self.assertEqual(result.config, cfg)
        self.assertEqual(self.path.read_bytes(), data)

    def test_historical_profiles(self):
        versions = Path(__file__).resolve().parents[1] / "Versions"
        profiles = [
            "V_0.8.7.3/config.json", "V_0.9.7.3/config.json",
            "V_0.10.7.3/Backup SD/streamdeck_proto/config.json",
            "V_1.0/PC/config.json", "V_1.0/SD_SWITCH/switch/streamdeck_proto/config.json",
        ]
        for profile in profiles:
            with self.subTest(profile=profile):
                shutil.copyfile(versions / profile, self.path)
                original = self.path.read_bytes()
                result = load_config(self.path)
                self.assertEqual(result.status, LoadStatus.VALID)
                self.assertEqual(result.config, json.loads(original))
                self.assertEqual(self.path.read_bytes(), original)
