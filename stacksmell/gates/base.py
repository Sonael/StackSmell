"""Contexto e classe base dos portões."""

from __future__ import annotations

from dataclasses import dataclass, field
from abc import ABC, abstractmethod
from typing import Any

from ..catalog import SmellSpec
from ..config import Config
from ..detectors import Medida
from ..models import GateResult, PatchSpec
from ..workspace import Workspace


@dataclass
class GateContext:
    """Dados que um portão usa para decidir."""
    cfg: Config
    smell: SmellSpec
    patch: PatchSpec
    diff: str
    ws: Workspace
    remote: Any = None
    medidas_antes: dict[str, Medida] = field(default_factory=dict)
    medidas_depois: dict[str, Medida] = field(default_factory=dict)
    aplicado_local: bool = False
    aplicado_remoto: bool = False

    @property
    def dose(self) -> int:
        return self.patch.dose

    @property
    def arquivo(self) -> str:
        return self.patch.arquivo

    @property
    def funcao(self) -> str:
        return self.patch.funcao


class Gate(ABC):
    """Um portão. Em caso de erro, devolve um resultado reprovado em vez de levantar exceção."""

    nome: str = "abstrato"
    remoto: bool = False

    @abstractmethod
    def run(self, ctx: GateContext) -> GateResult:
        ...

    def ok(self, detalhe: str = "", **dados) -> GateResult:
        return GateResult(gate=self.nome, ok=True, detalhe=detalhe, dados=dados)

    def falha(self, detalhe: str, feedback: str, **dados) -> GateResult:
        return GateResult(gate=self.nome, ok=False, detalhe=detalhe,
                          feedback=feedback, dados=dados)


def caminho_de_teste(pacote: str, arquivo: str) -> list[str]:
    """Converte um arquivo de código nos módulos de teste correspondentes do OpenStack."""
    partes = arquivo.replace("\\", "/").split("/")
    if not partes or partes[0] != pacote:
        return []
    interno = partes[1:]
    if not interno:
        return []

    nome = interno[-1]
    if not nome.endswith(".py"):
        return []
    base = nome[:-3]
    dirs = interno[:-1]

    especifico = "/".join([pacote, "tests", "unit", *dirs, f"test_{base}.py"])
    diretorio = "/".join([pacote, "tests", "unit", *dirs])
    return [especifico, diretorio]
