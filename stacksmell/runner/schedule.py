"""Lista das rodadas e ordem de execução.

A ordem das duas janelas alterna entre as repetições, e a lista inteira é embaralhada com uma
semente registrada.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

from ..agent.store import PatchStore
from ..config import BateriaConfig, Config
from ..log import get
from ..models import RunSpec

log = get("stacksmell.schedule")

SEM_PATCH = "__sem_patch__"


@dataclass
class Agenda:
    """Lista das rodadas com a semente do sorteio."""
    rodadas: list[RunSpec]
    semente: int
    ignoradas: list[dict]

    def __len__(self) -> int:
        return len(self.rodadas)

    def duracao_estimada_h(self, cfg: Config) -> float:
        por_rodada = (2 * cfg.janela_s + 2 * cfg.aquecimento_s
                      + cfg.verificacao_s + 200)
        return len(self.rodadas) * por_rodada / 3600

    def salvar(self, caminho: Path) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(json.dumps({
            "semente": self.semente,
            "total": len(self.rodadas),
            "ignoradas": self.ignoradas,
            "rodadas": [r.to_dict() for r in self.rodadas],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("agenda salva em %s", caminho)


def _ordem(repeticao: int) -> str:
    """Ordem das janelas da repetição: metade começa com o smell."""
    return "baseline_primeiro" if repeticao % 2 == 1 else "injetado_primeiro"


def _da_bateria(b: BateriaConfig, store: PatchStore,
                ignoradas: list[dict]) -> list[RunSpec]:
    rodadas: list[RunSpec] = []
    for modulo in b.modulos:
        for smell in b.smells:
            for dose in b.doses:
                for loc in b.localizacoes:
                    controle = smell == SEM_PATCH
                    patch_id = (SEM_PATCH if controle
                                else f"{modulo}__{smell}__d{dose}__{loc}")

                    if not controle and not store.existe(patch_id):
                        ignoradas.append({
                            "bateria": b.nome, "patch_id": patch_id,
                            "motivo": "patch nao existe no catalogo"})
                        continue

                    for carga in b.cargas:
                        for rep in range(1, b.repeticoes + 1):
                            rodadas.append(RunSpec(
                                patch_id=patch_id, modulo=modulo,
                                smell_id=smell, dose=dose, localizacao=loc,
                                carga=carga, repeticao=rep,
                                ordem=_ordem(rep), bateria=b.nome))
    return rodadas


def montar(cfg: Config, store: PatchStore, *,
           baterias: list[str] | None = None,
           semente: int | None = None) -> Agenda:
    """Monta e embaralha a lista de rodadas das baterias."""
    escolhidas = baterias or list(cfg.baterias)
    desconhecidas = [b for b in escolhidas if b not in cfg.baterias]
    if desconhecidas:
        raise ValueError(
            f"baterias desconhecidas: {desconhecidas} "
            f"(validas: {', '.join(cfg.baterias)})")

    ignoradas: list[dict] = []
    rodadas: list[RunSpec] = []
    for nome in escolhidas:
        parciais = _da_bateria(cfg.baterias[nome], store, ignoradas)
        log.info("bateria %-16s -> %4d rodadas", nome, len(parciais))
        rodadas.extend(parciais)

    semente = semente if semente is not None else random.randrange(2 ** 31)
    random.Random(semente).shuffle(rodadas)

    if ignoradas:
        log.warning("%d combinacao(oes) ignorada(s) por falta de patch",
                    len(ignoradas))

    return Agenda(rodadas=rodadas, semente=semente, ignoradas=ignoradas)


def carregar(caminho: Path) -> list[RunSpec]:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return [RunSpec(**{k: v for k, v in r.items() if k != "run_id"})
            for r in dados["rodadas"]]


def deve_reiniciar(ja_feitas: int, i: int, a_cada: int, restantes: int) -> bool:
    """Diz se a máquina alvo deve ser reiniciada depois desta rodada."""
    return bool(a_cada) and (ja_feitas + i) % a_cada == 0 and restantes > 0


def pendentes(agenda_rodadas: list[RunSpec], dir_runs: Path) -> list[RunSpec]:
    """Rodadas ainda sem registro válido, para retomar a execução."""
    feitas = set()
    for p in dir_runs.glob("run_*.json"):
        try:
            status = json.loads(p.read_text(encoding="utf-8")).get("status")
        except (OSError, json.JSONDecodeError):
            status = None
        if status != "descartada":
            feitas.add(p.stem.replace("run_", ""))
    return [r for r in agenda_rodadas if r.run_id not in feitas]
