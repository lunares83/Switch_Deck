"""Leitura de perfis do SwitchDeck sem dependências da interface ou gravações."""

import json
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

COLS, ROWS, MAX_PAGES = 5, 3, 10
ACTION_FIELDS = {"open_app": "path", "open_url": "url", "hotkey": "keys", "goto_page": "page"}


class LoadStatus(Enum):
    MISSING = auto()
    EMPTY = auto()
    CORRUPT = auto()
    INVALID = auto()
    PERMISSION_DENIED = auto()
    READ_ERROR = auto()
    VALID = auto()


@dataclass(frozen=True)
class LoadResult:
    status: LoadStatus
    config: dict | None = None
    detail: str = ""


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


def uses_numeric_keys(pages):
    """O primeiro editor usava '1' em vez de 'p1' e 'b1'."""
    return bool(pages) and all(key.isdecimal() for key in pages)


def load_config(path: str | Path) -> LoadResult:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return LoadResult(LoadStatus.MISSING)
    except PermissionError as exc:
        return LoadResult(LoadStatus.PERMISSION_DENIED, detail=str(exc))
    except UnicodeDecodeError:
        return LoadResult(LoadStatus.CORRUPT, detail="O arquivo não está em UTF-8.")
    except OSError as exc:
        return LoadResult(LoadStatus.READ_ERROR, detail=str(exc))

    if not text.strip():
        return LoadResult(LoadStatus.EMPTY)
    try:
        cfg = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        validate_config(cfg)
        # Inclui extensões desconhecidas. Evita aceitar dados que falhariam
        # na escrita em UTF-8 ou voltariam ao disco como Infinity.
        json.dumps(cfg, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    except InvalidConfig as exc:
        return LoadResult(LoadStatus.INVALID, detail=str(exc))
    except UnicodeEncodeError:
        return LoadResult(LoadStatus.CORRUPT, detail="Sequência Unicode inválida no JSON.")
    except json.JSONDecodeError as exc:
        return LoadResult(LoadStatus.CORRUPT, detail=f"Linha {exc.lineno}, coluna {exc.colno}.")
    except (ValueError, RecursionError):
        return LoadResult(LoadStatus.CORRUPT, detail="Número ou profundidade de JSON inválidos.")
    return LoadResult(LoadStatus.VALID, cfg)
