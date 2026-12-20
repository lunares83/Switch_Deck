import errno
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from source import config_storage as storage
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
        with patch.object(Path, "read_bytes", side_effect=PermissionError()):
            result = load_config(self.path)
        self.assertEqual(result.status, LoadStatus.PERMISSION_DENIED)
        self.assertIsNone(result.config)

    def test_read_error(self):
        with patch.object(Path, "read_bytes", side_effect=OSError("erro de leitura")):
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

                # O primeiro salvamento sem edição deve manter até a formatação.
                storage.save_config_atomic(self.path, result.config, expected_hash=result.digest)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertFalse(storage.backup_path(self.path).exists())


class AtomicSaveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.path = self.folder / "config.json"
        self.backup = self.folder / "config.json.bak"
        self.original = b'\xef\xbb\xbf{"pages": {}, "current_page": 1}\r\n'
        self.path.write_bytes(self.original)
        self.digest = hashlib.sha256(self.original).hexdigest()
        self.cfg = {"current_page": 2, "pages": {}, "label": "Ação"}

    def save(self):
        return storage.save_config_atomic(self.path, self.cfg, expected_hash=self.digest)

    def assert_original_only(self):
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_first_save(self):
        self.path.unlink()
        self.digest = None
        saved = self.save()
        self.assertEqual(load_config(self.path).config, self.cfg)
        self.assertEqual(saved, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_atomic_save(self):
        replace = os.replace
        publish_new = storage._publish_new
        published = []

        def check(temp, destination):
            self.assertEqual(temp.parent, self.folder)
            self.assertEqual(load_config(temp).status, LoadStatus.VALID)
            self.assertEqual(self.path.read_bytes(), self.original)
            published.append(destination)
            if destination == self.backup:
                publish_new(temp, destination)
            else:
                replace(temp, destination)

        with patch.object(os, "replace", side_effect=check), \
             patch.object(storage, "_publish_new", side_effect=check), \
             patch.object(os, "fsync", wraps=os.fsync) as sync:
            saved = self.save()
        self.assertEqual(sync.call_count, 2)
        self.assertEqual(published, [self.backup, self.path])
        self.assertEqual(load_config(self.path).digest, saved)
        self.assertEqual(load_config(self.path).config, self.cfg)
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_backup_rotation(self):
        self.digest = self.save()
        previous = self.path.read_bytes()
        self.cfg["current_page"] = 3
        self.save()
        self.assertEqual(self.backup.read_bytes(), previous)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_previous_backup_restored_when_main_fails(self):
        old = b'{"pages": {}, "version": 1}\r\n'
        self.backup.write_bytes(old)
        replace = os.replace

        def fail_main(temp, destination):
            if destination == self.path:
                self.assertEqual(self.backup.read_bytes(), self.original)
                self.assertEqual([p.read_bytes() for p in self.folder.glob("*.rollback-*.bak")], [old])
                raise PermissionError()
            replace(temp, destination)

        with patch.object(os, "replace", side_effect=fail_main):
            with self.assertRaisesRegex(storage.StorageError, "substituir"):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), old)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_external_backup_during_rollback(self):
        old = b'{"pages":{},"version":1}'
        external = b'{"pages":{},"version":99}'
        self.backup.write_bytes(old)
        replace = os.replace

        def competitor(temp, destination):
            if destination == self.path:
                self.backup.write_bytes(external)
                raise PermissionError()
            replace(temp, destination)

        with patch.object(os, "replace", side_effect=competitor):
            with self.assertRaisesRegex(storage.StorageError, "externa") as caught:
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), external)
        archive, = self.folder.glob("*.rollback-*.bak")
        self.assertEqual(archive.read_bytes(), old)
        self.assertIn(str(archive), str(caught.exception))

    def test_backup_appears_during_creation(self):
        external = b'{"pages":{"p1":{}}}'
        publish = storage._publish_new

        def competitor(temp, destination):
            self.backup.write_bytes(external)
            publish(temp, destination)

        with patch.object(storage, "_publish_new", side_effect=competitor):
            with self.assertRaises(storage.ConflictError):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), external)

    def test_external_change_before_backup_rotation(self):
        self.backup.write_bytes(b'{"pages":{}}')
        external = b'{"pages":{"p2":{}}}'
        preserve = storage._preserve

        def competitor(*args):
            copy = preserve(*args)
            self.backup.write_bytes(external)
            return copy

        with patch.object(storage, "_preserve", side_effect=competitor):
            with self.assertRaises(storage.ConflictError):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), external)

    def test_external_main_during_rotation(self):
        old = b'{"pages":{},"version":1}'
        external = b'{"pages":{},"version":99}'
        self.backup.write_bytes(old)
        replace = os.replace

        def competitor(temp, destination):
            replace(temp, destination)
            if destination == self.backup:
                self.path.write_bytes(external)

        with patch.object(os, "replace", side_effect=competitor):
            with self.assertRaises(storage.ConflictError):
                self.save()
        self.assertEqual(self.path.read_bytes(), external)
        self.assertEqual(self.backup.read_bytes(), old)

    def test_failed_publication_without_previous_backup(self):
        with patch.object(os, "replace", side_effect=PermissionError()):
            with self.assertRaisesRegex(storage.StorageError, "substituir"):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_rollback_copy_failure_blocks_rotation(self):
        old = b'{"pages":{},"version":1}'
        self.backup.write_bytes(old)
        with patch.object(storage, "_publish_new", side_effect=PermissionError()):
            with self.assertRaisesRegex(storage.StorageError, "backup"):
                self.save()
        self.assertEqual(self.backup.read_bytes(), old)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_unchanged(self):
        self.backup.write_bytes(b'{"pages":{}}')
        self.cfg = json.loads(self.original)
        with patch.object(os, "replace") as replace:
            self.assertEqual(self.save(), self.digest)
            replace.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), b'{"pages":{}}')

    def test_reordered_keys(self):
        self.cfg = {"current_page": 1, "pages": {}}
        self.assertEqual(self.save(), self.digest)
        self.assert_original_only()

    def test_extension_type_change(self):
        self.cfg["extra"] = 1
        self.digest = self.save()
        self.cfg["extra"] = True
        self.save()
        self.assertIs(load_config(self.path).config["extra"], True)
        self.assertIs(type(load_config(self.backup).config["extra"]), int)

    def test_validation_before_write(self):
        for bad in ({"pages": []}, {"pages": {}, "pc_ip": "abc"},
                    {"pages": {"p1": {"b1": {"type": "hotkey", "keys": []}}}},
                    {"pages": {"p1": {"b1": {"type": "open_app", "path": "."}}}}):
            with self.subTest(bad=bad), self.assertRaises(storage.StorageError):
                storage.save_config_atomic(self.path, bad, expected_hash=self.digest)
        self.assert_original_only()

    def test_serialization_failure(self):
        self.cfg["extra"] = object()
        with patch.object(tempfile, "NamedTemporaryFile") as create:
            with self.assertRaisesRegex(storage.StorageError, "serializar"):
                self.save()
            create.assert_not_called()
        self.assert_original_only()

    def fail_stream(self, operation, error, message):
        create = tempfile.NamedTemporaryFile

        def failing_temp(**kwargs):
            temp = create(**kwargs)
            setattr(temp, operation, unittest.mock.Mock(side_effect=error))
            return temp

        with patch.object(tempfile, "NamedTemporaryFile", side_effect=failing_temp):
            with self.assertRaisesRegex(storage.StorageError, message):
                self.save()
        self.assert_original_only()

    def test_write_failure(self):
        self.fail_stream("write", OSError(errno.ENOSPC, "full"), "Espaço insuficiente")

    def test_flush_failure(self):
        self.fail_stream("flush", OSError("flush"), "temporário")

    def test_fsync_failure(self):
        with patch.object(os, "fsync", side_effect=OSError("fsync")):
            with self.assertRaisesRegex(storage.StorageError, "fsync"):
                self.save()
        self.assert_original_only()

    def test_temp_creation_denied(self):
        with patch.object(tempfile, "NamedTemporaryFile", side_effect=PermissionError()):
            with self.assertRaisesRegex(storage.StorageError, "Permissão negada"):
                self.save()
        self.assert_original_only()

    def test_invalid_temp(self):
        read = Path.read_bytes

        def corrupt_temp(path):
            return b'{"pages":{}}' if path.suffix == ".tmp" else read(path)

        with patch.object(Path, "read_bytes", corrupt_temp):
            with self.assertRaisesRegex(storage.StorageError, "validar"):
                self.save()
        self.assert_original_only()

    def test_replace_failure(self):
        replace = os.replace

        def fail_main(temp, destination):
            if destination == self.path:
                raise OSError(errno.EBUSY, "busy")
            replace(temp, destination)

        with patch.object(os, "replace", side_effect=fail_main):
            with self.assertRaisesRegex(storage.StorageError, "substituir.*Arquivo em uso"):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_backup_failure(self):
        old = b'{"pages":{"p1":{}}}'
        self.backup.write_bytes(old)
        with patch.object(os, "replace", side_effect=PermissionError()):
            with self.assertRaisesRegex(storage.StorageError, "backup.*Permissão"):
                self.save()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.backup.read_bytes(), old)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})

    def test_corrupt_source_keeps_backup(self):
        self.path.write_bytes(b"{")
        self.backup.write_bytes(self.original)
        self.digest = load_config(self.path).digest
        with self.assertRaises(storage.StorageError):
            self.save()
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_external_change(self):
        self.path.write_bytes(self.original + b" ")
        with self.assertRaises(storage.ConflictError):
            self.save()
        self.assertEqual(self.path.read_bytes(), self.original + b" ")
        self.assertFalse(self.backup.exists())

    def test_external_deletion(self):
        self.path.unlink()
        with self.assertRaises(storage.ConflictError):
            self.save()
        self.assertFalse(self.path.exists())

    def test_two_editors(self):
        first = load_config(self.path)
        second = load_config(self.path)
        first.config["current_page"] = 2
        second.config["current_page"] = 3
        storage.save_config_atomic(self.path, first.config, expected_hash=first.digest)
        with self.assertRaises(storage.ConflictError):
            storage.save_config_atomic(self.path, second.config, expected_hash=second.digest)
        self.assertEqual(load_config(self.path).config, first.config)
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_overlapping_writers(self):
        with storage._writer_lock(self.path):
            with self.assertRaises(storage.StorageError):
                self.save()
        self.assert_original_only()
        self.save()

    def test_race_first_save(self):
        self.path.unlink()
        self.digest = None
        publish = storage._publish_new

        def competitor(temp, path):
            path.write_bytes(self.original)
            publish(temp, path)

        with patch.object(storage, "_publish_new", side_effect=competitor):
            with self.assertRaises(storage.ConflictError):
                self.save()
        self.assert_original_only()

    def test_change_during_backup(self):
        publish_new = storage._publish_new

        def competitor(temp, path):
            publish_new(temp, path)
            if path == self.backup:
                self.path.write_bytes(b'{"pages":{}}')

        with patch.object(storage, "_publish_new", side_effect=competitor):
            with self.assertRaises(storage.ConflictError):
                self.save()
        self.assertEqual(self.path.read_bytes(), b'{"pages":{}}')
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(set(self.folder.iterdir()), {self.path, self.backup})
