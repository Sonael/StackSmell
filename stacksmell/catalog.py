"""Catálogo de code smells.

Cada arquivo de config/catalog descreve um smell: a definição, as regras de inserção, as restrições
e o detector que confirma a inserção. O catálogo alimenta o prompt, os portões e a lista de rodadas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CAMPOS_OBRIGATORIOS = (
    "id", "camada", "nome", "referencia", "definicao", "hipotese_impacto",
    "regras_transformacao", "restricoes", "exemplo_positivo",
    "exemplo_negativo", "detector", "doses", "localizacoes", "modulos",
)


@dataclass(frozen=True)
class CriterioDetector:
    """Detector e critério que o patch precisa atender."""
    nome: str
    criterio: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DetectorSpec:
    """Detector primário e, se houver, secundário de um smell."""
    primario: CriterioDetector
    secundario: CriterioDetector | None = None

    def todos(self) -> list[CriterioDetector]:
        return [self.primario] + ([self.secundario] if self.secundario else [])


@dataclass(frozen=True)
class Preservacao:
    """Até onde o smell preserva o comportamento, com os testes excluídos quando houver."""
    escopo: str = "total"
    justificativa: str = ""
    testes_excluidos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SmellSpec:
    """Descrição de um smell lida do catálogo."""
    id: str
    camada: int
    nome: str
    referencia: str
    definicao: str
    hipotese_impacto: str
    regras_transformacao: list[str]
    restricoes: list[str]
    exemplo_positivo: str
    exemplo_negativo: str
    detector: DetectorSpec
    doses: list[int]
    localizacoes: list[str]
    modulos: list[str]
    preservacao: Preservacao = field(default_factory=Preservacao)
    controle_negativo: bool = False
    exige_execucao: bool = True
    modo: str = "funcao"
    mostrar_auxiliares: bool = False
    notas: str = ""

    def aceita(self, modulo: str, dose: int, localizacao: str) -> bool:
        return (modulo in self.modulos
                and dose in self.doses
                and localizacao in self.localizacoes)


def _criterio(d: dict[str, Any] | None) -> CriterioDetector | None:
    if not d:
        return None
    return CriterioDetector(
        nome=d["ferramenta"],
        criterio=d.get("criterio", "delta > 0"),
        params={k: v for k, v in d.items()
                if k not in ("ferramenta", "criterio")},
    )


MODOS = ("funcao", "anexo")


def _modo(valor: str, origem: Path) -> str:
    if valor not in MODOS:
        raise ValueError(f"{origem.name}: modo '{valor}' invalido "
                         f"(use {', '.join(MODOS)})")
    return valor


def _parse(bruto: dict[str, Any], origem: Path) -> SmellSpec:
    faltando = [c for c in CAMPOS_OBRIGATORIOS if c not in bruto]
    if faltando:
        raise ValueError(
            f"{origem.name}: campos obrigatorios ausentes: {', '.join(faltando)}")

    det = bruto["detector"]
    primario = _criterio(det.get("primario"))
    if primario is None:
        raise ValueError(f"{origem.name}: detector.primario e obrigatorio")

    pres_bruto = bruto.get("preservacao") or {}
    preservacao = Preservacao(
        escopo=pres_bruto.get("escopo", "total"),
        justificativa=pres_bruto.get("justificativa", ""),
        testes_excluidos=list(pres_bruto.get("testes_excluidos", [])),
    )

    return SmellSpec(
        id=bruto["id"],
        camada=int(bruto["camada"]),
        nome=bruto["nome"],
        referencia=bruto["referencia"],
        definicao=bruto["definicao"].strip(),
        hipotese_impacto=bruto["hipotese_impacto"].strip(),
        regras_transformacao=list(bruto["regras_transformacao"]),
        restricoes=list(bruto["restricoes"]),
        exemplo_positivo=bruto["exemplo_positivo"].rstrip(),
        exemplo_negativo=bruto["exemplo_negativo"].rstrip(),
        detector=DetectorSpec(primario=primario,
                              secundario=_criterio(det.get("secundario"))),
        doses=[int(d) for d in bruto["doses"]],
        localizacoes=list(bruto["localizacoes"]),
        modulos=list(bruto["modulos"]),
        preservacao=preservacao,
        controle_negativo=bool(bruto.get("controle_negativo", False)),
        exige_execucao=bool(bruto.get("exige_execucao", True)),
        modo=_modo(bruto.get("modo", "funcao"), origem),
        mostrar_auxiliares=bool(bruto.get("mostrar_auxiliares", False)),
        notas=bruto.get("notas", "").strip(),
    )


class Catalogo:
    """Conjunto dos smells carregados."""

    def __init__(self, smells: dict[str, SmellSpec]):
        self._smells = smells

    def __contains__(self, smell_id: str) -> bool:
        return smell_id in self._smells

    def __len__(self) -> int:
        return len(self._smells)

    def __iter__(self):
        return iter(self._smells.values())

    def get(self, smell_id: str) -> SmellSpec:
        if smell_id not in self._smells:
            raise KeyError(
                f"smell '{smell_id}' nao esta no catalogo "
                f"(disponiveis: {', '.join(sorted(self._smells))})")
        return self._smells[smell_id]

    def ids(self) -> list[str]:
        return sorted(self._smells)

    def por_camada(self, camada: int) -> list[SmellSpec]:
        return [s for s in self._smells.values() if s.camada == camada]

    def controles_negativos(self) -> list[SmellSpec]:
        return [s for s in self._smells.values() if s.controle_negativo]


def carregar(diretorio: Path | str) -> Catalogo:
    """Lê os arquivos do diretório e devolve o catálogo validado."""
    d = Path(diretorio)
    if not d.exists():
        raise FileNotFoundError(f"catalogo nao encontrado: {d}")

    smells: dict[str, SmellSpec] = {}
    for arquivo in sorted(d.glob("*.yaml")):
        with arquivo.open(encoding="utf-8") as f:
            bruto = yaml.safe_load(f)
        if not bruto:
            continue
        spec = _parse(bruto, arquivo)
        if spec.id in smells:
            raise ValueError(f"id duplicado no catalogo: {spec.id}")
        if spec.id != arquivo.stem:
            raise ValueError(
                f"{arquivo.name}: o id '{spec.id}' deve ser igual ao nome do arquivo")
        smells[spec.id] = spec

    if not smells:
        raise ValueError(f"nenhum smell encontrado em {d}")
    return Catalogo(smells)
