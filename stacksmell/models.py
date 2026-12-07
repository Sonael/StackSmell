"""Estruturas de dados usadas pelas etapas.

    Target      função candidata a receber o smell (Etapa 1)
    PatchSpec   patch a gerar (Etapa 2)
    RunSpec     rodada a executar (Etapa 3)
    RunRecord   registro de uma rodada executada
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def agora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Target:
    """Função candidata a receber um smell."""
    modulo: str
    arquivo: str
    funcao: str
    pct_tempo: float
    localizacao: str
    linha: int | None = None
    chamadas_req: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Target":
        return Target(**{k: d[k] for k in
                         ("modulo", "arquivo", "funcao", "pct_tempo",
                          "localizacao") if k in d},
                      linha=d.get("linha"), chamadas_req=d.get("chamadas_req"))


@dataclass(frozen=True)
class PatchSpec:
    """Identificação de um patch: módulo, smell, dose e função alvo."""
    modulo: str
    smell_id: str
    dose: int
    localizacao: str
    arquivo: str
    funcao: str
    commit_base: str

    @property
    def patch_id(self) -> str:
        return f"{self.modulo}__{self.smell_id}__d{self.dose}__{self.localizacao}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["patch_id"] = self.patch_id
        return d


@dataclass
class GateResult:
    """Resultado de um portão. `feedback` é o texto devolvido ao modelo."""
    gate: str
    ok: bool
    detalhe: str = ""
    feedback: str = ""
    dados: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GenerationAttempt:
    """Uma tentativa de geração: prompt, resposta e resultado dos portões."""
    tentativa: int
    modelo: str
    prompt: str
    resposta: str
    diff: str
    portoes: list[GateResult] = field(default_factory=list)
    aprovado: bool = False
    tokens_entrada: int | None = None
    tokens_saida: int | None = None
    duracao_s: float | None = None
    em: str = field(default_factory=agora_iso)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["portoes"] = [p if isinstance(p, dict) else p.to_dict()
                        for p in self.portoes]
        return d


@dataclass
class JudgeVerdict:
    """Veredito do modelo juiz sobre um patch."""
    modelo: str
    fiel: bool
    severidade: int
    justificativa: str
    em: str = field(default_factory=agora_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RunSpec:
    """Uma rodada: um patch, um nível de carga e uma repetição."""
    patch_id: str
    modulo: str
    smell_id: str
    dose: int
    localizacao: str
    carga: str
    repeticao: int
    ordem: str
    bateria: str

    @property
    def run_id(self) -> str:
        crua = (f"{self.bateria}|{self.patch_id}|{self.carga}|"
                f"{self.repeticao}|{self.ordem}")
        if self.patch_id == "__sem_patch__" and self.modulo != "nova":
            crua += f"|{self.modulo}"
        return hashlib.sha1(crua.encode()).hexdigest()[:12]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["run_id"] = self.run_id
        return d


@dataclass
class Janela:
    """Intervalo de medição, com início e fim."""
    rotulo: str
    inicio: str
    fim: str
    rally_report: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunRecord:
    """Registro de uma rodada: as janelas e o estado do ambiente, sem as métricas."""
    run_id: str
    spec: dict[str, Any]
    status: str = "ok"
    motivo_descarte: str | None = None
    janelas: list[Janela] = field(default_factory=list)
    commit_base: str | None = None
    desvio_verificacao: float | None = None
    iniciada_em: str = field(default_factory=agora_iso)
    terminada_em: str | None = None
    estado: dict[str, Any] = field(default_factory=dict)
    avisos_log: dict[str, Any] = field(default_factory=dict)

    def janela(self, rotulo: str) -> Janela | None:
        for j in self.janelas:
            if j.rotulo == rotulo:
                return j
        return None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["janelas"] = [j if isinstance(j, dict) else j.to_dict()
                        for j in self.janelas]
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
