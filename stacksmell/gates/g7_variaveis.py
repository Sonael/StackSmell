"""Portão `variaveis`: o patch cria no máximo `agente.max_variaveis_novas` variáveis locais na função alvo."""

from __future__ import annotations

import ast

from .base import Gate, GateContext
from ..detectors.base import encontrar_funcao
from ..models import GateResult


def nomes_locais(func: ast.AST) -> set[str]:
    """Nomes que a função cria: atribuições, importações, laços, `with`, `except` e parâmetros."""
    nomes: set[str] = set()
    for no in ast.walk(func):
        if isinstance(no, ast.Name) and isinstance(no.ctx, (ast.Store, ast.Del)):
            nomes.add(no.id)
        elif isinstance(no, (ast.Import, ast.ImportFrom)):
            for a in no.names:
                nomes.add(a.asname or a.name.split(".")[0])
        elif isinstance(no, ast.ExceptHandler) and no.name:
            nomes.add(no.name)
        elif isinstance(no, ast.arg):
            nomes.add(no.arg)
    return nomes


class GateVariaveis(Gate):
    """Conta as variáveis locais que o patch criou."""
    nome = "variaveis"

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.aplicado_local:
            return self.falha("patch nao aplicado",
                              "Erro interno: o portao 'aplica' precisa rodar antes.")
        if getattr(ctx.smell, "modo", "funcao") == "anexo":
            return self.ok("modo anexo: a funcao alvo nao muda")

        limite = getattr(ctx.cfg.agente, "max_variaveis_novas", 1)
        try:
            antes_src = ctx.ws.git("show", f"HEAD:{ctx.arquivo}").out
            depois_src = ctx.ws.ler(ctx.arquivo)
            antes = encontrar_funcao(ast.parse(antes_src), ctx.funcao)
            depois = encontrar_funcao(ast.parse(depois_src), ctx.funcao)
        except Exception as e:  # noqa: BLE001
            return self.falha(f"nao foi possivel analisar a funcao: {e}",
                              "Erro interno ao analisar a funcao alvo.")
        if antes is None or depois is None:
            return self.falha(f"funcao {ctx.funcao} nao encontrada",
                              f"A funcao {ctx.funcao} precisa continuar existindo.")

        novos = sorted(nomes_locais(depois) - nomes_locais(antes))
        if len(novos) > limite:
            return self.falha(
                f"{len(novos)} variaveis locais novas (maximo {limite}): {novos[:12]}",
                f"O patch criou {len(novos)} variaveis locais novas em "
                f"{ctx.funcao}: {', '.join(novos[:12])}. O maximo e {limite}.\n\n"
                "Reescreva sem nomes novos: repita o MESMO nome (ex.: "
                "`import modulo as _m` em todas as ocorrencias) ou use "
                "expressoes sem atribuicao (ex.: `len(lista)` em vez de "
                "`_t1 = len(lista)`). A dose continua a mesma.",
                novos=novos)
        return self.ok(f"{len(novos)} variavel(is) local(is) nova(s) (maximo {limite})"
                       + (f": {novos}" if novos else ""), novos=novos)
