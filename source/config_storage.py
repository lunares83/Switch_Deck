"""Persistência de perfis do SwitchDeck, independente da interface gráfica."""

import errno
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from ipaddress import IPv4Address
from pathlib import Path
from uuid import uuid4

COLS, ROWS, MAX_PAGES = 5, 3, 10
ACTION_FIELDS = {"open_app": "path", "open_url": "url", "hotkey": "keys", "goto_page": "page"}


class LoadStatus(Enum):
    MISSING = auto()
    EMPTY = auto()
    CORRUPT = auto()
    INVALID = auto()
    INCOMPLETE = auto()
    PERMISSION_DENIED = auto()
    READ_ERROR = auto()
    VALID = auto()


@dataclass(frozen=True)
class LoadResult:
    status: LoadStatus
    config: dict | None = None
    detail: str = ""
    raw: bytes | None = None

    @property
    def digest(self):
        return hashlib.sha256(self.raw).hexdigest() if self.raw is not None else None


RECOVERABLE = {LoadStatus.MISSING, LoadStatus.EMPTY, LoadStatus.CORRUPT,
               LoadStatus.INVALID, LoadStatus.INCOMPLETE}


class StorageError(Exception):
    """Falha de persistência com mensagem para o usuário."""


class ConflictError(StorageError):
    """O arquivo já não corresponde à versão que o usuário viu."""


class InvalidConfig(ValueError):
    """Dados que o editor não consegue representar com segurança."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidConfig(f"Campo repetido: {key!r}.")
        result[key] = value
    return result


def _reject_constant(token):
    raise ValueError(token)


def _check_page(value, field):
    if type(value) is not int or not 1 <= value <= MAX_PAGES:
        raise InvalidConfig(f"{field} deve ser um inteiro de 1 a {MAX_PAGES}.")


def _check_slot(slot, location):
    if not isinstance(slot, dict):
        raise InvalidConfig(f"{location} deve ser um objeto.")
    action = slot.get("type")
    if not isinstance(action, str) or not action.strip():
        raise InvalidConfig(f"{location}.type deve identificar a ação.")
    if not isinstance(slot.get("icon", ""), str):
        raise InvalidConfig(f"{location}.icon deve ser texto.")
    # Ações desconhecidas são preservadas sem interpretar seus dados específicos.
    field = ACTION_FIELDS.get(action)
    if field is None:
        return
    value = slot.get(field)
    if field == "page":
        _check_page(value, f"{location}.page")
    elif field == "keys":
        if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
            raise InvalidConfig(f"{location}.keys deve ser uma lista de textos.")
    elif not isinstance(value, str):
        raise InvalidConfig(f"{location}.{field} deve ser texto.")


def validate_config(cfg):
    """Verifica a estrutura sem converter chaves nem preencher campos opcionais."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get("pages"), dict):
        raise InvalidConfig("O perfil deve conter um objeto 'pages'.")
    if not isinstance(cfg.get("pc_ip", ""), str):
        raise InvalidConfig("pc_ip deve ser texto.")
    _check_page(cfg.get("current_page", 1), "current_page")

    pages = cfg["pages"]
    legacy = uses_numeric_keys(pages)
    page_prefix, button_prefix = ("", "") if legacy else ("p", "b")
    page_ids = {f"{page_prefix}{i}" for i in range(1, MAX_PAGES + 1)}
    button_ids = {f"{button_prefix}{i}" for i in range(1, COLS * ROWS + 1)}
    for page, buttons in pages.items():
        if page not in page_ids or not isinstance(buttons, dict):
            raise InvalidConfig(f"Página inválida em pages.{page}.")
        for button, slot in buttons.items():
            if button not in button_ids:
                raise InvalidConfig(f"Botão inválido em pages.{page}.{button}.")
            _check_slot(slot, f"pages.{page}.{button}")


def save_issues(cfg):
    """Lista todas as pendências de um perfil já validado estruturalmente."""
    issues = []
    if "pc_ip" in cfg:
        try:
            IPv4Address(cfg["pc_ip"])
        except ValueError:
            issues.append("pc_ip — informe um endereço IPv4 válido.")
    for page, buttons in cfg["pages"].items():
        for button, slot in buttons.items():
            field = ACTION_FIELDS.get(slot["type"])
            location = f"Página {page.removeprefix('p')}, botão {button.removeprefix('b')}"
            if field == "keys":
                if not slot[field] or any(not key.strip() for key in slot[field]):
                    issues.append(f"{location} — keys: preencha todas as teclas do atalho.")
            elif field in ("path", "url"):
                value = slot[field].strip()
                if not value or (field == "path" and value == "."):
                    issues.append(f"{location} — preencha o campo {field}.")
    return issues


def uses_numeric_keys(pages):
    """O primeiro editor usava '1' em vez de 'p1' e 'b1'."""
    return bool(pages) and all(isinstance(key, str) and key.isdecimal() for key in pages)


def describe_error(exc):
    if exc.errno == errno.EROFS or getattr(exc, "winerror", None) == 19:
        return "Dispositivo protegido contra gravação."
    if exc.errno in (errno.ENODEV, errno.EIO) or getattr(exc, "winerror", None) in (21, 1167):
        return "Dispositivo indisponível. Reconecte a mídia original e verifique a pasta."
    if getattr(exc, "winerror", None) in (32, 33) or exc.errno == errno.EBUSY:
        return "Arquivo em uso. Feche o programa que o está utilizando."
    if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112):
        return "Espaço insuficiente em disco."
    if isinstance(exc, PermissionError):
        return "Permissão negada. Verifique as permissões da pasta e do arquivo."
    return str(exc)


def load_config(path: str | Path) -> LoadResult:
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return LoadResult(LoadStatus.MISSING)
    except PermissionError as exc:
        return LoadResult(LoadStatus.PERMISSION_DENIED, detail=describe_error(exc))
    except OSError as exc:
        return LoadResult(LoadStatus.READ_ERROR, detail=describe_error(exc))

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return LoadResult(LoadStatus.CORRUPT, detail="O arquivo não está em UTF-8.", raw=raw)

    if not text.strip():
        return LoadResult(LoadStatus.EMPTY, raw=raw)
    try:
        cfg = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        validate_config(cfg)
        # Inclui extensões desconhecidas. Evita aceitar dados que falhariam
        # na escrita em UTF-8 ou voltariam ao disco como Infinity.
        json.dumps(cfg, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    except InvalidConfig as exc:
        return LoadResult(LoadStatus.INVALID, detail=str(exc), raw=raw)
    except UnicodeEncodeError:
        return LoadResult(LoadStatus.CORRUPT, detail="Sequência Unicode inválida no JSON.", raw=raw)
    except json.JSONDecodeError as exc:
        return LoadResult(LoadStatus.CORRUPT, detail=f"Linha {exc.lineno}, coluna {exc.colno}.", raw=raw)
    except (ValueError, RecursionError):
        return LoadResult(LoadStatus.CORRUPT, detail="Número ou profundidade de JSON inválidos.", raw=raw)
    issues = save_issues(cfg)
    if issues:
        return LoadResult(LoadStatus.INCOMPLETE, cfg, "\n".join(issues), raw)
    return LoadResult(LoadStatus.VALID, cfg, raw=raw)


def backup_path(path):
    path = Path(path)
    return path.with_name(path.name + ".bak")


@contextmanager
def _writer_lock(path):
    """Serializa instâncias cooperantes. Outros editores podem ignorar o bloqueio.

    A última comparação de hash e os.replace não são uma operação indivisível.
    """
    try:
        if os.name == "nt":
            # O Windows remove a trava ao fechar o descritor, inclusive após uma queda.
            lock = path.with_name(f".{path.name}.lock")
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_TEMPORARY)
        else:
            import fcntl
            fd = os.open(path.parent, os.O_RDONLY)
    except FileExistsError as exc:
        raise StorageError("Arquivo em uso por outra instância. Tente novamente.") from exc
    except OSError as exc:
        raise StorageError(f"Falha ao reservar a configuração. {describe_error(exc)}") from exc
    try:
        if os.name != "nt":
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise StorageError("Pasta em uso ou sem suporte a bloqueio.") from exc
        yield
    finally:
        os.close(fd)


@contextmanager
def _staged(path, data, *, check_json=True, guard=None):
    """Entrega o temporário fechado e verificado, no mesmo volume do destino."""
    temp = None
    try:
        if guard:
            guard()
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            if stream.write(data) != len(data):
                raise OSError("Gravação incompleta.")
            stream.flush()
            os.fsync(stream.fileno())
        if check_json:
            verified = load_config(temp)
            if verified.status != LoadStatus.VALID or verified.raw != data:
                raise StorageError(f"Falha ao validar o arquivo temporário. {verified.detail}")
        elif temp.read_bytes() != data:
            raise StorageError("A cópia preservada não confere com o conteúdo original.")
        yield temp
    finally:
        if temp is not None:
            if guard:
                guard()
            temp.unlink(missing_ok=True)


def _publish_new(temp, path):
    # rename no Windows falha se o destino já existir. Em POSIX, link é exclusivo.
    try:
        if os.name == "nt":
            os.rename(temp, path)
        else:
            os.link(temp, path)
    except FileExistsError as exc:
        raise ConflictError(f"Outro processo criou {path.name}. Reabra o perfil.") from exc


def _check_current(path, expected_hash):
    current = load_config(path)
    if current.status in (LoadStatus.PERMISSION_DENIED, LoadStatus.READ_ERROR):
        raise StorageError(f"Não foi possível ler {path.name}. {current.detail}")
    if current.digest != expected_hash:
        raise ConflictError(f"Alteração externa em {path.name}. Preserve suas edições e reabra o perfil.")
    return current


def _publish(temp, path, expected_hash, guard=None):
    _check_current(path, expected_hash)
    if guard:
        guard()
    if expected_hash is None:
        _publish_new(temp, path)
    else:
        os.replace(temp, path)


def _serialize(cfg):
    try:
        validate_config(cfg)
        issues = save_issues(cfg)
        if issues:
            raise InvalidConfig("Corrija os campos antes de salvar ou exportar:\n" + "\n".join(issues))
        data = json.dumps(cfg, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        if json.loads(data) != cfg:
            raise InvalidConfig("Há dados que mudariam ao gravar o JSON.")
        return data
    except (TypeError, ValueError, RecursionError) as exc:
        raise StorageError(f"Não foi possível validar ou serializar o perfil. {exc}") from exc


def _preserve(path, raw, label, guard=None):
    """Cria uma cópia exclusiva, inclusive de bytes que não formam JSON válido."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = path.with_name(f"{path.stem}.{label}-{stamp}-{uuid4().hex}{path.suffix}")
    with _staged(archive, raw, check_json=False, guard=guard) as copy:
        if guard:
            guard()
        _publish_new(copy, archive)
    return archive


def _rotate_and_publish(path, current, temp, old_backup, guard=None):
    """Duas substituições independentes, com reversão em falhas tratáveis.

    Uma queda de energia pode interromper a sequência e deixar a geração
    anterior em config.json.rollback-*.bak para conferência manual.
    """
    backup = backup_path(path)
    rollback = None
    try:
        if old_backup.raw is not None:
            rollback = _preserve(backup, old_backup.raw, "rollback", guard)
        with _staged(backup, current.raw, guard=guard) as previous:
            _check_current(path, current.digest)
            _publish(previous, backup, old_backup.digest, guard)
    except (OSError, StorageError) as exc:
        if rollback is not None:
            _discard_copy(rollback, old_backup.digest, guard)
        if isinstance(exc, ConflictError):
            raise
        detail = describe_error(exc) if isinstance(exc, OSError) else str(exc)
        raise StorageError(f"Falha ao criar o backup. {detail}") from exc

    try:
        _check_current(backup, current.digest)
        _publish(temp, path, current.digest, guard)
    except (OSError, StorageError) as failure:
        # Sem geração anterior, o novo .bak é a cópia válida do original.
        if rollback is not None:
            try:
                _check_current(rollback, old_backup.digest)
                _publish(rollback, backup, current.digest, guard)
            except (OSError, StorageError) as restore_error:
                reason = describe_error(failure) if isinstance(failure, OSError) else str(failure)
                raise StorageError(
                    f"Falha ao publicar a configuração. {reason}\n"
                    f"Não foi possível restaurar o backup anterior. {restore_error}\n"
                    f"Confira a cópia de recuperação em {rollback.absolute()}"
                ) from restore_error
        raise
    if rollback is not None:
        _discard_copy(rollback, old_backup.digest, guard)


def _discard_copy(path, digest, guard=None):
    # Limpeza posterior não deve invalidar uma publicação já concluída.
    try:
        _check_current(path, digest)
        if guard:
            guard()
        path.unlink()
    except (OSError, StorageError):
        pass  # Arquivo alterado ou em uso: preservar para conferência manual.


def save_config_atomic(path, cfg, *, expected_hash: str | None) -> str:
    """None indica que o destino estava ausente. Retorna o hash efetivamente salvo."""
    path = Path(path)
    data = _serialize(cfg)
    with _writer_lock(path):
        return _save_locked(path, cfg, data, expected_hash)


def _same_config(first, second):
    # A ordem dos campos não é uma edição. Diferencie também true de 1.
    return first == second and json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def _save_locked(path, cfg, data, expected_hash, *, guard=None, expected_backup=None):
    """Publica dados já serializados sob a trava do destino, inclusive na exportação."""
    stage = "verificar a configuração"
    try:
        current = _check_current(path, expected_hash)
        if current.status not in (LoadStatus.MISSING, LoadStatus.VALID, LoadStatus.INCOMPLETE):
            raise StorageError(f"Configuração inválida. Gravação bloqueada. {current.detail}")
        if current.status == LoadStatus.VALID and _same_config(current.config, cfg):
            return current.digest

        if current.status == LoadStatus.VALID:
            old_backup = load_config(backup_path(path))
            if old_backup.status in (LoadStatus.PERMISSION_DENIED, LoadStatus.READ_ERROR):
                raise StorageError(f"Falha ao ler o backup anterior. {old_backup.detail}")
            if expected_backup is not None and old_backup.digest != expected_backup.digest:
                raise ConflictError("Alteração externa no backup durante a exportação.")
        stage = "gravar o arquivo temporário"
        with _staged(path, data, guard=guard) as temp:
            if current.status == LoadStatus.VALID:
                stage = "substituir o arquivo"
                _rotate_and_publish(path, current, temp, old_backup, guard)
            else:
                if current.status == LoadStatus.INCOMPLETE:
                    stage = "preservar o perfil incompleto"
                    _preserve(path, current.raw, "incomplete")
                stage = "substituir o arquivo" if expected_hash else "criar o arquivo"
                _publish(temp, path, expected_hash, guard)
        return hashlib.sha256(data).hexdigest()
    except OSError as exc:
        raise StorageError(f"Falha ao {stage}. {describe_error(exc)}") from exc


def restore_backup(path, original: LoadResult, backup: LoadResult) -> LoadResult:
    """Somente após confirmação. Revalida os dois arquivos e nunca grava no .bak."""
    path = Path(path)
    if original.status not in RECOVERABLE or backup.status != LoadStatus.VALID:
        raise StorageError("A recuperação exige um backup válido e um perfil ausente ou inválido.")
    stage = "preparar a recuperação"
    try:
        with _writer_lock(path):
            current = _check_current(path, original.digest)
            saved = _check_current(backup_path(path), backup.digest)
            if saved.status != LoadStatus.VALID or current.status != original.status:
                raise ConflictError("Os arquivos mudaram. Verifique o perfil novamente.")
            with _staged(path, saved.raw) as temp:
                if current.raw is not None:
                    stage = "preservar o arquivo danificado"
                    label = "incomplete" if current.status == LoadStatus.INCOMPLETE else "corrupted"
                    _preserve(path, current.raw, label)
                stage = "restaurar a configuração"
                _check_current(backup_path(path), backup.digest)
                _publish(temp, path, current.digest)
            return saved
    except OSError as exc:
        raise StorageError(f"Falha ao {stage}. {describe_error(exc)}") from exc
