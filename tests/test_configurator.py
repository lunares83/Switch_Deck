"""Integração com mocks e componentes Qt isolados em modo offscreen."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from source import configurator as ui


class ConfiguratorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"
        self.messages = self.enterContext(patch.object(ui, "QMessageBox"))
        self.messages.critical.return_value = self.messages.Cancel
        self.dialog = self.enterContext(patch.object(ui, "QFileDialog"))
        self.enterContext(patch.object(ui, "DEFAULT_CONFIG_PATH", str(self.path)))
        self.window = Mock(cfg_path=str(self.path), cfg=ui.empty_config(), config_hash=None)
        self.window.ip_input.text.return_value = "127.0.0.1"

    def test_cancel_destination(self):
        self.dialog.getExistingDirectory.return_value = ""
        ui.MainWindow.send_to_switch(self.window)
        self.assertFalse(self.path.exists())
        self.assertIn("cancelada", self.messages.information.call_args.args[1])

    def test_missing_icons_before_local_save(self):
        folder = self.path.parent / "preparo"
        folder.mkdir()
        self.dialog.getExistingDirectory.return_value = str(folder)
        self.window.cfg["pages"] = {"p2": {"b3": {"type": "hotkey", "keys": ["A"], "icon": "icons/x.png"}}}
        ui.MainWindow.send_to_switch(self.window)
        self.assertIn("Página 2, botão 3 — icons/x.png", self.messages.critical.call_args.args[2])
        self.assertFalse(self.path.exists())
        self.assertEqual(list(folder.iterdir()), [])
        self.messages.information.assert_not_called()

    def test_export_failure_after_local_save(self):
        folder = self.path.parent / "preparo"
        folder.mkdir()
        self.dialog.getExistingDirectory.return_value = str(folder)
        for pending in (False, True):
            error = ui.sd_export.ExportError("Falha", pending=pending, preserved=not pending)
            with self.subTest(pending=pending), patch.object(ui.sd_export, "publish_export", side_effect=error):
                ui.MainWindow.send_to_switch(self.window)
                _, title, message = self.messages.critical.call_args.args
                self.assertTrue(self.path.is_file())
                self.assertIn("local salva", message)
                self.assertIn("incompleta", title)
                self.assertIn("reconecte" if pending else "preservada", message)
                self.messages.information.assert_not_called()

    def test_first_use(self):
        self.assertEqual(ui.load_for_editor(self.path).config, ui.empty_config())
        self.assertFalse(self.path.exists())
        self.messages.critical.assert_not_called()

    def test_cancel_blocks_startup(self):
        self.path.write_bytes(b"{")
        with patch.object(ui, "MainWindow") as window, patch.object(ui, "ensure_dirs") as dirs:
            self.assertEqual(ui.run_editor(Mock()), 1)
            window.assert_not_called()
            dirs.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertIn(str(self.path), self.messages.critical.call_args.args[2])

    def test_retry(self):
        self.path.write_text('{"pages":{"p1":{}}}', encoding="utf-8")
        self.messages.critical.return_value = self.messages.Retry
        with patch.object(Path, "read_bytes", side_effect=[PermissionError(), self.path.read_bytes()]):
            self.assertEqual(ui.load_for_editor(self.path).config, {"pages": {"p1": {}}})
        self.messages.critical.assert_called_once()

    def test_directory_error(self):
        with patch.object(ui, "ensure_dirs", side_effect=PermissionError()), \
             patch.object(ui, "MainWindow") as window:
            self.assertEqual(ui.run_editor(Mock()), 1)
            window.assert_not_called()
        self.messages.critical.assert_called_once()

    def test_block_local_and_export(self):
        for data in (b"", b"{", b'{"pages":null}'):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                ui.MainWindow.save_local_only(self.window)
                ui.MainWindow.send_to_switch(self.window)
                self.assertEqual(self.path.read_bytes(), data)
        self.messages.information.assert_not_called()
        self.dialog.getExistingDirectory.assert_not_called()

    def test_block_unreadable(self):
        self.path.write_bytes(b'{"pages":{}}')
        with patch.object(Path, "read_bytes", side_effect=[OSError(), PermissionError()]):
            ui.MainWindow.save_local_only(self.window)
            ui.MainWindow.send_to_switch(self.window)
        self.assertEqual(self.path.read_bytes(), b'{"pages":{}}')
        self.dialog.getExistingDirectory.assert_not_called()
        self.messages.information.assert_not_called()

    def test_block_invalid_destination(self):
        destination = self.path.parent / "destino"
        destination.mkdir()
        profile = destination / "config.json"
        profile.write_bytes(b"{}")
        self.dialog.getExistingDirectory.return_value = str(destination)
        ui.MainWindow.send_to_switch(self.window)
        self.assertEqual(profile.read_bytes(), b"{}")
        self.assertFalse((destination / "icons").exists())
        self.messages.information.assert_not_called()

    def test_numeric_keys(self):
        self.path.write_bytes(b'{"pages":{"1":{"2":{"type":"goto_page","page":2}}}}')
        cfg = ui.load_for_editor(self.path).config
        self.assertEqual(ui.get_slot(cfg, 1, 2)["page"], 2)
        ui.set_slot(cfg, 1, 2, {"type": "goto_page", "page": 3})
        self.assertEqual(cfg["pages"], {"1": {"2": {"type": "goto_page", "page": 3}}})

    def test_preserve_extensions(self):
        cfg = {"extra": [1], "pages": {"p1": {
            "b1": {"type": "hotkey", "keys": ["A"], "label": "Ação"},
            "b2": {"type": "future", "data": {"foo": 1}},
        }}}
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        edited = ui.load_for_editor(self.path)
        ui.set_slot(edited.config, 1, 1, {"type": "hotkey", "keys": ["B"]})
        self.assertTrue(ui.save_config(self.path, edited.config, edited.digest))
        cfg["pages"]["p1"]["b1"]["keys"] = ["B"]
        self.assertEqual(json.loads(self.path.read_bytes()), cfg)

    def test_unknown_action(self):
        self.window.current_page = 1
        self.window.cfg["pages"] = {"p1": {"b1": {"type": "future"}}}
        with patch.object(ui, "EditSlotDialog") as editor:
            ui.MainWindow.open_editor(self.window, Mock(btn_id=1))
            editor.assert_not_called()
        self.messages.warning.assert_called_once()

    def edit_hotkey(self, original, text=None):
        editor = Mock(original_keys=original)
        editor.type_combo.currentText.return_value = "hotkey"
        editor.hotkey.text.return_value = ui.format_hotkey(original) if text is None else text
        editor.icon_path.text.return_value = ""
        ui.EditSlotDialog.on_save(editor)
        return editor

    def test_preserve_plus_hotkey(self):
        keys = ["CTRL", "+"]
        self.assertEqual(ui.format_hotkey(keys), "CTRL+[PLUS]")
        editor = self.edit_hotkey(keys)
        editor.accept.assert_called_once()
        self.assertEqual(editor.result_slot["keys"], ["CTRL", "+"])

    def test_preserve_conventional_hotkeys(self):
        for keys in (["CTRL", "SHIFT", "ESC"], ["ctrl", "Alt", "a"], ["ADD"], ["PLUS"]):
            with self.subTest(keys=keys):
                editor = self.edit_hotkey(keys)
                self.assertEqual(editor.result_slot["keys"], keys)
                self.assertIsNot(editor.result_slot["keys"], keys)

    def test_edit_plus_notation(self):
        for text, expected in (
            ("CTRL+[PLUS]", ["CTRL", "+"]), ("ctrl++", ["CTRL", "+"]),
            ("+", ["+"]), ("[PLUS]+A", ["+", "A"]),
            ("CTRL+ADD", ["CTRL", "ADD"]), ("CTRL+PLUS", ["CTRL", "PLUS"]),
            (" ctrl + shift + s ", ["CTRL", "SHIFT", "S"]),
        ):
            with self.subTest(text=text):
                editor = self.edit_hotkey(["A"], text)
                self.assertEqual(editor.result_slot["keys"], expected)

    def test_reject_ambiguous_hotkey(self):
        for text in ("CTRL+", "CTRL++A", "CTRL+++", ""):
            with self.subTest(text=text):
                editor = self.edit_hotkey(["CTRL", "+"], text)
                editor.accept.assert_not_called()
                self.messages.warning.assert_called_with(editor, "Atalho inválido", unittest.mock.ANY)

    def test_edit_hotkey_preserves_metadata(self):
        cfg = {"pages": {"p1": {"b1": {
            "type": "hotkey", "keys": ["Alt", "K"], "label": "Zoom", "extra": {"v": 1},
        }}}}
        editor = self.edit_hotkey(ui.get_slot(cfg, 1, 1)["keys"], "CTRL+[PLUS]")
        ui.set_slot(cfg, 1, 1, editor.result_slot)
        self.assertTrue(ui.save_config(self.path, cfg, None))
        self.assertEqual(ui.get_slot(ui.load_for_editor(self.path).config, 1, 1), {
            "type": "hotkey", "keys": ["CTRL", "+"], "icon": "",
            "label": "Zoom", "extra": {"v": 1},
        })

    def test_numeric_profile_local_roundtrip(self):
        self.path.write_bytes(b'{"pages":{"1":{"2":{"type":"hotkey","keys":["CTRL","+"]}}}}')
        profile = ui.load_for_editor(self.path)
        self.window.cfg = profile.config
        self.window.config_hash = profile.digest
        ui.set_slot(self.window.cfg, 1, 3, {"type": "goto_page", "page": 2})
        ui.MainWindow.save_local_only(self.window)
        saved = ui.load_for_editor(self.path).config
        self.assertEqual(saved["pages"], {"1": {
            "2": {"type": "hotkey", "keys": ["CTRL", "+"]},
            "3": {"type": "goto_page", "page": 2},
        }})

    def test_block_numeric_export_before_writes(self):
        original = b'{"pages":{"1":{"1":{"type":"goto_page","page":2}}}}'
        self.path.write_bytes(original)
        self.window.cfg = ui.load_for_editor(self.path).config
        with patch.object(ui, "save_config") as save:
            ui.MainWindow.send_to_switch(self.window)
            save.assert_not_called()
        self.dialog.getExistingDirectory.assert_not_called()
        self.messages.information.assert_not_called()
        self.messages.warning.assert_called_once()
        self.assertIn("p1 e b1", self.messages.warning.call_args.args[2])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.window.cfg, json.loads(original))

    def test_export_prefixed_profile(self):
        destination = self.path.parent / "destino"
        destination.mkdir()
        self.dialog.getExistingDirectory.return_value = str(destination)
        self.window.cfg["pages"] = {"p1": {"b1": {"type": "hotkey", "keys": ["CTRL", "+"]}}}
        ui.MainWindow.send_to_switch(self.window)
        exported = json.loads((destination / "config.json").read_bytes())
        self.assertEqual(exported, json.loads(self.path.read_bytes()))
        self.assertEqual(exported["pages"]["p1"]["b1"]["keys"], ["CTRL", "+"])
        self.messages.information.assert_called_once()
        self.messages.warning.assert_not_called()

    def test_failed_rollback_reports_recovery_path(self):
        self.path.write_bytes(b'{"pages":{},"version":2}')
        self.window.config_hash = ui.storage.load_config(self.path).digest
        old = b'{"pages":{},"version":1}'
        backup = ui.storage.backup_path(self.path)
        backup.write_bytes(old)
        replace = ui.os.replace

        def fail_main_and_restore(temp, destination):
            if destination == self.path or ".rollback-" in temp.name:
                raise PermissionError()
            replace(temp, destination)

        with patch.object(ui.os, "replace", side_effect=fail_main_and_restore):
            ui.MainWindow.save_local_only(self.window)
        archive, = self.path.parent.glob("*.rollback-*.bak")
        self.assertIn(str(archive), self.messages.critical.call_args.args[2])
        self.assertEqual(archive.read_bytes(), old)
        self.assertEqual(self.path.read_bytes(), b'{"pages":{},"version":2}')
        self.assertEqual(backup.read_bytes(), self.path.read_bytes())
        self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.messages.information.assert_not_called()

    def load_incomplete(self, cfg, field):
        original = json.dumps(cfg, ensure_ascii=False).encode("utf-8")
        self.path.write_bytes(original)
        profile = ui.load_for_editor(self.path)
        self.assertEqual(profile.status, ui.storage.LoadStatus.INCOMPLETE)
        self.assertEqual(profile.config, cfg)
        self.assertIn(field, self.messages.warning.call_args.args[2])
        self.assertEqual(self.path.read_bytes(), original)
        self.window.cfg = profile.config
        self.window.config_hash = profile.digest
        self.window.ip_input.text.return_value = cfg.get("pc_ip", "192.168.15.56")
        return original

    def test_open_empty_ip(self):
        self.load_incomplete({"pages": {}, "pc_ip": ""}, "pc_ip")

    def test_open_empty_url(self):
        self.load_incomplete({"pages": {"p2": {"b4": {"type": "open_url", "url": ""}}}}, "url")

    def test_open_empty_path(self):
        self.load_incomplete({"pages": {"p2": {"b4": {"type": "open_app", "path": ""}}}}, "path")

    def test_open_empty_hotkey(self):
        self.load_incomplete({"pages": {"p2": {"b4": {"type": "hotkey", "keys": []}}}}, "keys")

    def test_multiple_issues_block_save_and_export(self):
        cfg = {"pc_ip": "incompleto", "pages": {
            "p1": {"b4": {"type": "open_app", "path": "."}},
            "p3": {"b10": {"type": "hotkey", "keys": ["Ctrl", " "]},
                   "b15": {"type": "open_url", "url": ""}},
        }}
        original = self.load_incomplete(cfg, "pc_ip")
        for label in ("Página 1, botão 4 — preencha o campo path",
                      "Página 3, botão 10 — keys", "Página 3, botão 15 — preencha o campo url"):
            self.assertIn(label, self.messages.warning.call_args.args[2])
        ui.MainWindow.save_local_only(self.window)
        self.window.ip_input.text.return_value = "127.0.0.1"
        ui.MainWindow.send_to_switch(self.window)
        self.assertEqual(self.messages.critical.call_count, 2)
        self.dialog.getExistingDirectory.assert_not_called()
        self.messages.information.assert_not_called()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_correct_one_button_preserves_profile(self):
        cfg = {"extra": {"label": "Página"}, "pages": {"p1": {
            "b1": {"type": "hotkey", "keys": ["Ctrl", "+"]},
            "b2": {"type": "open_url", "url": "", "custom": [1, 2], "icon": "icons/url.png"},
            "b3": {"type": "goto_page", "page": 2},
        }}}
        original = self.load_incomplete(cfg, "Página 1, botão 2")
        self.assertNotIn("botão 1", self.messages.warning.call_args.args[2])
        editor = Mock(original_icon="icons/url.png")
        editor.type_combo.currentText.return_value = "open_url"
        editor.icon_path.text.return_value = editor.original_icon
        editor.url.text.return_value = "https://example.com"
        ui.EditSlotDialog.on_save(editor)
        ui.set_slot(self.window.cfg, 1, 2, editor.result_slot)
        ui.MainWindow.save_local_only(self.window)
        cfg["pages"]["p1"]["b2"]["url"] = "https://example.com"
        self.assertEqual(json.loads(self.path.read_bytes()), cfg)
        self.assertEqual(ui.storage.load_config(self.path).digest, self.window.config_hash)
        archive, = self.path.parent.glob("config.incomplete-*.json")
        self.assertEqual(archive.read_bytes(), original)
        self.assertFalse(ui.storage.backup_path(self.path).exists())

    def test_repair_preserves_optional_icon(self):
        for icon in (None, r"icons\antigo.png", "C:/antigo.png"):
            with self.subTest(icon=icon), patch.object(ui, "import_icon") as copy:
                editor = Mock(original_icon=icon)
                editor.icon_path.text.return_value = icon or ""
                editor.type_combo.currentText.return_value = "open_url"
                editor.url.text.return_value = "https://example.com"
                ui.EditSlotDialog.on_save(editor)
                copy.assert_not_called()
                self.assertEqual("icon" in editor.result_slot, icon is not None)
                self.assertEqual(editor.result_slot.get("icon"), icon)

    def test_repair_keeps_valid_backup(self):
        self.prepare_backup()
        self.prompt.return_value = "edit"
        original = b'{"pc_ip":"","pages":{}}'
        self.path.write_bytes(original)
        profile = ui.load_for_editor(self.path)
        self.prompt.assert_called_once()
        self.window.cfg = profile.config
        self.window.config_hash = profile.digest
        self.window.ip_input.text.return_value = "127.0.0.1"
        ui.MainWindow.save_local_only(self.window)
        self.assertEqual(ui.storage.load_config(self.path).config["pc_ip"], "127.0.0.1")
        self.assertEqual(self.backup.read_bytes(), self.good)
        archive, = self.path.parent.glob("config.incomplete-*.json")
        self.assertEqual(archive.read_bytes(), original)

    def test_recover_incomplete_by_choice(self):
        self.prepare_backup()
        original = b'{"pc_ip":"","pages":{}}'
        self.path.write_bytes(original)
        profile = ui.load_for_editor(self.path)
        self.prompt.assert_called_once()
        self.assertEqual(profile.config, json.loads(self.good))
        self.assertEqual(self.backup.read_bytes(), self.good)
        archive, = self.path.parent.glob("config.incomplete-*.json")
        self.assertEqual(archive.read_bytes(), original)

    def test_incomplete_backup_cannot_restore(self):
        self.prepare_backup()
        self.backup.write_bytes(b'{"pc_ip":"","pages":{}}')
        self.path.write_bytes(b"{")
        self.assertIsNone(ui.load_for_editor(self.path))
        self.prompt.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_incomplete_copy_failure_blocks_repair(self):
        original = self.load_incomplete({"pc_ip": "", "pages": {}}, "pc_ip")
        self.window.ip_input.text.return_value = "127.0.0.1"
        with patch.object(ui.storage, "_publish_new", side_effect=PermissionError()):
            ui.MainWindow.save_local_only(self.window)
        self.assertEqual(self.path.read_bytes(), original)
        self.messages.critical.assert_called_once()
        self.messages.information.assert_not_called()

    def test_incomplete_dialog_defaults_to_edit(self):
        self.path.write_bytes(b'{"pages":{},"pc_ip":""}')
        result = ui.storage.load_config(self.path)
        dialog = self.messages.return_value
        edit, recover, retry, cancel = Mock(), Mock(), Mock(), Mock()
        dialog.addButton.side_effect = [edit, recover, retry, cancel]
        dialog.clickedButton.return_value = edit
        self.assertEqual(ui.ask_recovery(self.path, result), "edit")
        dialog.setDefaultButton.assert_called_once_with(edit)
        dialog.setEscapeButton.assert_called_once_with(cancel)

    def test_unsafe_structure_not_editable_even_with_invalid_ip(self):
        for invalid in (b'{"pc_ip":"","pages":{"p1":{"b1":{"type":"hotkey","keys":[1]}}}}',
                        b'{"pc_ip":"","pages":{},"pages":{}}', b'{"pc_ip":"",'):
            with self.subTest(data=invalid):
                self.path.write_bytes(invalid)
                self.assertIsNone(ui.load_for_editor(self.path))
                self.assertEqual(self.path.read_bytes(), invalid)
        self.messages.warning.assert_not_called()

    def prepare_backup(self):
        self.backup = self.path.with_name("config.json.bak")
        self.good = b'{"pages":{"p1":{}},"current_page":1}\r\n'
        self.backup.write_bytes(self.good)
        self.prompt = self.enterContext(patch.object(ui, "ask_recovery", return_value="recover"))

    def test_recover_corrupt(self):
        self.prepare_backup()
        damaged = b"\xff{"
        self.path.write_bytes(damaged)
        restored = ui.load_for_editor(self.path)
        self.prompt.assert_called_once()
        self.assertEqual(restored.config, json.loads(self.good))
        self.assertEqual(restored.digest, ui.storage.load_config(self.path).digest)
        self.assertEqual(self.path.read_bytes(), self.good)
        self.assertEqual(self.backup.read_bytes(), self.good)
        archives = list(self.path.parent.glob("config.corrupted-*.json"))
        self.assertEqual(len(archives), 1)
        self.assertRegex(archives[0].name, r"^config\.corrupted-\d{8}-\d{6}-[a-f0-9]+\.json$")
        self.assertEqual(archives[0].read_bytes(), damaged)

    def test_recover_missing(self):
        self.prepare_backup()
        restored = ui.load_for_editor(self.path)
        self.prompt.assert_called_once()
        self.assertEqual(restored.config, json.loads(self.good))
        self.assertEqual(self.path.read_bytes(), self.good)
        self.assertEqual(self.backup.read_bytes(), self.good)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, self.backup})

    def test_recover_empty_and_invalid(self):
        self.prepare_backup()
        for original in (b"", b'{"pages":[]}'):
            self.path.write_bytes(original)
            self.assertEqual(ui.load_for_editor(self.path).config, json.loads(self.good))
        archives = list(self.path.parent.glob("config.corrupted-*.json"))
        self.assertCountEqual([p.read_bytes() for p in archives], [b"", b'{"pages":[]}'])
        self.assertEqual(self.backup.read_bytes(), self.good)

    def test_cancel_recovery(self):
        self.prepare_backup()
        self.prompt.return_value = "cancel"
        self.path.write_bytes(b"{")
        self.assertIsNone(ui.load_for_editor(self.path))
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.backup.read_bytes(), self.good)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, self.backup})

    def test_recovery_dialog_choices(self):
        dialog = self.messages.return_value
        recover, retry, cancel = Mock(), Mock(), Mock()
        result = ui.storage.load_config(self.path)
        for clicked, expected in ((recover, "recover"), (retry, "retry"),
                                  (cancel, "cancel"), (None, "cancel")):
            with self.subTest(expected=expected):
                dialog.addButton.side_effect = [recover, retry, cancel]
                dialog.clickedButton.return_value = clicked
                self.assertEqual(ui.ask_recovery(self.path, result), expected)
                dialog.setDefaultButton.assert_called_with(cancel)
                dialog.setEscapeButton.assert_called_with(cancel)

    def test_retry_without_restore(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")

        def repaired(path, result):
            path.write_bytes(b'{"pages":{}}')
            return "retry"

        self.prompt.side_effect = repaired
        self.assertEqual(ui.load_for_editor(self.path).config, {"pages": {}})
        self.assertEqual(self.backup.read_bytes(), self.good)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, self.backup})

    def test_invalid_main_and_backup(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")
        self.backup.write_bytes(b"[]")
        self.assertIsNone(ui.load_for_editor(self.path))
        self.prompt.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.backup.read_bytes(), b"[]")
        self.assertIn("Backup", self.messages.critical.call_args.args[2])

    def test_missing_main_invalid_backup(self):
        self.prepare_backup()
        self.backup.write_bytes(b"")
        self.assertIsNone(ui.load_for_editor(self.path))
        self.prompt.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_access_error_never_restores(self):
        self.prepare_backup()
        self.path.write_bytes(b"original")
        for error in (PermissionError(), OSError("leitura")):
            with patch.object(Path, "read_bytes", side_effect=error) as read:
                self.assertIsNone(ui.load_for_editor(self.path))
                read.assert_called_once()
        self.prompt.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"original")

    def test_backup_changed_during_confirmation(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")

        def changed(path, result):
            self.backup.write_bytes(b'{"pages":{}}')
            return "recover"

        self.prompt.side_effect = changed
        self.assertIsNone(ui.load_for_editor(self.path))
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertIn("externa", self.messages.critical.call_args.args[2])

    def test_main_changed_during_confirmation(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")

        def changed(path, result):
            path.write_bytes(b'{"pages":{}}')
            return "recover"

        self.prompt.side_effect = changed
        self.assertIsNone(ui.load_for_editor(self.path))
        self.assertEqual(self.path.read_bytes(), b'{"pages":{}}')
        self.assertEqual(self.backup.read_bytes(), self.good)

    def test_archive_failure(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")
        with patch.object(ui.storage, "_publish_new", side_effect=PermissionError()):
            self.assertIsNone(ui.load_for_editor(self.path))
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.backup.read_bytes(), self.good)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, self.backup})
        self.assertIn("preservar", self.messages.critical.call_args.args[2])

    def test_restore_replace_failure(self):
        self.prepare_backup()
        self.path.write_bytes(b"{")
        with patch.object(ui.storage.os, "replace", side_effect=PermissionError()):
            self.assertIsNone(ui.load_for_editor(self.path))
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.backup.read_bytes(), self.good)
        self.assertEqual([p.read_bytes() for p in self.path.parent.glob("*.corrupted-*")], [b"{"])
        self.assertFalse(list(self.path.parent.glob("*.tmp")))

    def test_session_hash_refresh(self):
        ui.MainWindow.save_local_only(self.window)
        first = self.path.read_bytes()
        self.assertEqual(self.window.config_hash, ui.storage.load_config(self.path).digest)
        self.window.cfg["current_page"] = 3
        ui.MainWindow.save_local_only(self.window)
        self.assertEqual(self.window.config_hash, ui.storage.load_config(self.path).digest)
        self.assertEqual(ui.storage.backup_path(self.path).read_bytes(), first)
        self.messages.critical.assert_not_called()

    def test_conflict_preserves_edits(self):
        ui.MainWindow.save_local_only(self.window)
        initial = self.window.config_hash
        self.window.ip_input.text.return_value = "192.168.1.42"
        self.window.cfg["current_page"] = 4
        self.path.write_bytes(b'{"pages":{}}')
        ui.MainWindow.send_to_switch(self.window)
        self.dialog.getExistingDirectory.assert_not_called()
        self.assertIn("externa", self.messages.critical.call_args.args[2])
        self.assertEqual(self.window.config_hash, initial)
        self.assertEqual(self.window.cfg["current_page"], 4)
        self.assertEqual(self.window.ip_input.text(), "192.168.1.42")
        self.assertEqual(self.path.read_bytes(), b'{"pages":{}}')

    def test_backup_error_visible(self):
        ui.MainWindow.save_local_only(self.window)
        original = self.path.read_bytes()
        self.window.cfg["current_page"] = 5
        with patch.object(ui.storage, "_publish_new", side_effect=PermissionError()):
            ui.MainWindow.save_local_only(self.window)
        self.assertIn("backup", self.messages.critical.call_args.args[2])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.window.cfg["current_page"], 5)
        self.messages.information.assert_called_once()


@unittest.skipUnless(hasattr(ui.QApplication, "instance") and isinstance(ui.QApplication, type),
                     "Requer PySide6 real")
class OffscreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        cls.app = ui.QApplication.instance() or ui.QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("O Qt já está em outro modo")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "config.json"
        self.dest = self.root / "sd"
        self.dest.mkdir()
        self.enterContext(patch.multiple(ui, DEFAULT_CONFIG_PATH=str(self.path), APP_DIR=str(self.root),
                                        ICONS_DIR=str(self.root / "icons"),
                                        ASSETS_DIR=str(self.root / "assets_icons")))
        self.messages = self.enterContext(patch.object(ui, "QMessageBox"))
        self.dialog = self.enterContext(patch.object(ui, "QFileDialog"))
        self.dialog.getExistingDirectory.return_value = str(self.dest)
        self.window = self.make_window()

    def make_window(self):
        window = ui.MainWindow(ui.load_for_editor(self.path))
        self.addCleanup(window.deleteLater)
        return window

    def status(self):
        return self.window.statusBar().currentMessage()

    def close_with(self, option):
        from PySide6.QtGui import QCloseEvent
        dialog = self.messages.return_value
        buttons = [Mock(), Mock(), Mock()]
        dialog.addButton.side_effect = buttons
        dialog.clickedButton.return_value = None if option is None else buttons[option]
        event = QCloseEvent()
        self.window.closeEvent(event)
        if dialog.exec.called:
            dialog.setEscapeButton.assert_called_with(buttons[2])
        return event.isAccepted()

    def test_ip_signal_reversion(self):
        self.assertEqual(self.window.windowTitle(), "Switch Deck Configurator")
        self.window.ip_input.setText("127.0.0.1")
        self.assertTrue(self.window.windowTitle().endswith(" *"))
        self.assertIn("pendentes", self.status())
        self.window.ip_input.setText(ui.DEFAULT_IP)
        self.assertNotIn("*", self.window.windowTitle())

    def test_visual_page_and_save(self):
        self.window.page_buttons[4].click()
        self.assertNotIn("*", self.window.windowTitle())
        self.window.btn_save_local.click()
        self.assertEqual(json.loads(self.path.read_bytes())["current_page"], 5)
        self.assertIn("salva localmente", self.status())
        self.assertTrue(self.close_with(None))
        self.messages.return_value.exec.assert_not_called()

    def test_close_clean(self):
        self.assertTrue(self.close_with(None))
        self.messages.assert_not_called()

    def test_close_save(self):
        self.window.ip_input.setText("127.0.0.1")
        self.assertTrue(self.close_with(0))
        self.assertEqual(json.loads(self.path.read_bytes())["pc_ip"], "127.0.0.1")
        self.assertNotIn("*", self.window.windowTitle())

    def test_close_cancel(self):
        self.window.ip_input.setText("127.0.0.1")
        self.assertFalse(self.close_with(2))
        self.assertEqual(self.window.ip_input.text(), "127.0.0.1")
        self.assertFalse(self.path.exists())

    def test_close_dialog_dismissed(self):
        self.window.ip_input.setText("127.0.0.1")
        self.assertFalse(self.close_with(None))
        self.assertFalse(self.path.exists())

    def test_close_escape(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox
        self.window.ip_input.setText("127.0.0.1")
        event = QCloseEvent()
        with patch.object(ui, "QMessageBox", QMessageBox):
            QTimer.singleShot(0, lambda: QTest.keyClick(self.app.activeModalWidget(), ui.Qt.Key_Escape))
            self.window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(self.path.exists())
        self.assertTrue(self.window.windowTitle().endswith("*"))

    def test_close_failed_save(self):
        self.window.ip_input.setText("invalid")
        self.assertFalse(self.close_with(0))
        self.assertFalse(self.path.exists())
        self.assertIn("*", self.window.windowTitle())
        self.messages.critical.assert_called_once()

    def test_export_and_revert(self):
        self.window.btn_send.click()
        self.assertIn("Exportação concluída", self.status())
        self.window.ip_input.setText("127.0.0.1")
        self.assertIn("não exportadas", self.status())
        self.window.ip_input.setText(ui.DEFAULT_IP)
        self.assertIn("Exportação concluída", self.status())
        self.assertNotIn("Exportação concluída", self.make_window().statusBar().currentMessage())

    def test_cancel_export(self):
        self.dialog.getExistingDirectory.return_value = ""
        self.window.ip_input.setText("127.0.0.1")
        self.window.send_to_switch()
        self.assertIn("cancelada", self.status())
        self.assertIn("*", self.window.windowTitle())
        self.assertFalse(self.path.exists())

    def test_failed_export_after_save(self):
        self.window.send_to_switch()
        exported = self.window.session.exported
        self.window.ip_input.setText("127.0.0.1")
        with patch.object(ui.sd_export, "publish_export", side_effect=ui.sd_export.ExportError("erro")):
            self.window.send_to_switch()
        self.assertEqual(exported, self.window.session.exported)
        self.assertIn("salva localmente", self.status())
        self.assertIn("incompleta", self.status())
        self.assertNotIn("*", self.window.windowTitle())
        self.assertTrue(self.close_with(None))

    def test_profile_for_repair(self):
        self.path.write_bytes(b'{"pc_ip":"","pages":{},"extra":[1]}')
        self.window = self.make_window()
        self.assertIn("para correção", self.status())
        self.assertNotIn("*", self.window.windowTitle())
        self.window.ip_input.setText("127.0.0.1")
        self.window.save_local_only()
        self.assertNotIn("para correção", self.status())
        self.assertEqual(json.loads(self.path.read_bytes())["extra"], [1])

    def prepare_icons(self):
        source = self.root / "photo.png"
        source.write_bytes(b"original")
        self.ref = ui.import_icon(str(source))
        for key in (1, 2):
            ui.set_slot(self.window.cfg, 1, key, {"type": "goto_page", "page": 3, "icon": self.ref})
        self.window.save_local_only()
        source.write_bytes(b"changed")
        return source

    def test_shared_icon_discard(self):
        source = self.prepare_icons()
        before = self.path.read_bytes()
        editor = ui.EditSlotDialog(1, 1, ui.get_slot(self.window.cfg, 1, 1))
        editor.icon_path.setText(str(source))
        editor.on_save()
        with patch.object(ui, "EditSlotDialog", return_value=editor), patch.object(editor, "exec", return_value=ui.QDialog.Accepted):
            self.window.open_editor(self.window.tiles[0])
        self.assertIn("*", self.window.windowTitle())
        self.assertNotEqual(self.ref, editor.result_slot["icon"])
        self.assertEqual(ui.get_slot(self.window.cfg, 1, 2)["icon"], self.ref)
        self.assertTrue(self.close_with(1))
        self.assertEqual(self.path.read_bytes(), before)
        for folder in ("icons", "assets_icons"):
            self.assertEqual((self.root / folder / "photo.png").read_bytes(), b"original")

    def test_cancel_icon_selection(self):
        source = self.prepare_icons()
        editor = ui.EditSlotDialog(1, 1, ui.get_slot(self.window.cfg, 1, 1))
        self.dialog.getOpenFileName.return_value = (str(source), "")
        editor.pick_icon()
        editor.reject()
        for folder in ("icons", "assets_icons"):
            self.assertEqual(len(list((self.root / folder).iterdir())), 1)
        self.assertEqual((self.root / self.ref).read_bytes(), b"original")

    def test_icon_reuse_and_failed_save(self):
        source = self.prepare_icons()
        new = ui.import_icon(str(source))
        self.assertEqual(new, ui.import_icon(str(source)))
        ui.get_slot(self.window.cfg, 1, 1)["icon"] = new
        self.window.refresh_status(check_icons=True)
        with patch.object(ui.storage, "save_config_atomic", side_effect=ui.storage.StorageError("erro")):
            self.window.save_local_only()
        self.assertIn("*", self.window.windowTitle())
        self.assertEqual((self.root / self.ref).read_bytes(), b"original")
        self.assertEqual(json.loads(self.path.read_bytes())["pages"]["p1"]["b1"]["icon"], self.ref)

    def edit_action(self, action, value):
        slot = ui.get_slot(self.window.cfg, 1, 1)
        editor = ui.EditSlotDialog(1, 1, slot)
        editor.type_combo.setCurrentText(action)
        if action == "goto_page":
            editor.goto_page.setValue(value)
        elif action == "hotkey":
            editor.hotkey.setText(value)
        editor.on_save()
        with patch.object(ui, "EditSlotDialog", return_value=editor), \
             patch.object(editor, "exec", return_value=ui.QDialog.Accepted):
            self.window.open_editor(self.window.tiles[0])

    def test_button_create_remove(self):
        self.edit_action("hotkey", "CTRL+[PLUS]")
        self.assertIn("*", self.window.windowTitle())
        self.edit_action("empty", None)
        self.assertNotIn("*", self.window.windowTitle())
        self.assertTrue(self.close_with(None))

    def test_action_reversal(self):
        self.edit_action("goto_page", 3)
        self.window.save_local_only()
        self.edit_action("goto_page", 4)
        self.assertIn("*", self.window.windowTitle())
        self.edit_action("goto_page", 3)
        self.assertNotIn("*", self.window.windowTitle())
        self.edit_action("hotkey", "CTRL+[PLUS]")
        self.window.save_local_only()
        self.edit_action("hotkey", "CTRL+SHIFT+Z")
        self.assertIn("*", self.window.windowTitle())
        self.edit_action("hotkey", "CTRL+[PLUS]")
        self.assertNotIn("*", self.window.windowTitle())

    def test_full_window_no_polling_or_hash_on_typing(self):
        for page in range(1, 11):
            for key in range(1, 16):
                ui.set_slot(self.window.cfg, page, key, {"type": "goto_page", "page": page})
        self.window.page_buttons[9].click()
        self.window.send_to_switch()
        data = json.loads((self.dest / "config.json").read_bytes())
        self.assertEqual(data["current_page"], 10)
        self.assertEqual(sum(map(len, data["pages"].values())), 150)
        with patch.object(ui.sd_export, "_digest") as digest, patch.object(Path, "open") as opened:
            for n in range(50):
                self.window.ip_input.setText(f"127.0.0.{n}")
            self.window.ip_input.setText(ui.DEFAULT_IP)
            digest.assert_not_called()
            opened.assert_not_called()
        self.assertNotIn("*", self.window.windowTitle())
        self.assertIn("Exportação concluída", self.status())

    def test_failed_import_keeps_editor_open(self):
        editor = ui.EditSlotDialog(1, 1, {"type": "goto_page", "page": 3})
        editor.icon_path.setText(str(self.root / "absent.png"))
        editor.on_save()
        self.messages.warning.assert_called_once()
        self.assertNotEqual(editor.result(), ui.QDialog.Accepted)
        self.assertIsNone(editor.result_slot)

    def test_export_renamed_icon_no_hash_per_key(self):
        self.prepare_icons()
        (self.dest / "icons").mkdir()
        (self.dest / self.ref).write_bytes(b"collision")
        self.window.send_to_switch()
        sd = json.loads((self.dest / "config.json").read_bytes())
        self.assertNotEqual(sd["pages"]["p1"]["b1"]["icon"], self.ref)
        self.assertIn("Exportação concluída", self.status())
        with patch.object(ui.sd_export, "_digest") as digest:
            self.window.ip_input.setText("127.0.0.1")
            self.window.ip_input.setText(ui.DEFAULT_IP)
            digest.assert_not_called()
        self.assertIn("Exportação concluída", self.status())
        (self.root / self.ref).write_bytes(b"edited externally")
        self.window.save_local_only()
        self.assertIn("não exportadas", self.status())

    def interrupt_export(self):
        self.window.send_to_switch()
        self.assertIn("Exportação concluída", self.status())
        self.window.ip_input.setText("127.0.0.1")
        with patch.object(ui.sd_export, "_finish", side_effect=OSError("interrompida")):
            self.window.send_to_switch()
        self.assertEqual(json.loads((self.dest / "config.json").read_bytes())["pc_ip"], "127.0.0.1")
        self.assertTrue((self.dest / ui.sd_export.MARKER).exists())
        self.assertNotIn("*", self.window.windowTitle())

    def assert_pending(self):
        self.assertIn("recuperação pendente", self.status().lower())
        self.assertNotIn("Exportação concluída", self.status())

    def test_ux02_revert_and_save_local(self):
        self.interrupt_export()
        self.window.ip_input.setText(ui.DEFAULT_IP)
        self.window.save_local_only()
        self.assertEqual(json.loads(self.path.read_bytes())["pc_ip"], ui.DEFAULT_IP)
        self.assertEqual(json.loads((self.dest / "config.json").read_bytes())["pc_ip"], "127.0.0.1")
        self.assert_pending()
        self.assertNotIn("*", self.window.windowTitle())
        self.assertTrue(self.close_with(None))

    def test_ux02_pending_after_ip_edit(self):
        self.interrupt_export()
        self.assert_pending()
        self.window.ip_input.setText("10.0.0.2")
        self.assert_pending()
        self.assertIn("*", self.window.windowTitle())
        self.window.ip_input.setText(ui.DEFAULT_IP)
        self.assert_pending()
        self.assertIn("*", self.window.windowTitle())

    def test_ux02_pending_after_button_edit(self):
        self.interrupt_export()
        self.edit_action("goto_page", 2)
        self.assert_pending()
        self.assertIn("*", self.window.windowTitle())
        self.edit_action("empty", None)
        self.assert_pending()
        self.assertNotIn("*", self.window.windowTitle())

    def test_ux02_verified_retry(self):
        self.interrupt_export()
        self.window.send_to_switch()
        self.assertIn("Exportação concluída nesta sessão", self.status())
        self.assertNotIn("pendente", self.status())
        self.assertFalse((self.dest / ui.sd_export.MARKER).exists())

    def test_ux02_other_destination(self):
        self.interrupt_export()
        other = self.root / "outro"
        other.mkdir()
        self.dialog.getExistingDirectory.return_value = str(other)
        self.window.send_to_switch()
        self.assert_pending()
        self.assertIn(other.name, self.status())
        self.assertIn(self.dest.name, self.status())
        tooltip = self.window.statusBar().toolTip()
        self.assertIn(str(other.resolve()), tooltip)
        self.assertIn(str(self.dest.resolve()), tooltip)
        self.assertTrue((self.dest / ui.sd_export.MARKER).exists())
        self.dialog.getExistingDirectory.return_value = str(self.dest)
        self.window.send_to_switch()
        self.assertIn("Exportação concluída", self.status())
        self.assertNotIn("pendente", self.status())

    def test_ux02_cancel_preserves_success(self):
        self.window.send_to_switch()
        self.dialog.getExistingDirectory.return_value = ""
        self.window.send_to_switch()
        self.assertIn("cancelada", self.status())
        self.window.save_local_only()
        self.assertIn("Exportação concluída", self.status())

    def test_ux02_cancel_does_not_clear_pending(self):
        self.interrupt_export()
        self.dialog.getExistingDirectory.return_value = ""
        self.window.send_to_switch()
        self.assertIn("cancelada", self.status())
        self.assert_pending()

    def test_ux02_preserved_destination(self):
        self.window.send_to_switch()
        old = (self.dest / "config.json").read_bytes()
        self.window.ip_input.setText("127.0.0.1")
        with patch.object(ui.sd_export, "_publish_config", side_effect=PermissionError()):
            self.window.send_to_switch()
        self.assertEqual((self.dest / "config.json").read_bytes(), old)
        self.assertFalse((self.dest / ui.sd_export.MARKER).exists())
        self.window.ip_input.setText(ui.DEFAULT_IP)
        self.window.save_local_only()
        self.assertIn("Exportação concluída", self.status())

    def test_ux02_uncertain_without_marker(self):
        self.window.send_to_switch()
        with patch.object(ui.sd_export, "publish_export", side_effect=ui.sd_export.ExportError("incerta")):
            self.window.send_to_switch()
        self.window.save_local_only()
        self.assertNotIn("Exportação concluída", self.status())
        self.assertIn("não confirmado", self.status())

    def test_ux02_preserved_external_change(self):
        self.window.send_to_switch()
        target = self.dest / "config.json"
        changed = json.loads(target.read_bytes())
        changed["pc_ip"] = "10.0.0.2"
        target.write_text(json.dumps(changed), encoding="utf-8")
        with patch.object(ui.sd_export, "_publish_config", side_effect=PermissionError()):
            self.window.send_to_switch()
        self.window.save_local_only()
        self.assertEqual(json.loads(target.read_bytes()), changed)
        self.assertNotIn("Exportação concluída", self.status())
        self.assertIn("não confirmado", self.status())

    def test_ux03_local_save_after_export_to_other_destination(self):
        self.interrupt_export()
        other = self.root / "preparo"
        other.mkdir()
        self.dialog.getExistingDirectory.return_value = str(other)
        self.window.btn_send.click()
        self.assertNotIn("não exportadas", self.status())
        self.window.ip_input.setText("10.0.0.2")
        self.assertIn("Alterações locais pendentes", self.status())
        self.window.btn_save_local.click()
        self.assertNotIn("*", self.window.windowTitle())
        self.assertIn("Configuração salva localmente", self.status())
        self.assertIn("Alterações ainda não exportadas", self.status())
        self.assert_pending()
        for folder in (self.dest, other):
            self.assertIn(str(folder.resolve()), self.window.statusBar().toolTip())
        self.assertEqual(json.loads(self.path.read_bytes())["pc_ip"], "10.0.0.2")
        self.assertEqual(json.loads((other / "config.json").read_bytes())["pc_ip"], "127.0.0.1")
        self.window.ip_input.setText("127.0.0.1")
        self.window.btn_save_local.click()
        self.assertNotIn("não exportadas", self.status())
        self.assert_pending()
        self.assertTrue((self.dest / ui.sd_export.MARKER).exists())

    def test_ux02_two_interrupted_destinations(self):
        self.interrupt_export()
        other = self.root / "outro"
        other.mkdir()
        self.dialog.getExistingDirectory.return_value = str(other)
        with patch.object(ui.sd_export, "_finish", side_effect=OSError("interrompida")):
            self.window.send_to_switch()
        self.assertEqual(self.status().count("Recuperação pendente"), 2)
        self.window.send_to_switch()
        self.assertEqual(self.status().count("Recuperação pendente"), 1)
        self.assertTrue((self.dest / ui.sd_export.MARKER).exists())
        self.assertFalse((other / ui.sd_export.MARKER).exists())
