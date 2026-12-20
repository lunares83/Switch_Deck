import os
from copy import deepcopy
import sys
import re
from pathlib import Path

if __package__:
    from .config_state import DEFAULT_IP, Session
    from . import config_storage as storage
    from . import sd_export
else:
    from config_state import DEFAULT_IP, Session
    import config_storage as storage
    import sd_export

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget
)

# --- CORREÇÃO DE DIRETÓRIO PARA EXECUTÁVEL (PORTABLE) ---
if getattr(sys, 'frozen', False):
    # Se rodando como .exe, o diretório base é onde o executável está
    APP_DIR = os.path.dirname(sys.executable)
else:
    # Se rodando como script .py normal
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_CONFIG_PATH = os.path.join(APP_DIR, "config.json")
ASSETS_DIR = os.path.join(APP_DIR, "assets_icons")
ICONS_DIR = os.path.join(APP_DIR, "icons")

COLS, ROWS, MAX_PAGES = storage.COLS, storage.ROWS, storage.MAX_PAGES

def ensure_dirs():
    os.makedirs(ASSETS_DIR, exist_ok=True)
    os.makedirs(ICONS_DIR, exist_ok=True)

def empty_config():
    return {"pc_ip": DEFAULT_IP, "current_page": 1, "pages": {}}

LOAD_ERRORS = {
    storage.LoadStatus.MISSING: "O arquivo de configuração não foi encontrado.",
    storage.LoadStatus.EMPTY: "O arquivo de configuração está vazio.",
    storage.LoadStatus.CORRUPT: "O arquivo não contém JSON válido em UTF-8.",
    storage.LoadStatus.INVALID: "A estrutura do perfil é inválida.",
    storage.LoadStatus.INCOMPLETE: "Corrija os campos indicados antes de salvar ou exportar.",
    storage.LoadStatus.PERMISSION_DENIED: "Sem permissão para ler a configuração.",
    storage.LoadStatus.READ_ERROR: "Falha ao ler a configuração. Verifique o arquivo e o dispositivo.",
}


def ask_recovery(path, result):
    dialog = QMessageBox()
    dialog.setWindowTitle("Recuperação de configuração")
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(f"{LOAD_ERRORS[result.status]}\n{path}\n{result.detail}")
    incomplete = result.status == storage.LoadStatus.INCOMPLETE
    dialog.setInformativeText(
        "Há um backup válido. Você pode editar o perfil atual ou recuperar o backup. "
        "O original será preservado em uma cópia datada antes da substituição."
        if incomplete else
        "Foi encontrado um backup válido. Deseja recuperá-lo? "
        "Se houver um arquivo danificado, uma cópia datada será preservada antes da restauração."
    )
    edit = dialog.addButton("Abrir para corrigir", QMessageBox.ActionRole) if incomplete else None
    recover = dialog.addButton("Recuperar backup", QMessageBox.AcceptRole)
    retry = dialog.addButton("Tentar novamente", QMessageBox.ActionRole)
    cancel = dialog.addButton("Cancelar", QMessageBox.RejectRole)
    dialog.setDefaultButton(edit if incomplete else cancel)
    dialog.setEscapeButton(cancel)
    dialog.exec()
    clicked = dialog.clickedButton()
    if incomplete and clicked is edit:
        return "edit"
    if clicked is recover:
        return "recover"
    return "retry" if clicked is retry else "cancel"


def load_for_editor(path):
    """Mantém o hash dos mesmos bytes que originaram os dados exibidos."""
    while True:
        result = storage.load_config(path)
        if result.status == storage.LoadStatus.VALID:
            return result
        message = f"{LOAD_ERRORS[result.status]}\n{path}\n{result.detail}"
        if result.status in storage.RECOVERABLE:
            backup = storage.load_config(storage.backup_path(path))
            if result.status == backup.status == storage.LoadStatus.MISSING:
                return storage.LoadResult(storage.LoadStatus.MISSING, empty_config())
            if backup.status == storage.LoadStatus.VALID:
                choice = ask_recovery(path, result)
                if choice == "edit" and result.status == storage.LoadStatus.INCOMPLETE:
                    return result
                if choice == "retry":
                    continue
                if choice != "recover":
                    return None
                try:
                    return storage.restore_backup(path, result, backup)
                except storage.StorageError as exc:
                    message = f"Não foi possível recuperar o perfil.\n{path}\n{exc}"
            elif result.status == storage.LoadStatus.INCOMPLETE:
                if backup.status != storage.LoadStatus.MISSING:
                    message += f"\n\nBackup: {LOAD_ERRORS[backup.status]} {backup.detail}"
                QMessageBox.warning(None, "Perfil aberto para correção", message)
                return result
            else:
                message += f"\nBackup ({storage.backup_path(path)}): {LOAD_ERRORS[backup.status]} {backup.detail}"
        message += "\n\nCorrija o problema e tente novamente ou cancele para sair."
        choice = QMessageBox.critical(None, "Não foi possível abrir o perfil", message,
                                      QMessageBox.Retry | QMessageBox.Cancel, QMessageBox.Cancel)
        if choice != QMessageBox.Retry:
            return None


def save_config(path, cfg, expected_hash):
    try:
        return storage.save_config_atomic(path, cfg, expected_hash=expected_hash)
    except storage.StorageError as exc:
        QMessageBox.critical(None, "Não foi possível salvar",
                             f"{path}\n{exc}\nSuas edições continuam no Configurator.")
        return None


def local_candidate(window):
    candidate = window.cfg.copy()
    ip = window.ip_input.text()
    if ip != candidate.get("pc_ip", DEFAULT_IP):
        candidate["pc_ip"] = ip.strip()
    return candidate


def save_local(window, candidate=None):
    if candidate is None:
        candidate = local_candidate(window)
    digest = save_config(window.cfg_path, candidate, window.config_hash)
    if digest is None:
        return False
    window.cfg = candidate
    window.config_hash = digest
    window.session.save(candidate)
    window.refresh_status(check_icons=True)
    return True


def slot_keys(cfg, page, btn_id):
    if storage.uses_numeric_keys(cfg["pages"]):
        return str(page), str(btn_id)
    return f"p{page}", f"b{btn_id}"

def get_slot(cfg: dict, page: int, btn_id: int):
    page_key, button_key = slot_keys(cfg, page, btn_id)
    return cfg["pages"].get(page_key, {}).get(button_key)

def set_slot(cfg: dict, page: int, btn_id: int, slot: dict | None):
    page_key, button_key = slot_keys(cfg, page, btn_id)
    buttons = cfg["pages"].setdefault(page_key, {})
    if slot is None:
        buttons.pop(button_key, None)
    else:
        previous = buttons.get(button_key, {}).copy()
        old_field = storage.ACTION_FIELDS.get(previous.get("type"))
        if old_field:
            previous.pop(old_field, None)
        buttons[button_key] = {**previous, **slot}

def normalize_icon_dest_name(src_path: str) -> str:
    base = re.sub(r"[^a-z0-9_.-]", "_", os.path.basename(src_path).lower())
    return base

def _store_icon(folder, source, name, digest):
    sd_export._plain(folder)
    size = source.stat().st_size
    occupied = set()
    for item in sorted(folder.iterdir(), key=lambda p: (p.name != name, p.name)):
        occupied.add(item.name.casefold())
        if item.suffix.lower() != source.suffix.lower() or not sd_export._fits(item):
            continue
        try:
            sd_export._plain(item)
            if item.is_file() and item.stat().st_size == size and sd_export._digest(item) == digest:
                return item.name
        except (OSError, sd_export.ExportError):
            continue
    free = sd_export._free_name(folder, Path(name), digest, occupied)
    icon = sd_export.Icon(source, folder / free, digest, False)
    sd_export._copy(icon, lambda: sd_export._plain(folder))
    return free


def import_icon(src_path: str) -> str:
    """Publique cópias imutáveis. Descartar o perfil nunca exige apagar arquivos."""
    source = Path(src_path)
    if not source.is_file() or not source.stat().st_size:
        raise ValueError("Selecione um arquivo de imagem existente e não vazio.")
    digest = sd_export._digest(source)
    ensure_dirs()
    name = normalize_icon_dest_name(src_path)
    if name.endswith(".") or Path(name).is_reserved():
        name = f"icon-{digest}.png"
    published = _store_icon(Path(ICONS_DIR), source, name, digest)
    _store_icon(Path(ASSETS_DIR), source, published, digest)
    return f"icons/{published}"

def icon_abs_from_rel(icon_rel: str) -> str:
    if not icon_rel: return ""
    icon_rel = icon_rel.replace("\\", "/")
    # Resolve o caminho absoluto baseado no APP_DIR atualizado
    return os.path.normpath(os.path.join(APP_DIR, icon_rel))

def format_hotkey(keys: list[str]) -> str:
    return "+".join("[PLUS]" if key == "+" else key for key in keys)


def parse_hotkey(text: str) -> list[str]:
    """[PLUS] representa a tecla literal. Também aceita a grafia antiga CTRL++."""
    text = text.strip()
    if text == "+":
        return ["+"]
    if text.endswith("++"):
        text = text[:-2] + "+[PLUS]"
    parts = [part.strip().upper() for part in text.split("+")]
    if not all(parts):
        raise ValueError("Use + entre as teclas e [PLUS] para a tecla de adição. "
                         "Exemplo: CTRL+[PLUS].")
    return ["+" if part == "[PLUS]" else part for part in parts]


class TileButton(QToolButton):
    def __init__(self, btn_id: int, parent=None):
        super().__init__(parent)
        self.btn_id = btn_id
        self.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.setFixedSize(120, 100) # Tamanho ajustado para visibilidade
        self.setIconSize(QSize(90, 70))
        self.setStyleSheet("""
            QToolButton { background-color: #0f1219; border: 2px solid #283246; border-radius: 6px; } 
            QToolButton:hover { border: 2px solid #4a6fb0; } 
            QToolButton:checked { border: 3px solid #6aa6ff; }
        """)
        self.setCheckable(True)
        
    def mouseDoubleClickEvent(self, ev):
        if hasattr(self.window(), "open_editor"): 
            self.window().open_editor(self)

class EditSlotDialog(QDialog):
    def __init__(self, page: int, btn_id: int, slot: dict | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Configurar: Page {page}, Key {btn_id}")
        self.resize(520, 300)
        self.result_slot = None

        self.type_combo = QComboBox()
        self.type_combo.addItems(["open_app", "open_url", "hotkey", "goto_page", "empty"])
        self.app_path, self.url, self.hotkey, self.icon_path = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        self.hotkey.setPlaceholderText("Ex: CTRL+SHIFT+S ou CTRL+[PLUS]")
        self.hotkey.setToolTip("Use [PLUS] para a tecla de adição, por exemplo CTRL+[PLUS].")
        self.original_keys = None
        self.original_icon = slot.get("icon") if slot else ""
        self.original_action = slot or {}
        self.goto_page = QSpinBox()
        self.goto_page.setRange(1, MAX_PAGES)
        
        self.btn_pick_app = QPushButton("Select App…")
        self.btn_pick_icon = QPushButton("Select Icon…")
        self.btn_pick_app.clicked.connect(self.pick_app)
        self.btn_pick_icon.clicked.connect(self.pick_icon)

        form = QGridLayout()
        form.addWidget(QLabel("Type:"), 0, 0); form.addWidget(self.type_combo, 0, 1, 1, 3)
        form.addWidget(QLabel("Open App:"), 1, 0); form.addWidget(self.app_path, 1, 1, 1, 2); form.addWidget(self.btn_pick_app, 1, 3)
        form.addWidget(QLabel("Open URL:"), 2, 0); form.addWidget(self.url, 2, 1, 1, 3)
        form.addWidget(QLabel("Hotkey:"), 3, 0); form.addWidget(self.hotkey, 3, 1, 1, 3)
        form.addWidget(QLabel("Goto Page:"), 4, 0); form.addWidget(self.goto_page, 4, 1, 1, 3)
        form.addWidget(QLabel("Icon file:"), 5, 0); form.addWidget(self.icon_path, 5, 1, 1, 2); form.addWidget(self.btn_pick_icon, 5, 3)

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        box.accepted.connect(self.on_save)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.Reset).clicked.connect(self.on_clear)
        
        root = QVBoxLayout(self); root.addLayout(form); root.addStretch(1); root.addWidget(box)

        if slot:
            action = slot["type"]
            self.type_combo.setCurrentText(action)
            if action == "open_app":
                self.app_path.setText(slot["path"])
            elif action == "open_url":
                self.url.setText(slot["url"])
            elif action == "hotkey":
                self.original_keys = slot["keys"].copy()
                self.hotkey.setText(format_hotkey(self.original_keys))
            elif action == "goto_page":
                self.goto_page.setValue(slot["page"])
            self.icon_path.setText(slot.get("icon", ""))
            
        self.type_combo.currentTextChanged.connect(self.update_enabled)
        self.update_enabled()

    def update_enabled(self):
        t = self.type_combo.currentText()
        self.app_path.setEnabled(t == "open_app"); self.btn_pick_app.setEnabled(t == "open_app")
        self.url.setEnabled(t == "open_url"); self.hotkey.setEnabled(t == "hotkey")
        self.goto_page.setEnabled(t == "goto_page")
        self.icon_path.setEnabled(t != "empty"); self.btn_pick_icon.setEnabled(t != "empty")

    def pick_app(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select application", "", "Executables (*.exe);;All files (*.*)")
        if path: self.app_path.setText(os.path.normpath(path))
        
    def pick_icon(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select icon (PNG/JPG)", "", "Images (*.png *.jpg *.jpeg);;All files (*.*)")
        if path: self.icon_path.setText(os.path.normpath(path))
        
    def on_clear(self):
        self.type_combo.setCurrentText("empty"); self.app_path.clear(); self.url.clear(); self.hotkey.clear(); self.icon_path.clear(); self.goto_page.setValue(1)

    def on_save(self):
        t = self.type_combo.currentText()
        if t == "empty": 
            self.result_slot = None
            self.accept()
            return
            
        if t == "hotkey":
            text = self.hotkey.text()
            if self.original_keys is not None and text == format_hotkey(self.original_keys):
                keys = self.original_keys.copy()
            else:
                try:
                    keys = parse_hotkey(text)
                except ValueError as exc:
                    QMessageBox.warning(self, "Atalho inválido", str(exc))
                    return

        # Corrigir outro campo não deve reimportar, normalizar ou criar o ícone.
        raw_icon = self.icon_path.text().strip()
        if self.icon_path.text() == (self.original_icon or ""):
            icon_rel = self.original_icon
        elif os.path.isabs(raw_icon):
            try:
                icon_rel = import_icon(raw_icon)
            except (OSError, ValueError, storage.StorageError, sd_export.ExportError) as exc:
                QMessageBox.warning(self, "Não foi possível importar o ícone", str(exc))
                return
        else:
            icon_rel = raw_icon.replace("\\", "/")

        if t == "open_app": 
            path = self.app_path.text().strip()
            self.result_slot = {"type": "open_app", "path": os.path.normpath(path) if path else "", "icon": icon_rel}
        elif t == "open_url": 
            self.result_slot = {"type": "open_url", "url": self.url.text().strip(), "icon": icon_rel}
        elif t == "hotkey": 
            self.result_slot = {"type": "hotkey", "keys": keys, "icon": icon_rel}
        elif t == "goto_page": 
            self.result_slot = {"type": "goto_page", "page": int(self.goto_page.value()), "icon": icon_rel}
        if t in ("open_app", "open_url"):
            field = storage.ACTION_FIELDS[t]
            text = self.app_path.text() if t == "open_app" else self.url.text()
            if text == self.original_action.get(field):
                self.result_slot[field] = text
        if icon_rel is None:
            self.result_slot.pop("icon")

        self.accept()

class MainWindow(QMainWindow):
    def __init__(self, profile: storage.LoadResult):
        super().__init__()
        self.cfg_path = DEFAULT_CONFIG_PATH
        self.cfg = deepcopy(profile.config)
        self.session = Session(self.cfg, repair=profile.status == storage.LoadStatus.INCOMPLETE,
                               new=profile.status == storage.LoadStatus.MISSING)
        self.config_hash = profile.digest

        central = QWidget(); self.setCentralWidget(central); root = QVBoxLayout(central)
        
        # --- Top Bar ---
        top = QHBoxLayout(); top.addWidget(QLabel("Page:"))
        self.page_buttons = []
        for p in range(1, MAX_PAGES + 1):
            b = QPushButton(str(p)); b.setCheckable(True)
            b.clicked.connect(lambda checked, pp=p: self.set_page(pp))
            self.page_buttons.append(b); top.addWidget(b)
            
        top.addStretch(1)
        top.addWidget(QLabel("PC IP:")); self.ip_input = QLineEdit()
        self.ip_input.setText(self.cfg.get("pc_ip", DEFAULT_IP))
        self.ip_input.setFixedWidth(120); top.addWidget(self.ip_input)
        
        self.btn_save_local = QPushButton("SAVE LOCAL")
        self.btn_save_local.clicked.connect(self.save_local_only)
        top.addWidget(self.btn_save_local)

        self.btn_send = QPushButton("SAVE TO SWITCH (SD)")
        self.btn_send.setStyleSheet("font-weight: bold; background-color: #2e7d32; color: white; padding: 6px 12px;")
        self.btn_send.clicked.connect(self.send_to_switch)
        top.addWidget(self.btn_send)
        
        root.addLayout(top)

        # --- Grid ---
        grid_box = QGroupBox(); grid = QGridLayout(grid_box); grid.setSpacing(10)
        self.tiles = []
        for r in range(ROWS):
            for c in range(COLS):
                tb = TileButton(r * COLS + c + 1)
                tb.clicked.connect(lambda checked, b=tb: self.on_tile_clicked(b))
                self.tiles.append(tb); grid.addWidget(tb, r, c)

        root.addWidget(grid_box)
        self.current_page = int(self.cfg.get("current_page", 1))
        self.ip_input.textChanged.connect(self.edited)
        self.refresh_ui()
        self.refresh_status()

    def edited(self):
        self.session.outcome = ""
        self.refresh_status()

    def refresh_status(self, *, check_icons=False, changed_icon=None):
        # Releia todos os ícones somente em salvamentos explícitos. Uma edição
        # precisa conferir no máximo uma imagem e o campo de IP não faz E/S.
        if self.session.exported is not None and (check_icons or changed_icon):
            refs = ({slot["icon"] for buttons in self.cfg["pages"].values()
                     for slot in buttons.values() if slot.get("icon")}
                    if check_icons else {changed_icon})
            if check_icons:
                self.session.icons.clear()
            for ref in refs:
                try:
                    root = Path(self.cfg_path).parent
                    self.session.icons[ref] = sd_export._digest(sd_export._source_icon(root, ref))
                except (OSError, ValueError, RuntimeError, sd_export.ExportError):
                    self.session.icons[ref] = None
        dirty, status = self.session.status(local_candidate(self))
        self.setWindowTitle("Switch Deck Configurator" + (" *" if dirty else ""))
        self.statusBar().showMessage(status)
        self.statusBar().setToolTip("\n".join(self.session.destination_labels(full=True)))

    def export_status(self, message):
        self.session.outcome = message
        self.refresh_status()

    def closeEvent(self, event):
        if not self.session.dirty(local_candidate(self)):
            event.accept()
            return
        event.ignore()
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Alterações não salvas")
        dialog.setText("Salvar as alterações locais antes de fechar?")
        save = dialog.addButton("Salvar", QMessageBox.AcceptRole)
        discard = dialog.addButton("Descartar", QMessageBox.DestructiveRole)
        cancel = dialog.addButton("Cancelar", QMessageBox.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked is discard or (clicked is save and save_local(self)):
            event.accept()

    def set_page(self, page: int): 
        self.current_page = page
        self.cfg["current_page"] = page
        self.refresh_ui()

    def on_tile_clicked(self, tb: TileButton):
        for t in self.tiles: t.setChecked(t is tb)

    def open_editor(self, tb: TileButton):
        slot = get_slot(self.cfg, self.current_page, tb.btn_id)
        if slot and slot["type"] not in storage.ACTION_FIELDS:
            QMessageBox.warning(self, "Ação desconhecida",
                                "Esta versão não pode editar essa ação. Os dados foram preservados.")
            return
        dlg = EditSlotDialog(self.current_page, tb.btn_id, slot, self)
        if dlg.exec() == QDialog.Accepted: 
            set_slot(self.cfg, self.current_page, tb.btn_id, dlg.result_slot)
            self.refresh_ui()
            self.session.outcome = ""
            self.refresh_status(changed_icon=(dlg.result_slot or {}).get("icon"))

    def refresh_ui(self):
        for i, b in enumerate(self.page_buttons, start=1): 
            b.setChecked(i == self.current_page)
        for tb in self.tiles:
            slot = get_slot(self.cfg, self.current_page, tb.btn_id)
            icon_abs = icon_abs_from_rel(slot["icon"]) if slot and slot.get("icon") else ""
            if icon_abs and os.path.exists(icon_abs):
                tb.setIcon(QIcon(icon_abs))
            else:
                tb.setIcon(QIcon())

    def save_local_only(self):
        if save_local(self):
            QMessageBox.information(self, "Salvo", "Configurações salvas na pasta local!")

    def send_to_switch(self):
        if storage.uses_numeric_keys(self.cfg["pages"]):
            self.export_status("Exportação incompleta")
            QMessageBox.warning(
                self, "Exportação bloqueada — perfil legado",
                "Este perfil usa números sem prefixo para páginas e botões. "
                "O Switch e o Receiver da V1.0 exigem chaves como p1 e b1.\n\n"
                "Você pode continuar editando e usar SAVE LOCAL. "
                "Nenhum arquivo foi gravado ou convertido nesta tentativa de exportação."
            )
            return
        candidate = local_candidate(self)
        try:
            storage._serialize(candidate)
            storage._check_current(Path(self.cfg_path), self.config_hash)
        except storage.StorageError as exc:
            self.export_status("Exportação incompleta")
            QMessageBox.critical(self, "Exportação bloqueada", str(exc))
            return

        folder = QFileDialog.getExistingDirectory(self, "Selecione a pasta do projeto no SD (ex: SD:/switch/streamdeck_proto)")
        if not folder:
            self.export_status("Exportação cancelada")
            QMessageBox.information(self, "Exportação cancelada", "Nenhum arquivo foi gravado.")
            return
        saved = False
        destination = None
        try:
            plan = sd_export.prepare_export(os.path.dirname(self.cfg_path), folder, candidate)
            destination = (plan.root, plan.identity)
            if plan.marker is not None:
                self.session.interrupted(destination, pending=True)
            else:
                self.session.check_previous(destination, plan.current.config, plan.fallback_icons)
            if not save_local(self, candidate):
                self.export_status("Exportação incompleta")
                return
            saved = True
            resumed = sd_export.publish_export(plan)
        except sd_export.ExportError as exc:
            # O preparo é somente leitura. Após iniciar a publicação, só uma
            # preservação comprovada mantém a confiança no resultado anterior.
            if exc.pending or (saved and not exc.preserved):
                if destination is None:
                    path = Path(folder)
                    try:
                        path = path.resolve(strict=True)
                        destination = (path, sd_export._identity(path))
                    except (OSError, RuntimeError):
                        destination = (path, None)
                self.session.interrupted(destination, pending=exc.pending)
            self.export_status("Exportação incompleta")
            local = "Configuração local salva." if saved else "O perfil local não foi salvo."
            title = "Exportação incompleta"
            detail = str(exc)
            if exc.pending:
                title = "Exportação incompleta — recuperação pendente"
                detail += "\nSe necessário, reconecte a mídia original, confira a pasta e repita a exportação."
            elif exc.preserved:
                detail += "\nA configuração anterior do destino foi preservada ou restaurada."
            QMessageBox.critical(self, title, f"{local}\n{detail}")
            return
        # O SD pode usar outros nomes. Relacione cada botão ao hash verificado.
        by_name = {icon.destination.name: icon.digest for icon in plan.icons}
        hashes = {}
        for page, buttons in candidate["pages"].items():
            for key, slot in buttons.items():
                if slot.get("icon"):
                    exported = plan.config["pages"][page][key]["icon"]
                    hashes[slot["icon"]] = by_name[Path(exported).name]
        self.session.export(candidate, hashes, destination)
        self.refresh_status()
        message = "Configuração local salva. JSON e ícones verificados no destino."
        if resumed:
            message += "\nExportação interrompida anteriormente recuperada."
        QMessageBox.information(self, "Exportação concluída", message)

def run_editor(app):
    profile = load_for_editor(DEFAULT_CONFIG_PATH)
    if profile is None:
        return 1
    try:
        ensure_dirs()
    except OSError as exc:
        QMessageBox.critical(None, "Erro de acesso",
                             f"Não foi possível preparar as pastas de ícones.\n{exc}")
        return 1
    w = MainWindow(profile)
    w.show()
    return app.exec()

if __name__ == "__main__":
    sys.exit(run_editor(QApplication(sys.argv)))
