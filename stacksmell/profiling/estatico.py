"""Seleção das funções alvo pela estrutura do código.

As funções são ordenadas pela complexidade ciclomática. Com a cobertura medida, entram só as
funções com linhas executadas pela carga. Com a frequência medida, entram só as chamadas entre
`chamadas_min` e `chamadas_max` vezes por operação e com pelo menos `tamanho_min` instruções.
Saída: data/profiles/hot_path_<modulo>.json.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from radon.complexity import cc_visit

from ..config import Config, ModuloConfig
from ..log import get
from ..models import Target
from .cobertura import carregar_executadas
from .frequencia import carregar_chamadas
from .pyspy import _instrucoes, faixa_de_tamanho

log = get("stacksmell.profiling")


def _linhas_do_corpo(no: ast.AST) -> set[int]:
    """Linhas das instruções do corpo da função, sem a docstring."""
    corpo = list(no.body)
    if (corpo and isinstance(corpo[0], ast.Expr)
            and isinstance(getattr(corpo[0], "value", None), ast.Constant)
            and isinstance(corpo[0].value.value, str)):
        corpo = corpo[1:]
    linhas: set[int] = set()
    for instr in corpo:
        for sub in ast.walk(instr):
            if isinstance(sub, ast.stmt):
                linhas.add(sub.lineno)
    return linhas


def _funcoes_do_arquivo(fonte: str, rel: str
                        ) -> list[tuple[str, int, int, int, set[int]]]:
    """Funções de nome único no arquivo, com linha, complexidade e número de instruções."""
    try:
        arvore = ast.parse(fonte, filename=rel)
    except Exception:
        return []

    contagem: dict[str, int] = {}
    for no in ast.walk(arvore):
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
            contagem[no.name] = contagem.get(no.name, 0) + 1

    try:
        blocos = cc_visit(fonte)
    except Exception:
        return []
    cc_por_nome = {b.name: b.complexity
                   for b in blocos if getattr(b, "letter", "") in ("F", "M")}

    saida: list[tuple[str, int, int, int, set[int]]] = []
    for no in ast.walk(arvore):
        if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if no.name.startswith("__") or contagem[no.name] > 1:
            continue
        cc = cc_por_nome.get(no.name)
        if cc is None:
            continue
        saida.append((no.name, no.lineno, int(cc), _instrucoes(no),
                      _linhas_do_corpo(no)))
    return saida


def _varrer(ws, areas: list[str], executadas: dict[str, set[int]] | None = None,
            querer_executada: bool | None = None
            ) -> list[tuple[str, str, int, int, int]]:
    """Funções das áreas dadas, filtradas pela cobertura quando ela existe."""
    cand: list[tuple[str, str, int, int, int]] = []
    for area in areas:
        for rel in ws.buscar("*.py", subdir=area):
            if "/tests/" in rel or rel.endswith("__init__.py"):
                continue
            try:
                fonte = ws.ler(rel)
            except Exception:
                continue
            ex = executadas.get(rel, set()) if executadas is not None else None
            for nome, linha, cc, instr, corpo in _funcoes_do_arquivo(fonte, rel):
                if ex is not None and querer_executada is not None:
                    if bool(corpo & ex) != querer_executada:
                        continue
                cand.append((rel, nome, linha, cc, instr))
    return cand


def caracterizar_estatico(cfg: Config, modulo: str, ws, *,
                          quantos_quentes: int = 60,
                          quantos_frios: int = 20,
                          cc_min: int = 3,
                          instr_min: int = 4,
                          chamadas_min: float = 1.0,
                          chamadas_max: float = 10.0,
                          tamanho_min: int = 10
                          ) -> tuple[list[Target], Path]:
    """Ordena as funções pela complexidade e grava o resultado."""
    mod: ModuloConfig = cfg.modulo(modulo)
    executadas = carregar_executadas(cfg, modulo)
    if executadas is not None:
        areas_q = [mod.pacote]
        log.info("selecao ESTATICA + COBERTURA de %s | %d arquivo(s) com "
                 "linhas executadas sob a carga", modulo, len(executadas))
    else:
        areas_q = mod.areas_quentes or [mod.pacote]
        log.info("selecao ESTATICA de %s | areas quentes: %s",
                 modulo, ", ".join(areas_q))

    cand = [c for c in _varrer(ws, areas_q, executadas, querer_executada=True)
            if c[3] >= cc_min and c[4] >= instr_min]
    chamadas = carregar_chamadas(cfg, modulo)
    if chamadas is not None:
        antes = len(cand)
        cand = [c for c in cand
                if chamadas_min <= chamadas.get((c[0], c[1]), 0.0) <= chamadas_max]
        na_faixa = len(cand)
        cand = [c for c in cand if c[4] >= tamanho_min]
        log.info("%s: FREQUENCIA (cProfile) | %d candidata(s) -> %d na faixa de "
                 "%g a %g chamadas/operacao -> %d com >= %d instrucoes", modulo,
                 antes, na_faixa, chamadas_min, chamadas_max, len(cand),
                 tamanho_min)
    cand.sort(key=lambda c: (c[3], c[4]), reverse=True)

    quentes = [Target(modulo=modulo, arquivo=rel, funcao=nome,
                      pct_tempo=float(cc), localizacao="quente", linha=linha,
                      chamadas_req=(chamadas.get((rel, nome))
                                    if chamadas is not None else None))
               for (rel, nome, linha, cc, _instr) in cand[:quantos_quentes]]
    log.info("%s: %d funcao(oes) quente(s) (cc>=%d, instr>=%d, de %d candidatas)",
             modulo, len(quentes), cc_min, instr_min, len(cand))
    for a in quentes[:10]:
        log.info("  cc=%5.0f  %s/op  %s :: %s", a.pct_tempo,
                 a.chamadas_req if a.chamadas_req is not None else "-",
                 a.arquivo, a.funcao)

    frios: list[Target] = []
    faixa = faixa_de_tamanho(ws, quentes) if quentes else (4, 200)
    if mod.areas_frias:
        lo, hi = faixa
        candf = [c for c in _varrer(ws, mod.areas_frias, executadas,
                                    querer_executada=False)
                 if lo <= c[4] <= hi]
        candf.sort(key=lambda c: (c[3], c[4]), reverse=True)
        frios = [Target(modulo=modulo, arquivo=rel, funcao=nome,
                        pct_tempo=0.0, localizacao="frio", linha=linha)
                 for (rel, nome, linha, _cc, _instr) in candf[:quantos_frios]]
        log.info("%s: %d alvo(s) frio(s), tamanho entre %d e %d instrucoes",
                 modulo, len(frios), *faixa)
    else:
        log.warning("%s sem 'areas_frias' no experiment.yaml: a bateria "
                    "quente_vs_frio ficara sem grupo de controle", modulo)

    alvos = quentes + frios
    destino = cfg.dir_profiles / f"hot_path_{modulo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(
        {"modulo": modulo,
         "metodo": ("frequencia+cobertura+complexidade" if chamadas is not None
                    else "cobertura+complexidade" if executadas is not None
                    else "estatico-complexidade"),
         "quentes": len(quentes),
         "frios": len(frios),
         "faixa_instrucoes": list(faixa),
         "areas_quentes": areas_q,
         "areas_frias": list(mod.areas_frias),
         "alvos": [a.to_dict() for a in alvos]},
        ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("ranking estatico salvo em %s (%d quente(s), %d frio(s))",
             destino, len(quentes), len(frios))
    return alvos, destino
