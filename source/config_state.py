"""Referências imutáveis da sessão. Nenhum dado de controle vai para o perfil."""

import json

DEFAULT_IP = "192.168.15.56"


def _snapshot(cfg, icons=None):
    """Ignore navegação visual. Na comparação com o SD use conteúdo por botão."""
    pages = {}
    for page, buttons in cfg["pages"].items():
        if not buttons:
            continue
        pages[page] = {}
        for key, slot in buttons.items():
            item = slot.copy()
            ref = item.pop("icon", "")
            if ref:
                item["icon"] = ref if icons is None else icons.get(ref)
            pages[page][key] = item
    data = {**cfg, "pages": pages}
    data.setdefault("pc_ip", DEFAULT_IP)
    data.pop("current_page", None)
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


class Session:
    def __init__(self, config, *, repair=False, new=False):
        self.local = _snapshot(config)
        self.local_page = config.get("current_page", 1)
        self.exported = None
        self.exported_to = None
        # Avisos por pasta e identidade da mídia sobrevivem a edições e SAVE LOCAL.
        self.unconfirmed = {}
        self.icons = {}
        self.repair = repair
        self.saved = False
        self.new = new
        self.outcome = ""

    def dirty(self, candidate):
        return self.local != _snapshot(candidate)

    def save(self, candidate):
        self.local = _snapshot(candidate)
        self.local_page = candidate.get("current_page", 1)
        self.saved = True
        self.new = self.repair = False
        self.outcome = ""

    def interrupted(self, destination, *, pending):
        self.unconfirmed[destination] = pending or self.unconfirmed.get(destination, False)

    def check_previous(self, destination, config, hashes):
        """Preservar o que estava na pasta só confirma a última exportação se ela ainda estava lá."""
        if self.exported_to == destination and self.exported is not None:
            if config is None or self.exported != (config.get("current_page", 1), _snapshot(config, hashes)):
                self.interrupted(destination, pending=False)

    def export(self, candidate, hashes, destination=None):
        self.icons = hashes.copy()
        self.exported = (self.local_page, _snapshot(candidate, hashes))
        self.exported_to = destination
        if destination is not None:
            self.unconfirmed.pop(destination, None)
            # Uma falha no preparo pode ter identificado apenas a pasta.
            self.unconfirmed.pop((destination[0], None), None)
        self.outcome = ""

    def destination_labels(self, *, full=False):
        def name(path):
            if full or not path.name:
                return str(path)
            return f"{path.anchor}…{path.name}"

        labels = []
        for (folder, _), pending in self.unconfirmed.items():
            warning = "Recuperação pendente" if pending else "Destino não confirmado"
            labels.append(f"{warning} em {name(folder)}")
        if self.exported_to is not None and not self.outcome:
            folder, _ = self.exported_to
            if all(path != folder for path, _ in self.unconfirmed):
                labels.append(f"Última exportação verificada em {name(folder)}")
        return labels

    def status(self, candidate):
        dirty = self.dirty(candidate)
        labels = []
        if self.repair:
            labels.append("Perfil aberto para correção")
        if dirty:
            labels.append("Alterações locais pendentes")
        elif self.saved:
            labels.append("Configuração salva localmente")
        elif not self.repair:
            labels.append("Nova configuração" if self.new else "Configuração carregada")
        if self.outcome:
            labels.append(self.outcome)
        matches = self.exported is not None and self.exported == (self.local_page, _snapshot(candidate, self.icons))
        if self.unconfirmed:
            labels.extend(self.destination_labels())
            if not matches and (dirty or self.exported is not None):
                labels.append("Alterações ainda não exportadas")
        elif matches:
            if not self.outcome:
                labels.append("Exportação concluída nesta sessão")
        elif self.saved or dirty:
            labels.append("Alterações ainda não exportadas")
        return dirty, " · ".join(labels)
