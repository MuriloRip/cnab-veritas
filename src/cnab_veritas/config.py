"""Configuração de regras ligáveis/desligáveis (JSON ou TOML).

Formato aceito, igual nos dois arquivos::

    {
      "rules": {"avisos": false, "somatorio_lote_divergente": true},
      "disabled_codes": ["nome_banco_vazio"],
      "disabled_groups": ["avisos"]
    }

Em TOML::

    disabled_groups = ["avisos"]

    [rules]
    somatorio_lote_divergente = true

Precedência: ``--enable``/``--disable`` da linha de comando vencem o arquivo;
dentro do arquivo, ``rules`` vence as listas ``disabled_*``. Desligar um
código ou grupo suprime só a emissão daquele problema: a estrutura continua
sendo lida, contagens e resumo financeiro continuam calculados, e o relatório
registra o que foi desligado e quantos problemas foram suprimidos assim.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import CATALOG, RULE_GROUPS

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - exercitado só em 3.10
    tomllib = None  # type: ignore[assignment]


@dataclass
class RuleConfig:
    disabled_codes: set[str] = field(default_factory=set)
    disabled_groups: set[str] = field(default_factory=set)
    source: str | None = None

    def is_disabled(self, code: str) -> bool:
        info = CATALOG.get(code)
        return code in self.disabled_codes or (
            info is not None and info.group in self.disabled_groups
        )

    def summary(self) -> dict[str, object]:
        return {
            "source": self.source,
            "disabled_codes": sorted(self.disabled_codes),
            "disabled_groups": sorted(self.disabled_groups),
        }


def _check_name(name: object, where: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError(f"{where}: nome de código/grupo deve ser texto não vazio")
    if name not in CATALOG and name not in RULE_GROUPS:
        raise ValueError(f"{where}: código ou grupo desconhecido: {name!r}")
    return name


def _apply(config: RuleConfig, name: str, enabled: bool) -> None:
    if name in RULE_GROUPS:
        target = config.disabled_groups
    else:
        target = config.disabled_codes
    if enabled:
        target.discard(name)
    else:
        target.add(name)


def parse_config(data: object, source: str) -> RuleConfig:
    if not isinstance(data, dict):
        raise ValueError("configuração deve ser um objeto/tabela")
    unknown = set(data) - {"rules", "disabled_codes", "disabled_groups"}
    if unknown:
        raise ValueError(f"chaves desconhecidas na configuração: {sorted(unknown)}")
    config = RuleConfig(source=source)
    for key in ("disabled_codes", "disabled_groups"):
        values = data.get(key, [])
        if not isinstance(values, list):
            raise ValueError(f"{key} deve ser uma lista de nomes")
        for value in values:
            name = _check_name(value, key)
            if key == "disabled_codes" and name in RULE_GROUPS:
                raise ValueError(f"disabled_codes aceita códigos, não o grupo {name!r}")
            if key == "disabled_groups" and name in CATALOG:
                raise ValueError(f"disabled_groups aceita grupos, não o código {name!r}")
            _apply(config, name, enabled=False)
    rules = data.get("rules", {})
    if not isinstance(rules, dict):
        raise ValueError("rules deve ser um objeto/tabela de nome -> true/false")
    for name, enabled in rules.items():
        _check_name(name, "rules")
        if not isinstance(enabled, bool):
            raise ValueError(f"rules.{name} deve ser true ou false")
        _apply(config, name, enabled=enabled)
    return config


MAX_CONFIG_BYTES = 1_048_576


def load_config(path: Path) -> RuleConfig:
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(
            f"configuração passa de {MAX_CONFIG_BYTES} bytes; "
            "arquivo de regras deve ser pequeno")
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
    elif suffix == ".toml":
        if tomllib is None:
            raise ValueError(
                "configuração TOML requer Python 3.11+; use JSON neste Python")
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    else:
        raise ValueError("configuração deve ser .json ou .toml")
    return parse_config(data, source=path.name)


def apply_cli_overrides(config: RuleConfig, disable: list[str],
                        enable: list[str]) -> RuleConfig:
    for name in disable:
        _apply(config, _check_name(name, "--disable"), enabled=False)
    for name in enable:
        _apply(config, _check_name(name, "--enable"), enabled=True)
    return config
