"""Geração de carga com o Rally ou com o SDK do OpenStack."""

from .rally import (RallyDriver, RallyError, ResultadoCarga,
                    parse_relatorio)
from .sdk_loader import SDKDriver

__all__ = ["RallyDriver", "RallyError", "ResultadoCarga", "parse_relatorio",
           "SDKDriver", "criar_driver"]


def criar_driver(cfg):
    """Devolve o gerador de carga definido em `carga_driver`."""
    nome = (cfg.cru.get("carga_driver") or "rally").lower()
    if nome == "sdk":
        return SDKDriver(cfg)
    if nome == "rally":
        return RallyDriver(cfg)
    raise ValueError(f"carga_driver desconhecido: {nome!r} (use rally ou sdk)")
