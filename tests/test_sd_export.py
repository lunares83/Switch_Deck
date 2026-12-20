"""Destinos de preparação isolados. Nenhuma escrita nos perfis de referência."""

import errno
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from source import config_storage as storage
from source import sd_export as sd


def profile(*icons):
    pages = {}
    for index, icon in enumerate(icons):
        page = pages.setdefault(f"p{index // 15 + 1}", {})
        page[f"b{index % 15 + 1}"] = {"type": "hotkey", "keys": ["CTRL", "+"], "icon": icon}
    return {"pages": pages, "current_page": 1, "pc_ip": "127.0.0.1", "extra": [1]}


class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.source = self.base / "PC"
        self.dest = self.base / "preparo"
        self.dest.mkdir()
        self.local = self.source / "icons"
        self.local.mkdir(parents=True)
        self.icon = self.local / "a.png"
        self.icon.write_bytes(b"original")
        self.icons = self.dest / "icons"
        self.target = self.dest / "config.json"
        self.backup = self.dest / "config.json.bak"
        self.cfg = profile("icons/a.png")

    def plan(self):
        return sd.prepare_export(self.source, self.dest, self.cfg)

    def export(self):
        return sd.publish_export(self.plan())

    def check_clean(self, expected_temps=()):
        self.assertEqual(set(self.dest.rglob("*.tmp")), set(expected_temps))
        self.assertFalse((self.dest / sd.MARKER).exists())
        self.assertFalse(list(self.dest.glob("*.lock")))

    def test_first_no_nro(self):
        self.export()
        self.assertEqual(json.loads(self.target.read_bytes()), self.cfg)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")
        self.assertEqual(set(self.dest.iterdir()), {self.target, self.icons})
        self.check_clean()

    def test_update_preserves_previous_icons(self):
        self.export()
        old = self.target.read_bytes()
        self.icon.write_bytes(b"new")
        self.export()
        self.assertEqual(self.backup.read_bytes(), old)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")
        ref = json.loads(self.target.read_bytes())["pages"]["p1"]["b1"]["icon"]
        self.assertTrue(ref.startswith("icons/sd-"))
        self.assertEqual((self.dest / ref).read_bytes(), b"new")
        self.assertEqual(self.cfg, profile("icons/a.png"))
        self.check_clean()

    def test_unchanged(self):
        self.export()
        with patch.object(sd, "_copy") as copy, patch.object(os, "replace") as replace:
            self.export()
        copy.assert_not_called()
        replace.assert_not_called()
        self.assertFalse(self.backup.exists())

    def test_full_grid(self):
        names = [f"icons/tile{i}.png" for i in range(150)]
        for name in names:
            (self.source / name).write_bytes(name.encode())
        self.cfg = profile(*names)
        self.export()
        self.assertEqual(len(list(self.icons.iterdir())), 150)
        self.assertEqual(json.loads(self.target.read_bytes()), self.cfg)

    def test_without_icons(self):
        self.cfg = profile("")
        self.export()
        self.assertEqual(list(self.icons.iterdir()), [])
        self.assertEqual(json.loads(self.target.read_bytes()), self.cfg)

    def test_shared_and_unused(self):
        (self.local / "same.png").write_bytes(b"original")
        (self.local / "unused.png").write_bytes(b"unused")
        self.cfg = profile("icons/a.png", "icons/a.png", "icons/same.png")
        with patch.object(sd, "_copy", wraps=sd._copy) as copy:
            self.export()
        copy.assert_called_once()
        self.assertEqual(list(self.icons.iterdir()), [self.icons / "a.png"])

    def test_all_missing_references(self):
        self.cfg = profile("icons/x.png", "icons/y.png", "icons/x.png")
        with self.assertRaises(sd.ExportError) as caught:
            self.export()
        for button, name in enumerate(("x.png", "y.png", "x.png"), 1):
            self.assertIn(f"Página 1, botão {button} — icons/{name}", str(caught.exception))
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_unreadable_icon(self):
        with patch.object(sd, "_digest", side_effect=PermissionError()):
            with self.assertRaisesRegex(sd.ExportError, "botão 1.*a.png.*Permissão"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_case_collision(self):
        (self.local / "sub").mkdir()
        (self.local / "sub" / "A.PNG").write_bytes(b"different")
        self.cfg = profile(r"icons\a.png", "icons/sub/A.PNG")
        self.export()
        refs = [slot["icon"] for slot in json.loads(self.target.read_bytes())["pages"]["p1"].values()]
        self.assertNotEqual(refs[0].casefold(), refs[1].casefold())
        self.assertEqual([(self.dest / ref).read_bytes() for ref in refs], [b"original", b"different"])

    def test_external_files_untouched(self):
        self.icons.mkdir()
        files = [self.dest / "notes.txt", self.dest / "streamdeck_proto.nro",
                 self.icons / "A.PNG", self.icons / "old.png", self.dest / "old.tmp"]
        for path in files:
            path.write_bytes(b"keep")
        self.export()
        for path in files:
            self.assertEqual(path.read_bytes(), b"keep")
        self.assertEqual(len(list(self.icons.iterdir())), 3)

    def test_reuse_existing(self):
        self.icons.mkdir()
        (self.icons / "A.PNG").write_bytes(b"original")
        with patch.object(sd, "_copy") as copy:
            self.export()
        copy.assert_not_called()
        self.assertEqual(json.loads(self.target.read_bytes()), profile("icons/A.PNG"))

    def test_reject_paths(self):
        for ref in ("icons/../a.png", "icons//a.png", "C:/a.png", "/icons/a.png",
                    "icons/a.png:extra", "icons/NUL.png", "icons/.. /a.png", "other/a.png"):
            with self.subTest(ref=ref), self.assertRaises(sd.ExportError):
                self.cfg = profile(ref)
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_reuse_different_filename(self):
        self.icons.mkdir()
        (self.icons / "other.png").write_bytes(b"original")
        with patch.object(sd, "_copy") as copy:
            self.export()
        copy.assert_not_called()
        self.assertEqual(json.loads(self.target.read_bytes()), profile("icons/other.png"))
        self.assertEqual(self.cfg, profile("icons/a.png"))

    def test_metadata_type_change(self):
        self.export()
        self.cfg["extra"] = [True]
        self.export()
        self.assertIs(json.loads(self.target.read_bytes())["extra"][0], True)
        self.assertIs(type(json.loads(self.backup.read_bytes())["extra"][0]), int)

    def test_foreign_marker(self):
        marker = self.dest / sd.MARKER
        marker.write_bytes(b'{"switchdeck":1}')
        with self.assertRaisesRegex(sd.ExportError, "pendente"):
            self.export()
        self.assertEqual(marker.read_bytes(), b'{"switchdeck":1}')
        self.assertEqual(list(self.dest.iterdir()), [marker])

    def test_changed_backup(self):
        self.export()
        self.cfg["extra"] = [2]
        plan = self.plan()
        self.backup.write_bytes(b'{"pages":{}}')
        with self.assertRaisesRegex(sd.ExportError, "externa"):
            sd.publish_export(plan)
        self.assertEqual(self.backup.read_bytes(), b'{"pages":{}}')
        self.assertEqual(json.loads(self.target.read_bytes())["extra"], [1])

    def test_replaced_icon_folder(self):
        self.export()
        plan = self.plan()
        identity = sd._identity
        with patch.object(sd, "_identity", lambda p: (-1, -1) if p == self.icons else identity(p)):
            with self.assertRaisesRegex(sd.ExportError, "substituída"):
                sd.publish_export(plan)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")
        self.check_clean()

    def test_reject_alias(self):
        with patch.object(Path, "is_junction", lambda p: p.name == "icons"):
            with self.assertRaisesRegex(sd.ExportError, "junção"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_protected_directories(self):
        versions = self.base / "Versions"
        child = versions / "V_1.0"
        child.mkdir(parents=True)
        for dest in (self.source, self.local, versions, child, self.base / "absent"):
            with self.subTest(dest=dest), self.assertRaises(sd.ExportError):
                sd.prepare_export(self.source, dest, self.cfg)
        self.assertEqual(list(child.iterdir()), [])

    def test_invalid_profiles(self):
        for cfg in ({"pages": []}, {"pages": {"1": {}}}, {"pages": {}, "pc_ip": ""}):
            with self.subTest(cfg=cfg), self.assertRaises(sd.ExportError):
                sd.prepare_export(self.source, self.dest, cfg)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_insufficient_space(self):
        with patch.object(shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(sd.ExportError, "Espaço insuficiente"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_access_denied(self):
        with patch.object(os, "access", return_value=False):
            with self.assertRaisesRegex(sd.ExportError, "permissão"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_read_only(self):
        with patch.object(tempfile, "NamedTemporaryFile", side_effect=OSError(errno.EROFS, "readonly")):
            with self.assertRaisesRegex(sd.ExportError, "protegido"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_temp_creation_failure(self):
        with patch.object(tempfile, "NamedTemporaryFile", side_effect=PermissionError()):
            with self.assertRaisesRegex(sd.ExportError, "Permissão"):
                self.export()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_copy_interrupted(self):
        self.export()
        old = self.target.read_bytes()
        self.icon.write_bytes(b"update")
        with patch.object(shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaisesRegex(sd.ExportError, "Espaço") as caught:
                self.export()
        self.assertTrue(caught.exception.preserved)
        self.assertEqual(self.target.read_bytes(), old)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")
        self.check_clean()

    def test_bad_copy(self):
        with patch.object(shutil, "copyfileobj", side_effect=lambda src, dest, size: dest.write(b"bad")):
            with self.assertRaisesRegex(sd.ExportError, "integridade"):
                self.export()
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.icons.iterdir()), [])
        self.check_clean()

    def test_removal_and_resume(self):
        self._removal_and_resume(os.name != "nt")

    def test_interrupted_link(self):
        with patch.object(storage, "_publish_new", side_effect=os.link):
            self._removal_and_resume(True)

    def test_interrupted_rename(self):
        with patch.object(storage, "_publish_new", side_effect=os.rename):
            self._removal_and_resume(False)

    def _removal_and_resume(self, linked):
        self.export()
        self.icon.write_bytes(b"updated")
        plan = self.plan()
        identity = sd._identity

        def interrupted(path):
            if list(self.icons.glob("sd-*.png")):
                raise OSError(errno.ENODEV, "removed")
            return identity(path)

        with patch.object(sd, "_identity", side_effect=interrupted):
            with self.assertRaises(sd.ExportError) as caught:
                sd.publish_export(plan)
        self.assertTrue(caught.exception.pending)
        self.assertTrue((self.dest / sd.MARKER).exists())
        self.assertEqual(json.loads(self.target.read_bytes()), self.cfg)
        published, = self.icons.glob("sd-*.png")
        temps = list(self.icons.glob(".switchdeck-*.tmp"))
        self.assertEqual(len(temps), int(linked))
        if linked:
            self.assertTrue(temps[0].samefile(published))
        with patch.object(sd, "_copy") as copy:
            self.assertTrue(self.export())
        copy.assert_not_called()
        self.check_clean(temps)
        self.assertEqual(published.read_bytes(), b"updated")
        if linked:
            self.assertTrue(temps[0].samefile(published))

    def _interrupt_publication(self, corrupt=True):
        publish = sd._publish_config

        def interrupt(plan, target):
            digest = publish(plan, target)
            if corrupt:
                plan.icons[0].destination.write_bytes(b"external")
                return digest
            raise OSError(errno.ENODEV, "removed")

        with patch.object(sd, "_publish_config", side_effect=interrupt):
            with self.assertRaises(sd.ExportError) as caught:
                self.export()
        self.assertTrue(caught.exception.pending)
        self.assertTrue((self.dest / sd.MARKER).is_file())
        return self.dest / json.loads(self.target.read_bytes())["pages"]["p1"]["b1"]["icon"]

    def _change_icon(self, name="b.png"):
        self.export()
        self.original = self.target.read_bytes()
        (self.local / name).write_bytes(b"replacement")
        self.cfg = profile("icons/" + name)

    def _check_backup(self):
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")

    def _check_repaired(self):
        self.assertTrue(self.export())
        self._check_backup()
        path = self.dest / json.loads(self.target.read_bytes())["pages"]["p1"]["b1"]["icon"]
        self.assertEqual(path.read_bytes(), b"replacement")
        self.check_clean()
        return path

    def test_recover_new_icon(self):
        self._change_icon()
        broken = self._interrupt_publication()
        self.assertEqual(broken.name, "b.png")
        self._check_repaired()
        self.assertEqual(broken.read_bytes(), b"external")
        self.assertEqual(self.cfg, profile("icons/b.png"))

    def test_recover_hashed_icon(self):
        self._change_icon("a.png")
        broken = self._interrupt_publication()
        self.assertEqual(broken.name, f"sd-{sd._digest(self.icon)}.png")
        self.assertEqual(self._check_repaired().name, broken.stem + "-1.png")
        self.assertEqual(broken.read_bytes(), b"external")
        self.assertEqual(self.cfg, profile("icons/a.png"))

    def test_multiple_collisions(self):
        self._change_icon("a.png")
        broken = self._interrupt_publication()
        occupied = [self.icons / f"{broken.stem.upper()}-{i}.PNG" for i in (1, 2)]
        for path in occupied:
            path.write_bytes(b"other")
        self.assertEqual(self._check_repaired().name, broken.stem + "-3.png")
        for path in occupied:
            self.assertEqual(path.read_bytes(), b"other")

    def test_reuse_numbered_icon(self):
        self._change_icon("a.png")
        broken = self._interrupt_publication()
        existing = self.icons / (broken.stem + "-7.png")
        existing.write_bytes(b"replacement")
        with patch.object(sd, "_copy") as copy:
            self.assertEqual(self._check_repaired(), existing)
        copy.assert_not_called()

    def test_backup_icon_tampered(self):
        self._change_icon()
        self._interrupt_publication()
        (self.icons / "a.png").write_bytes(b"modified")
        paths = [self.backup, self.target, self.dest / sd.MARKER, self.icons / "a.png"]
        before = [p.read_bytes() for p in paths]
        with self.assertRaisesRegex(sd.ExportError, "reserva") as caught:
            self.export()
        self.assertTrue(caught.exception.pending)
        self.assertEqual([p.read_bytes() for p in paths], before)

    def test_missing_backup_icon(self):
        self._change_icon()
        self._interrupt_publication()
        (self.icons / "a.png").unlink()
        with self.assertRaisesRegex(sd.ExportError, "a.png"):
            self.export()
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_backup_json_changed_while_pending(self):
        self._change_icon()
        self._interrupt_publication()
        self.backup.write_bytes(b'{"pages":{}}')
        with self.assertRaisesRegex(sd.ExportError, "backup"):
            self.export()
        self.assertEqual(self.backup.read_bytes(), b'{"pages":{}}')

    def test_backup_icon_lost_after_preflight(self):
        self._change_icon()
        self._interrupt_publication()
        plan = self.plan()
        marker = self.dest / sd.MARKER
        before = self.target.read_bytes(), marker.read_bytes()
        (self.icons / "a.png").unlink()
        with self.assertRaisesRegex(sd.ExportError, "reserva") as caught:
            sd.publish_export(plan)
        self.assertTrue(caught.exception.pending)
        self.assertEqual((self.target.read_bytes(), marker.read_bytes()), before)
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_interruption_after_json(self):
        self._change_icon()
        self._interrupt_publication(corrupt=False)
        with patch.object(sd, "_publish_config") as publish:
            self._check_repaired()
        publish.assert_not_called()

    def test_consecutive_failures(self):
        self._change_icon("a.png")
        first = self._interrupt_publication()
        with patch.object(shutil, "copyfileobj", side_effect=PermissionError()):
            with self.assertRaises(sd.ExportError) as caught:
                self.export()
        self.assertTrue(caught.exception.pending)
        self._check_backup()
        second = self._interrupt_publication()
        self._check_backup()
        self.assertEqual(self._check_repaired().name, first.stem + "-2.png")
        self.assertEqual(first.read_bytes(), b"external")
        self.assertEqual(second.read_bytes(), b"external")

    def test_legacy_marker(self):
        self._change_icon()
        self._interrupt_publication()
        marker = self.dest / sd.MARKER
        record = json.loads(marker.read_bytes())
        for key in ("icons", "backup", "keep"):
            del record[key]
        record["switchdeck"] = 1
        marker.write_text(json.dumps(record), encoding="utf-8")
        self._check_repaired()

    def test_name_limits(self):
        digest = sd._digest(self.icon)
        occupied = {"a.png", f"sd-{digest}.png"}
        occupied.update(f"sd-{digest}-{i}.png" for i in range(1, 1000))
        with self.assertRaises(sd.ExportError):
            sd._free_name(self.icons, self.icon, digest, occupied)
        with self.assertRaises(sd.ExportError):
            sd._free_name(self.icons / ("x" * 220), self.icon, digest, {"a.png"})

    def test_source_changed_before_reuse(self):
        self.export()
        self.cfg["extra"] = [2]
        plan = self.plan()
        self.icon.write_bytes(b"edited")
        with self.assertRaisesRegex(sd.ExportError, "externa"):
            sd.publish_export(plan)
        self.assertEqual(json.loads(self.target.read_bytes())["extra"], [1])
        self.check_clean()

    def test_final_verification_and_retry(self):
        save = storage._save_locked

        def interfere(*args, **kwargs):
            digest = save(*args, **kwargs)
            (self.icons / "a.png").write_bytes(b"external")
            return digest

        with patch.object(storage, "_save_locked", side_effect=interfere):
            with self.assertRaises(sd.ExportError) as caught:
                self.export()
        self.assertTrue(caught.exception.pending)
        self.assertTrue((self.dest / sd.MARKER).exists())
        self.assertTrue(self.export())
        ref = json.loads(self.target.read_bytes())["pages"]["p1"]["b1"]["icon"]
        self.assertEqual((self.dest / ref).read_bytes(), b"original")
        self.assertEqual((self.icons / "a.png").read_bytes(), b"external")
        self.check_clean()

    def test_swapped_destination(self):
        plan = self.plan()
        with patch.object(sd, "_identity", return_value=(-1, -1)):
            with self.assertRaises(sd.ExportError) as caught:
                sd.publish_export(plan)
        self.assertTrue(caught.exception.pending)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_json_publish_failure(self):
        self.export()
        old = self.target.read_bytes()
        self.icon.write_bytes(b"changed")
        with patch.object(os, "replace", side_effect=OSError(errno.EBUSY, "busy")):
            with self.assertRaisesRegex(sd.ExportError, "em uso"):
                self.export()
        self.assertEqual(self.target.read_bytes(), old)
        self.assertEqual(self.backup.read_bytes(), old)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"original")
        self.assertTrue(self.export())
        self.check_clean()

    def test_concurrent_json(self):
        self.export()
        plan = self.plan()
        self.target.write_bytes(b'{"pages":{}}')
        with self.assertRaisesRegex(sd.ExportError, "externa"):
            sd.publish_export(plan)
        self.assertEqual(self.target.read_bytes(), b'{"pages":{}}')

    def test_rollback_existing_backup(self):
        self.export()
        self.cfg["extra"] = [2]
        self.export()
        old = self.target.read_bytes(), self.backup.read_bytes()
        self.cfg["extra"] = [3]
        replace = os.replace

        def fail_main(src, dst):
            if dst == self.target:
                raise PermissionError()
            replace(src, dst)

        with patch.object(os, "replace", side_effect=fail_main):
            with self.assertRaises(sd.ExportError) as caught:
                self.export()
        self.assertTrue(caught.exception.preserved)
        self.assertEqual((self.target.read_bytes(), self.backup.read_bytes()), old)
        self.check_clean()

    def test_cooperative_lock(self):
        with storage._writer_lock(self.target):
            with self.assertRaises(sd.ExportError):
                self.export()
        self.assertFalse(self.target.exists())

    def test_concurrent_icon(self):
        plan = self.plan()
        self.icons.mkdir()
        (self.icons / "a.png").write_bytes(b"third party")
        with self.assertRaises(sd.ExportError):
            sd.publish_export(plan)
        self.assertEqual((self.icons / "a.png").read_bytes(), b"third party")
        self.assertFalse(self.target.exists())

    def test_historical_copies(self):
        versions = Path(__file__).resolve().parents[1] / "Versions"
        originals = list(versions.rglob("config.json"))
        self.assertEqual(len(originals), 5)
        for i, original in enumerate(originals):
            with self.subTest(profile=original):
                src, dst = self.base / f"src{i}", self.base / f"dst{i}"
                dst.mkdir()
                shutil.copytree(original.parent / "icons", src / "icons")
                shutil.copyfile(original, src / "config.json")
                cfg = json.loads((src / "config.json").read_bytes())
                sd.publish_export(sd.prepare_export(src, dst, cfg))
                self.assertEqual(json.loads((dst / "config.json").read_bytes()), cfg)
