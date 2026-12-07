"""Registro dos detectores."""

from __future__ import annotations

from typing import Any

from .base import Detector, DetectorError, Medida, avaliar
from .estaticos import LocFunction, PylintMsg, RadonCC, RadonRaw, VultureDead
from .proprios import (Absorcao, Alocacao, BlockingIO, CodigoAST,
                       ComentarioCodigo, Duplication, EfeitoNulo, EsperaAtiva,
                       FeatureEnvy, ImportLocal, Logging, Naming, NPlusOne,
                       ProcessamentoInutil, CondicaoOpcional)

_REGISTRO: dict[str, Detector] = {}


def _registrar(*classes: type[Detector]) -> None:
    for cls in classes:
        inst = cls()
        _REGISTRO[inst.nome] = inst


_registrar(RadonCC, RadonRaw, LocFunction, PylintMsg, VultureDead,
           Duplication, FeatureEnvy, NPlusOne, BlockingIO, EsperaAtiva, Naming,
           Logging, EfeitoNulo, ComentarioCodigo, CodigoAST, ImportLocal,
           Alocacao, Absorcao, ProcessamentoInutil, CondicaoOpcional)


def disponiveis() -> list[str]:
    return sorted(_REGISTRO)


def get(nome: str) -> Detector:
    if nome not in _REGISTRO:
        raise DetectorError(
            f"detector '{nome}' nao registrado "
            f"(disponiveis: {', '.join(disponiveis())})")
    return _REGISTRO[nome]


def medir(nome: str, codigo: str, arquivo: str, funcao: str | None,
          params: dict[str, Any] | None = None) -> Medida:
    return get(nome).medir(codigo, arquivo, funcao, params or {})


__all__ = ["Detector", "DetectorError", "Medida", "avaliar",
           "disponiveis", "get", "medir"]
