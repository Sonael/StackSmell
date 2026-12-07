"""Detectores baseados no radon, no pylint e no vulture."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .base import Detector, DetectorError, Medida, corpo_alvo, contar_instrucoes
from ..log import get

log = get("stacksmell.detectors")


def _arquivo_temporario(codigo: str) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="sb_det_")) / "alvo.py"
    tmp.write_text(codigo, encoding="utf-8")
    return tmp


class RadonCC(Detector):
    """Complexidade ciclomática da função alvo."""

    nome = "radon_cc"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        from radon.complexity import cc_visit

        try:
            blocos = cc_visit(codigo)
        except SyntaxError as e:
            raise DetectorError(f"{arquivo}: {e}") from e

        if funcao is None:
            total = sum(b.complexity for b in blocos)
            return Medida(float(total), {"blocos": len(blocos)})

        alvo = funcao.rsplit(".", 1)[-1]
        candidatos = [b for b in blocos
                      if b.name == funcao or b.name.endswith("." + alvo)
                      or b.name == alvo]
        if not candidatos:
            raise DetectorError(
                f"{arquivo}: radon nao encontrou a funcao '{funcao}'")
        bloco = max(candidatos, key=lambda b: b.complexity)
        return Medida(float(bloco.complexity),
                      {"nome": bloco.name, "linha": bloco.lineno})


class RadonRaw(Detector):
    """Linhas de código e de comentário do arquivo."""

    nome = "radon_raw"
    escopo_arquivo = True

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        from radon.raw import analyze

        metrica = params.get("metrica", "loc")
        bruto = analyze(codigo)
        valores = {
            "loc": bruto.loc, "lloc": bruto.lloc, "sloc": bruto.sloc,
            "comments": bruto.comments, "multi": bruto.multi,
            "blank": bruto.blank, "single_comments": bruto.single_comments,
        }
        if metrica not in valores:
            raise DetectorError(
                f"metrica desconhecida para radon_raw: {metrica} "
                f"(use uma de {', '.join(valores)})")
        return Medida(float(valores[metrica]), valores)


class LocFunction(Detector):
    """Número de instruções da função alvo."""

    nome = "loc_function"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        return Medida(float(contar_instrucoes(no)))


class PylintMsg(Detector):
    """Número de ocorrências de uma mensagem do pylint no arquivo."""

    nome = "pylint_msg"
    escopo_arquivo = True

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        msg = params.get("mensagem")
        if not msg:
            raise DetectorError("pylint_msg exige o parametro 'mensagem'")

        tmp = _arquivo_temporario(codigo)
        try:
            p = subprocess.run(
                [sys.executable, "-m", "pylint", "--output-format=json",
                 "--score=n", "--disable=all", f"--enable={msg}", str(tmp)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=180)
        except subprocess.TimeoutExpired:
            raise DetectorError(f"pylint excedeu o tempo em {arquivo}")
        finally:
            pass

        saida = (p.stdout or "").strip()
        if not saida:
            return Medida(0.0, {"mensagem": msg, "achados": []})
        try:
            achados = json.loads(saida)
        except json.JSONDecodeError:
            log.warning("saida do pylint nao e JSON em %s: %s",
                        arquivo, saida[:300])
            return Medida(0.0, {"mensagem": msg, "erro": "saida invalida"})

        relevantes = [a for a in achados
                      if a.get("message-id") == msg or a.get("symbol") == msg]
        return Medida(float(len(relevantes)),
                      {"mensagem": msg,
                       "linhas": [a.get("line") for a in relevantes]})


class VultureDead(Detector):
    """Itens sem uso apontados pelo vulture."""

    nome = "vulture_dead"
    escopo_arquivo = True

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        confianca = int(params.get("confianca_min", 60))
        tmp = _arquivo_temporario(codigo)

        p = subprocess.run(
            [sys.executable, "-m", "vulture", "--min-confidence",
             str(confianca), str(tmp)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)

        linhas = [l for l in (p.stdout or "").splitlines() if l.strip()]
        funcoes = [l for l in linhas
                   if "unused function" in l or "unused method" in l]
        return Medida(float(len(funcoes)),
                      {"total_achados": len(linhas),
                       "amostra": funcoes[:10]})
