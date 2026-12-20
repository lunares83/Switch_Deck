"""Integração sem iniciar QApplication, abrir janelas ou usar o SD real."""

import json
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
        self.window = Mock(cfg_path=str(self.path), cfg=ui.empty_config())
        self.window.ip_input.text.return_value = "127.0.0.1"

    def test_first_use(self):
        self.assertEqual(ui.load_for_editor(self.path), ui.empty_config())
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
        with patch.object(Path, "read_text", side_effect=[PermissionError(), self.path.read_text()]):
            self.assertEqual(ui.load_for_editor(self.path), {"pages": {"p1": {}}})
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
        with patch.object(Path, "read_text", side_effect=[OSError(), PermissionError()]):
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
        cfg = ui.load_for_editor(self.path)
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
        ui.set_slot(edited, 1, 1, {"type": "hotkey", "keys": ["B"]})
        self.assertTrue(ui.save_config(self.path, edited))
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
        self.assertTrue(ui.save_config(self.path, cfg))
        self.assertEqual(ui.get_slot(ui.load_for_editor(self.path), 1, 1), {
            "type": "hotkey", "keys": ["CTRL", "+"], "icon": "",
            "label": "Zoom", "extra": {"v": 1},
        })

    def test_numeric_profile_local_roundtrip(self):
        self.path.write_bytes(b'{"pages":{"1":{"2":{"type":"hotkey","keys":["CTRL","+"]}}}}')
        self.window.cfg = ui.load_for_editor(self.path)
        ui.set_slot(self.window.cfg, 1, 3, {"type": "goto_page", "page": 2})
        ui.MainWindow.save_local_only(self.window)
        saved = ui.load_for_editor(self.path)
        self.assertEqual(saved["pages"], {"1": {
            "2": {"type": "hotkey", "keys": ["CTRL", "+"]},
            "3": {"type": "goto_page", "page": 2},
        }})

    def test_block_numeric_export_before_writes(self):
        original = b'{"pages":{"1":{"1":{"type":"goto_page","page":2}}}}'
        self.path.write_bytes(original)
        self.window.cfg = ui.load_for_editor(self.path)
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
