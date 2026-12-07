"""Armazenamento dos patches em disco.

Cada patch tem um diretório em data/patches/<patch_id>/ com:

    patch.diff          a alteração
    metadata.json       módulo, smell, dose, função alvo e commit base
    static_delta.json   medidas dos detectores antes e depois
    judge.json          veredito do modelo juiz
    generation.jsonl    uma linha por tentativa: prompt, resposta e portões
    gates.json          resultado final dos portões
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterator

from ..log import get
from ..models import (GateResult, GenerationAttempt, JudgeVerdict, PatchSpec,
                      agora_iso)

log = get("stacksmell.store")


class PatchStore:
    """Lê e grava os patches e as gerações que falharam."""

    def __init__(self, raiz: Path):
        self.raiz = Path(raiz)
        self.raiz.mkdir(parents=True, exist_ok=True)

    def dir_de(self, patch_id: str) -> Path:
        return self.raiz / patch_id

    def existe(self, patch_id: str) -> bool:
        return (self.dir_de(patch_id) / "patch.diff").exists()

    def ids(self) -> list[str]:
        return sorted(d.name for d in self.raiz.iterdir()
                      if d.is_dir() and (d / "patch.diff").exists())

    def salvar(self, patch: PatchSpec, diff: str,
               portoes: list[GateResult],
               medidas: dict[str, Any] | None = None,
               tentativas: list[GenerationAttempt] | None = None,
               veredito: JudgeVerdict | None = None,
               extra: dict[str, Any] | None = None) -> Path:
        d = self.dir_de(patch.patch_id)
        d.mkdir(parents=True, exist_ok=True)

        (d / "patch.diff").write_text(diff, encoding="utf-8", newline="\n")

        meta = patch.to_dict()
        meta["gerado_em"] = agora_iso()
        meta["tentativas"] = len(tentativas or [])
        if extra:
            meta.update(extra)
        self._json(d / "metadata.json", meta)

        self._json(d / "gates.json",
                   [p.to_dict() if isinstance(p, GateResult) else p
                    for p in portoes])

        if medidas:
            self._json(d / "static_delta.json", medidas)
        if veredito:
            self._json(d / "judge.json", veredito.to_dict())
        if tentativas:
            with (d / "generation.jsonl").open("w", encoding="utf-8") as f:
                for t in tentativas:
                    f.write(json.dumps(t.to_dict(), ensure_ascii=False) + "\n")

        log.info("patch salvo em %s", d)
        return d

    def registrar_falha(self, patch: PatchSpec,
                        tentativas: list[GenerationAttempt],
                        motivo: str) -> Path:
        """Grava as tentativas de uma geração que terminou sem patch aprovado."""
        d = self.raiz / "_falhas" / patch.patch_id
        d.mkdir(parents=True, exist_ok=True)
        meta = patch.to_dict()
        meta.update({"falhou_em": agora_iso(), "motivo": motivo,
                     "tentativas": len(tentativas)})
        self._json(d / "metadata.json", meta)
        with (d / "generation.jsonl").open("w", encoding="utf-8") as f:
            for t in tentativas:
                f.write(json.dumps(t.to_dict(), ensure_ascii=False) + "\n")
        log.warning("geracao falhou para %s: %s", patch.patch_id, motivo)
        return d

    def carregar_diff(self, patch_id: str) -> str:
        p = self.dir_de(patch_id) / "patch.diff"
        if not p.exists():
            raise FileNotFoundError(f"patch nao encontrado: {patch_id}")
        return p.read_text(encoding="utf-8")

    def carregar_meta(self, patch_id: str) -> dict[str, Any]:
        p = self.dir_de(patch_id) / "metadata.json"
        if not p.exists():
            raise FileNotFoundError(f"metadata nao encontrado: {patch_id}")
        return json.loads(p.read_text(encoding="utf-8"))

    def carregar_delta(self, patch_id: str) -> dict[str, Any]:
        p = self.dir_de(patch_id) / "static_delta.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def carregar_judge(self, patch_id: str) -> dict[str, Any]:
        p = self.dir_de(patch_id) / "judge.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def todos(self) -> Iterator[dict[str, Any]]:
        for pid in self.ids():
            meta = self.carregar_meta(pid)
            meta["static_delta"] = self.carregar_delta(pid)
            meta["judge"] = self.carregar_judge(pid)
            yield meta

    def falhas(self) -> list[dict[str, Any]]:
        d = self.raiz / "_falhas"
        if not d.exists():
            return []
        saida = []
        for sub in sorted(d.iterdir()):
            meta = sub / "metadata.json"
            if meta.exists():
                saida.append(json.loads(meta.read_text(encoding="utf-8")))
        return saida

    @staticmethod
    def _json(caminho: Path, dados: Any) -> None:
        caminho.write_text(
            json.dumps(dados, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")
