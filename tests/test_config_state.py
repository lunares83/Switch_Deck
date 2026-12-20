"""Comparação lógica da sessão, independente do Qt e do sistema de arquivos."""

import unittest
from pathlib import Path

from source.config_state import DEFAULT_IP, Session


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.slot = {"type": "hotkey", "keys": ["CTRL", "+"], "icon": "icons/a.png"}
        self.cfg = {"pages": {"p1": {"b1": self.slot}}, "extra": {"values": [1]}}
        self.state = Session(self.cfg)

    def test_initial_state(self):
        self.assertEqual(self.state.status(self.cfg), (False, "Configuração carregada"))
        self.assertIsNone(self.state.exported)

    def test_empty_defaults_and_navigation(self):
        self.cfg.update(current_page=6, pc_ip=DEFAULT_IP)
        self.cfg["pages"]["p6"] = {}
        self.assertFalse(self.state.dirty(self.cfg))
        self.cfg["pages"]["p6"]["b3"] = {"type": "goto_page", "page": 5}
        self.assertTrue(self.state.dirty(self.cfg))
        del self.cfg["pages"]["p6"]["b3"]
        self.assertFalse(self.state.dirty(self.cfg))

    def test_hotkey_reversal(self):
        self.slot["keys"][1] = "F"
        self.assertTrue(self.state.dirty(self.cfg))
        self.slot["keys"][1] = "+"
        self.assertFalse(self.state.dirty(self.cfg))

    def test_action_changes(self):
        for action, field, old, new in (("open_url", "url", "https://a", "https://b"),
                                         ("open_app", "path", "a.exe", "b.exe"),
                                         ("goto_page", "page", 2, 3)):
            with self.subTest(action=action):
                self.slot.clear()
                self.slot.update(type=action, **{field: old})
                self.state.save(self.cfg)
                self.slot[field] = new
                self.assertTrue(self.state.dirty(self.cfg))
                self.slot[field] = old
                self.slot["icon"] = ""
                self.assertFalse(self.state.dirty(self.cfg))

    def test_remove_and_restore(self):
        del self.cfg["pages"]["p1"]["b1"]
        self.assertTrue(self.state.dirty(self.cfg))
        self.cfg["pages"]["p1"]["b1"] = self.slot
        self.assertFalse(self.state.dirty(self.cfg))

    def test_nested_metadata(self):
        self.cfg["extra"]["values"][0] = True
        self.assertTrue(self.state.dirty(self.cfg))
        self.state.save(self.cfg)
        self.cfg["extra"]["values"].append("abc")
        self.assertTrue(self.state.dirty(self.cfg))

    def test_export_content_and_reversal(self):
        self.state.save(self.cfg)
        self.state.export(self.cfg, {"icons/a.png": "a"})
        self.slot["icon"] = "icons/b.png"
        self.state.icons["icons/b.png"] = "b"
        self.assertIn("não exportadas", self.state.status(self.cfg)[1])
        self.state.icons["icons/b.png"] = "a"
        dirty, message = self.state.status(self.cfg)
        self.assertTrue(dirty)
        self.assertIn("Exportação concluída", message)
        self.slot["icon"] = "icons/a.png"
        self.assertFalse(self.state.dirty(self.cfg))

    def test_page_only_saved_explicitly(self):
        self.state.save(self.cfg)
        self.state.export(self.cfg, {"icons/a.png": "a"})
        self.cfg["current_page"] = 6
        self.assertIn("Exportação concluída", self.state.status(self.cfg)[1])
        self.state.save(self.cfg)
        self.assertIn("não exportadas", self.state.status(self.cfg)[1])
        self.assertFalse(self.state.dirty(self.cfg))

    def test_pending_survives_save_and_reversal(self):
        dest = (Path("sd"), (1, 2))
        self.state.export(self.cfg, {"icons/a.png": "a"}, dest)
        self.cfg["pc_ip"] = "127.0.0.1"
        self.state.save(self.cfg)
        self.state.interrupted(dest, pending=True)
        self.cfg["pc_ip"] = DEFAULT_IP
        self.assertTrue(self.state.dirty(self.cfg))
        self.state.save(self.cfg)
        dirty, status = self.state.status(self.cfg)
        self.assertFalse(dirty)
        self.assertIn("Recuperação pendente", status)
        self.assertNotIn("Exportação concluída", status)

    def test_same_path_different_device(self):
        first = (Path("sd"), (1, 2))
        second = (Path("sd"), (3, 4))
        self.state.interrupted(first, pending=True)
        self.state.export(self.cfg, {"icons/a.png": "a"}, second)
        self.assertIn("Recuperação pendente", self.state.status(self.cfg)[1])
        self.state.export(self.cfg, {"icons/a.png": "a"}, first)
        self.assertIn("Exportação concluída", self.state.status(self.cfg)[1])

    def test_pending_survives_transient_outcome(self):
        dest = (Path("sd"), (1, 2))
        self.state.interrupted(dest, pending=True)
        self.state.interrupted(dest, pending=False)
        self.state.outcome = "Exportação cancelada"
        self.assertIn("Recuperação pendente", self.state.status(self.cfg)[1])
        self.state.outcome = ""
        self.assertIn("Recuperação pendente", self.state.status(self.cfg)[1])

    def test_ux03_saved_changes_with_pending_destination(self):
        first = (Path("cartao"), (1, 2))
        second = (Path("preparo"), (3, 4))
        hashes = {"icons/a.png": "a"}
        self.state.export(self.cfg, hashes, first)
        self.state.interrupted(first, pending=True)
        self.state.export(self.cfg, hashes, second)
        self.cfg["pc_ip"] = "127.0.0.1"
        self.assertTrue(self.state.dirty(self.cfg))
        self.state.save(self.cfg)
        dirty, status = self.state.status(self.cfg)
        self.assertFalse(dirty)
        self.assertIn("Alterações ainda não exportadas", status)
        self.assertIn("Recuperação pendente em cartao", self.state.destination_labels(full=True))
        self.assertIn("Última exportação verificada em preparo", self.state.destination_labels(full=True))
        self.cfg["pc_ip"] = DEFAULT_IP
        self.state.save(self.cfg)
        self.assertNotIn("não exportadas", self.state.status(self.cfg)[1])
        self.assertIn("Recuperação pendente", self.state.status(self.cfg)[1])

    def test_ux03_no_verified_export(self):
        state = Session(self.cfg, new=True)
        self.assertEqual(state.status(self.cfg), (False, "Nova configuração"))
        state.save(self.cfg)
        state.interrupted((Path("cartao"), (1, 2)), pending=True)
        _, status = state.status(self.cfg)
        self.assertIn("Recuperação pendente", status)
        self.assertNotIn("não exportadas", status)
        self.assertNotIn("verificada", status)

    def test_full_grid(self):
        cfg = {"pages": {f"p{p}": {f"b{b}": {"type": "goto_page", "page": p}
                                   for b in range(1, 16)} for p in range(1, 11)}}
        state = Session(cfg)
        cfg["pages"]["p10"]["b15"]["page"] = 1
        self.assertTrue(state.dirty(cfg))
        cfg["pages"]["p10"]["b15"]["page"] = 10
        self.assertFalse(state.dirty(cfg))
