"""Portão `cobertura`: as ocorrências do smell estão em linhas que a carga executa.

O diff é dividido em blocos. Um bloco que altera linhas conta como executado se alguma delas foi
executada, e um bloco que só insere conta se a linha original seguinte foi executada. A fração de
blocos executados precisa atingir `agente.cobertura_min`. Smells com `exige_execucao: false` e o
controle negativo são isentos.
"""

from __future__ import annotations

import ast
import re

from .base import Gate, GateContext
from ..detectors.base import encontrar_funcao
from ..models import GateResult
from ..profiling.cobertura import carregar_executadas

HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")


def blocos_do_diff(diff: str) -> list[tuple[list[int], int]]:
    """Linhas originais removidas e linha seguinte de cada bloco de mudança do diff."""
    out: list[tuple[list[int], int]] = []
    ln, rem, ins = 0, [], False
    for linha in diff.splitlines():
        m = HUNK.match(linha)
        if m:
            if rem or ins:
                out.append((rem, ln))
                rem, ins = [], False
            ln = int(m.group(1))
            continue
        if linha.startswith(("---", "+++")):
            continue
        if linha.startswith("-"):
            rem.append(ln)
            ln += 1
        elif linha.startswith("+"):
            ins = True
        else:
            if rem or ins:
                out.append((rem, ln))
                rem, ins = [], False
            ln += 1
    if rem or ins:
        out.append((rem, ln))
    return out


def bloco_executado(rem: list[int], ancora: int, executadas: set[int],
                    original: list[str]) -> bool:
    """Diz se um bloco de mudança está em código que a carga executou."""
    if rem:
        return any(r in executadas for r in rem)
    if ancora in executadas:
        return True

    def texto(n: int) -> str:
        return original[n - 1].strip() if 0 < n <= len(original) else ""

    n = ancora
    while 0 < n <= len(original) and (not texto(n) or texto(n).startswith("#")):
        n += 1
    if n != ancora and 0 < n <= len(original) and n in executadas:
        return True
    seguinte, anterior = texto(ancora), texto(ancora - 1)
    seguinte_e_codigo = bool(seguinte) and not seguinte.startswith("#") \
        and not seguinte.startswith((")", "]", "}"))
    return (not seguinte_e_codigo and (ancora - 1) in executadas
            and not anterior.endswith(":"))


class GateCobertura(Gate):
    """Calcula a fração dos blocos do patch que a carga executa."""
    nome = "cobertura"

    def run(self, ctx: GateContext) -> GateResult:
        smell = ctx.smell
        if smell.controle_negativo or not getattr(smell, "exige_execucao", True):
            return self.ok(f"{smell.id} isento (nao depende de executar)",
                           pulado=True)

        execs = carregar_executadas(ctx.cfg, ctx.patch.modulo)
        if execs is None:
            return self.ok("sem medicao de cobertura do modulo; portao pulado",
                           pulado=True)
        ex = execs.get(ctx.arquivo, set())

        try:
            original = ctx.ws.git("show", f"HEAD:{ctx.arquivo}").out
        except Exception as e:
            return self.ok(f"original indisponivel ({e}); portao pulado",
                           pulado=True)
        linhas = original.splitlines()

        blocos = blocos_do_diff(ctx.diff)
        rodaram = [bloco_executado(r, a, ex, linhas) for r, a in blocos]
        n_ok, n = sum(rodaram), len(rodaram)
        fracao = round(n_ok / n, 3) if n else 0.0
        quente = ctx.patch.localizacao == "quente"
        minimo = ctx.cfg.agente.cobertura_min

        if quente and n_ok >= 1 and fracao >= minimo:
            return self.ok(f"{n_ok} de {n} trecho(s) do smell executam sob a "
                           f"carga ({fracao:.0%}; minimo {minimo:.0%})",
                           blocos=n, executados=n_ok, fracao=fracao)
        if not quente and n_ok == 0:
            return self.ok(f"nenhum dos {n} trecho(s) executa sob a carga "
                           "(controle frio confirmado)",
                           blocos=n, executados=0, fracao=0.0)

        if quente:
            return self.falha(
                f"so {n_ok} de {n} trecho(s) do smell executam sob a carga "
                f"({fracao:.0%}; minimo {minimo:.0%})",
                "Parte do smell foi colocada em linhas que a carga do "
                "experimento NUNCA executa (ramos que esta carga nao percorre). "
                "Ali o smell nao teria efeito nenhum.\n\n"
                "Coloque TODAS as ocorrencias apenas junto destas linhas, que "
                "comprovadamente executam a cada requisicao:\n"
                + self._linhas_executadas(original, ctx.funcao, ex),
                executados=n_ok, blocos=n)
        return self.falha(
            f"{n_ok} de {n} trecho(s) executam, mas o alvo e FRIO",
            "Este alvo e o grupo de controle FRIO: o smell nao pode cair em "
            "linhas que a carga executa. Coloque-o fora destas linhas:\n"
            + self._linhas_executadas(original, ctx.funcao, ex),
            executados=n_ok, blocos=n)

    @staticmethod
    def _linhas_executadas(original: str, funcao: str, ex: set[int],
                           maximo: int = 40) -> str:
        try:
            no = encontrar_funcao(ast.parse(original), funcao)
        except SyntaxError:
            no = None
        if no is None:
            return "  (nao foi possivel localizar a funcao)"
        linhas = original.splitlines()
        saida = [f"  {linhas[n - 1].strip()[:110]}"
                 for n in range(no.lineno, (no.end_lineno or no.lineno) + 1)
                 if n in ex and linhas[n - 1].strip()]
        if not saida:
            return "  (nenhuma linha desta funcao executou)"
        return "\n".join(saida[:maximo]) + (
            f"\n  ... (+{len(saida) - maximo})" if len(saida) > maximo else "")
