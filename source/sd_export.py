"""Exportação V1.0. Ícones são imutáveis e o JSON é publicado por último.

A retomada repete a operação, reutilizando arquivos íntegros. Não há transação
entre arquivos nem remoção de ícones ou temporários de sessões anteriores.
O registro v2 protege o JSON de reserva e seus ícones até a verificação final.
Sem hashes históricos, só se pode atestar a leitura e os bytes observados
na primeira conferência, não o conteúdo original nem a decodificação da imagem.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from uuid import uuid4

if __package__:
    from . import config_storage as storage
else:
    import config_storage as storage


class ExportError(Exception):
    def __init__(self, message, *, pending=False, preserved=False):
        super().__init__(message)
        self.pending = pending
        self.preserved = preserved


def _detail(exc):
    return storage.describe_error(exc) if isinstance(exc, OSError) else str(exc)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _plain(path):
    if path.is_symlink() or path.is_junction():
        raise ExportError(f"Link ou junção não permitido: {path}")


def _source_icon(source, reference):
    parts = reference.replace("\\", "/").split("/")
    if len(parts) < 2 or parts[0] != "icons":
        raise ExportError("Use um caminho relativo dentro de icons/.")
    path = source
    for part in parts:
        if (not part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                or any(ord(c) < 32 or c in '<>:"|?*' for c in part)):
            raise ExportError("Caminho inválido ou fora de icons/.")
        path /= part
        _plain(path)
    if not path.is_file():
        raise ExportError("Ícone ausente ou inacessível.")
    if not path.resolve(strict=True).is_relative_to(source / "icons"):
        raise ExportError("Ícone fora da pasta permitida.")
    if not path.stat().st_size:
        raise ExportError("Arquivo de ícone vazio.")
    return path


def _collect(source, cfg):
    # Guardar cada referência para listar também todos os botões de um ícone ausente.
    refs = {}
    for page, buttons in cfg["pages"].items():
        for button, slot in buttons.items():
            if slot.get("icon"):
                refs.setdefault(slot["icon"], []).append((page[1:], button[1:], slot))
    errors, icons = [], []
    for ref, uses in refs.items():
        try:
            path = _source_icon(source, ref)
            icons.append((path, _digest(path), uses))
        except (ExportError, OSError, ValueError, RuntimeError) as exc:
            errors.extend(f"Página {p}, botão {b} — {ref}: {_detail(exc)}" for p, b, _ in uses)
    if errors:
        raise ExportError("Verifique os ícones:\n" + "\n".join(errors))
    return icons


@dataclass(frozen=True)
class Icon:
    source: Path
    destination: Path
    digest: str
    reuse: bool


def _fits(path):
    # Reserva margem para o limite de caminho das APIs tradicionais do Windows.
    return (len(path.name.encode("utf-8")) <= 240 and
            len(str(path).encode("utf-16-le")) < 260 * 2)


def _free_name(folder, path, digest, occupied):
    if path.name.casefold() not in occupied and _fits(folder / path.name):
        return path.name
    for index in range(1000):
        suffix = f"-{index}" if index else ""
        name = f"sd-{digest}{suffix}{path.suffix.lower()}"
        if not _fits(folder / name):
            break
        if name.casefold() not in occupied:
            return name
    raise ExportError(f"Sem nome livre dentro dos limites do caminho para {path.name}.")


def _plan_icons(folder, sources):
    occupied = set()
    reusable = {}
    sizes = {path.stat().st_size for path, _, _ in sources}
    requested = {path.name.casefold() for path, _, _ in sources}
    if folder.exists():
        for item in sorted(folder.iterdir()):
            key = item.name.casefold()
            if key in occupied:
                raise ExportError(f"Nomes ambíguos em icons/: {item.name}")
            occupied.add(key)
            # Procure também imagens de mesmo conteúdo com outro nome.
            if (key in requested or key.startswith("sd-")
                    or item.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp")):
                try:
                    _plain(item)
                    if item.is_file() and item.stat().st_size in sizes and _fits(item):
                        _source_icon(folder.parent, "icons/" + item.name)
                        reusable.setdefault(_digest(item), {})[key] = item
                except (ExportError, OSError, ValueError, RuntimeError):
                    continue  # Imagem alheia ou inacessível. Nunca sobrescrever.
    planned = {}
    for path, digest, uses in sources:
        if digest not in planned:
            if digest in reusable:
                matches = reusable[digest]
                existing = matches.get(path.name.casefold()) or next(iter(matches.values()))
                planned[digest] = Icon(path, existing, digest, True)
            else:
                name = _free_name(folder, path, digest, occupied)
                planned[digest] = Icon(path, folder / name, digest, False)
                occupied.add(name.casefold())
        for _, _, slot in uses:
            slot["icon"] = "icons/" + planned[digest].destination.name
    return list(planned.values())


def _identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino


def _check_access(path):
    if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise ExportError(f"Pasta inexistente ou sem permissão de leitura e gravação: {path}")


def _copy(icon, guard):
    """Só publica um nome inédito depois de verificar a cópia no volume de destino."""
    temp = None
    try:
        with icon.source.open("rb") as src, tempfile.NamedTemporaryFile(
            dir=icon.destination.parent, prefix=".switchdeck-", suffix=".tmp", delete=False
        ) as out:
            temp = Path(out.name)
            shutil.copyfileobj(src, out, 256 * 1024)
            out.flush()
            os.fsync(out.fileno())
        guard()
        if _digest(temp) != icon.digest:
            raise ExportError(f"Falha de integridade ao copiar {icon.source.name}.")
        guard()
        storage._publish_new(temp, icon.destination)
    finally:
        if temp is not None:
            guard()
            temp.unlink(missing_ok=True)


def _verify(icons):
    for icon in icons:
        _plain(icon.destination)
        if _digest(icon.destination) != icon.digest:
            raise ExportError(f"Ícone publicado ausente ou alterado: {icon.destination.name}")


def _check_space(root, sizes):
    # Estimativa conservadora para alocação em clusters e entradas de diretório.
    unit = 128 * 1024
    needed = sum(max(1, (size + unit - 1) // unit) * unit for size in sizes) + 2 * unit
    if shutil.disk_usage(root).free < needed:
        raise ExportError(f"Espaço insuficiente. Reserve pelo menos {needed:,} bytes no destino.")


@dataclass
class ExportPlan:
    root: Path
    identity: tuple
    config: dict
    data: bytes
    icons: list[Icon]
    current: storage.LoadResult
    backup: storage.LoadResult
    marker: bytes | None
    icon_identity: tuple | None
    keep_backup: bool
    fallback_icons: dict
    disconnected: bool = False

    def guard(self):
        if self.disconnected:
            raise ExportError("Destino desconectado ou substituído. Confira a mídia original.", pending=True)
        try:
            if _identity(self.root) != self.identity:
                raise ExportError("A identidade da pasta de destino mudou.", pending=True)
            for name in ("icons", "config.json", "config.json.bak", MARKER):
                _plain(self.root / name)
            if self.icon_identity is not None and _identity(self.root / "icons") != self.icon_identity:
                raise ExportError("A pasta de ícones foi substituída.", pending=True)
        except ExportError:
            self.disconnected = True
            raise
        except OSError as exc:
            self.disconnected = True
            raise ExportError("Destino indisponível. Reconecte a mídia original.", pending=True) from exc


MARKER = ".switchdeck-export.pending"


def _read_marker(root):
    try:
        return (root / MARKER).read_bytes()
    except FileNotFoundError:
        return None


def _check_marker(plan):
    if _read_marker(plan.root) != plan.marker:
        raise ExportError("Outra operação alterou o registro de exportação.", pending=True)


def _snapshot(root, profile):
    if profile.config is None:
        return {}
    try:
        return {uses[0][2]["icon"]: digest for _, digest, uses in _collect(root, profile.config)}
    except ExportError as exc:
        raise ExportError(f"Confira os ícones do conjunto de reserva. {exc}", pending=True) from exc


def _check_fallback(plan):
    profile = plan.backup if plan.keep_backup else plan.current
    if _snapshot(plan.root, profile) != plan.fallback_icons:
        raise ExportError("Os ícones do conjunto de reserva foram alterados.", pending=True)


def _preflight(source, root, config):
    storage._serialize(config)
    if storage.uses_numeric_keys(config["pages"]):
        raise ExportError("Perfil legado incompatível. Use páginas p1 e botões b1.")
    source = Path(source).resolve(strict=True)
    root = Path(root).resolve(strict=True)
    if (root.samefile(source) or root.is_relative_to(source / "icons")
            or root.is_relative_to(source / "assets_icons")
            or any(part.casefold() == "versions" for part in root.parts)):
        raise ExportError("A pasta de origem, os ícones locais e o acervo Versions/ são protegidos.")
    _check_access(root)
    identity = _identity(root)
    folder = root / "icons"
    for item in (folder, root / "config.json", root / "config.json.bak", root / MARKER):
        _plain(item)
    icon_identity = None
    if folder.exists():
        _check_access(folder)
        icon_identity = _identity(folder)
    current = storage.load_config(root / "config.json")
    backup = storage.load_config(root / "config.json.bak")
    for name, profile in (("config.json", current), ("config.json.bak", backup)):
        if profile.status not in (storage.LoadStatus.MISSING, storage.LoadStatus.VALID):
            reason = profile.detail or "Arquivo vazio, ilegível ou com estrutura inválida."
            raise ExportError(f"Destino preservado. Verifique {name}. {reason}", pending=True)
        if profile.raw is not None and not os.access(root / name, os.W_OK):
            raise ExportError(f"Sem permissão de gravação em {name}.")
    marker = _read_marker(root)
    keep_backup, fallback_icons = _recovery_state(root, identity, current, backup, marker)
    cfg = deepcopy(config)
    icons = _plan_icons(folder, _collect(source, cfg))
    data = storage._serialize(cfg)
    sizes = [len(data), len(current.raw or b""), len(backup.raw or b"")]
    sizes.extend(icon.source.stat().st_size for icon in icons if not icon.reuse)
    _check_space(root, sizes)
    return ExportPlan(root, identity, cfg, data, icons, current, backup, marker, icon_identity,
                      keep_backup, fallback_icons)


def _recovery_state(root, identity, current, backup, marker):
    """Antes da publicação, proteger o perfil atual. Depois, manter o .bak intacto."""
    keep_backup = current.raw is None
    record = None
    if marker is not None:
        try:
            record = json.loads(marker, object_pairs_hook=storage._unique_object)
            fields = {"switchdeck", "folder", "id", "before", "after"}
            if record["switchdeck"] == 2:
                fields.update(("keep", "backup", "icons"))
                if type(record["keep"]) is not bool or not isinstance(record["icons"], dict):
                    raise ValueError
            elif record["switchdeck"] != 1:
                raise ValueError
            if (set(record) != fields or record["folder"] != list(identity)
                    or not re.fullmatch("[0-9a-f]{32}", record["id"])
                    or not re.fullmatch("[0-9a-f]{64}", record["after"])
                    or (record["before"] is not None and not re.fullmatch("[0-9a-f]{64}", record["before"]))
                    or current.digest not in (record["before"], record["after"])):
                raise ValueError
            published = current.digest == record["after"]
            keep_backup = keep_backup or published or record.get("keep", False)
            if record["switchdeck"] == 2:
                # A rotação pode ter terminado antes de uma falha na publicação.
                allowed = {record["backup"]}
                if not record["keep"]:
                    if published:
                        allowed.clear()
                    allowed.add(record["before"])
                if backup.digest not in allowed:
                    raise ExportError("Alteração externa no backup pendente.", pending=True)
            elif published and record["before"] is not None and backup.digest != record["before"]:
                raise ExportError("O backup não corresponde ao registro anterior.", pending=True)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise ExportError("Registro pendente incompatível. Confira a pasta e a mídia original.",
                              pending=True) from exc
    fallback_icons = _snapshot(root, backup if keep_backup else current)
    if record and record.get("icons", fallback_icons) != fallback_icons:
        raise ExportError("Os ícones do conjunto de reserva foram alterados.", pending=True)
    return keep_backup, fallback_icons


def prepare_export(source, destination, config):
    """Somente leitura. Permite salvar localmente após validar o destino."""
    try:
        return _preflight(source, destination, config)
    except (OSError, storage.StorageError, ValueError, RuntimeError) as exc:
        raise ExportError(_detail(exc)) from exc


def _begin(plan):
    pending = plan.root / MARKER
    record = json.dumps({
        "switchdeck": 2, "folder": plan.identity, "id": uuid4().hex,
        "keep": plan.keep_backup, "backup": plan.backup.digest, "icons": plan.fallback_icons,
        "before": plan.current.digest, "after": hashlib.sha256(plan.data).hexdigest(),
    }).encode()
    with storage._staged(pending, record, check_json=False, guard=plan.guard) as temp:
        plan.guard()
        _check_marker(plan)
        if plan.marker is None:
            storage._publish_new(temp, pending)
        else:
            os.replace(temp, pending)
        plan.marker = record


def _finish(plan):
    plan.guard()
    _check_marker(plan)
    (plan.root / MARKER).unlink()


def _unchanged(plan):
    plan.guard()
    _check_marker(plan)
    storage._check_current(plan.root / "config.json", plan.current.digest)
    storage._check_current(plan.root / "config.json.bak", plan.backup.digest)
    _check_fallback(plan)


def _publish_config(plan, target):
    if plan.keep_backup and plan.current.raw is not None:
        # Uma tentativa anterior publicou o JSON sem confirmar o conjunto.
        # Substitua apenas esse JSON, sem promovê-lo para .bak.
        with storage._staged(target, plan.data, guard=plan.guard) as temp:
            _unchanged(plan)
            storage._publish(temp, target, plan.current.digest, plan.guard)
        return hashlib.sha256(plan.data).hexdigest()
    return storage._save_locked(target, plan.config, plan.data, plan.current.digest,
                                guard=plan.guard, expected_backup=plan.backup)


def _publish_plan(plan):
    target = plan.root / "config.json"
    _unchanged(plan)
    for icon in plan.icons:
        if icon.reuse and _digest(icon.source) != icon.digest:
            raise ExportError(f"Alteração externa no ícone local {icon.source.name}.")
    if storage._same_config(plan.current.config, plan.config):
        if all(icon.reuse for icon in plan.icons) and (plan.root / "icons").is_dir():
            _verify(plan.icons)
            _unchanged(plan)
            if plan.marker is not None:
                _finish(plan)
            return
    resumed = plan.marker is not None
    _begin(plan)
    try:
        plan.guard()
        if plan.icon_identity is None:
            folder = plan.root / "icons"
            folder.mkdir()
            plan.icon_identity = _identity(folder)
        for icon in plan.icons:
            plan.guard()
            if not icon.reuse:
                _copy(icon, plan.guard)
        _verify(plan.icons)
        _unchanged(plan)
        digest = _publish_config(plan, target)
        plan.guard()
        _verify(plan.icons)
        actual = storage._check_current(target, digest)
        rotated = not plan.keep_backup and digest != plan.current.digest
        storage._check_current(storage.backup_path(target),
                               plan.current.digest if rotated else plan.backup.digest)
        if actual.status != storage.LoadStatus.VALID or not storage._same_config(actual.config, plan.config):
            raise ExportError("O JSON publicado não confere com o perfil preparado.")
        _check_fallback(plan)
        _finish(plan)
    except (OSError, storage.StorageError, ExportError) as exc:
        # Nunca remover ícones: os novos podem ser reutilizados na próxima tentativa.
        if resumed:
            raise ExportError(_detail(exc), pending=True) from exc
        try:
            _unchanged(plan)
            _finish(plan)
        except (OSError, storage.StorageError, ExportError):
            raise ExportError(_detail(exc), pending=True) from exc
        raise ExportError(_detail(exc), preserved=True) from exc


def publish_export(plan):
    """Uma única trava do config.json abrange ícones, backup e publicação final."""
    resumed = plan.marker is not None
    try:
        plan.guard()
        with storage._writer_lock(plan.root / "config.json"):
            _publish_plan(plan)
    except (OSError, storage.StorageError) as exc:
        raise ExportError(_detail(exc), pending=resumed or plan.marker is not None) from exc
    return resumed
