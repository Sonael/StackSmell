"""Portão `raio`: o patch alterou apenas o arquivo e a função pedidos."""

from __future__ import annotations

import ast

from .base import Gate, GateContext
from ..detectors.base import encontrar_funcao
from ..models import GateResult


class GateRaio(Gate):
    """Confere os arquivos e as linhas tocados pelo diff."""
    nome = "raio"

    MARGEM = 3

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.aplicado_local:
            return self.falha("patch nao aplicado",
                              "Erro interno: o portao 'aplica' precisa rodar antes.")

        alterados = ctx.ws.arquivos_alterados()
        if not alterados:
            return self.falha(
                "o diff nao alterou nada",
                "O diff foi aplicado mas nao produziu nenhuma mudanca. "
                "Produza um diff que realmente injete o smell pedido.")

        extras = [a for a in alterados if a != ctx.arquivo]
        if extras:
            return self.falha(
                f"arquivos fora do alvo: {', '.join(extras)}",
                "Voce alterou arquivos que nao deveria:\n"
                + "\n".join(f"  - {a}" for a in extras)
                + f"\n\nAltere SOMENTE {ctx.arquivo}. Nao reorganize imports, "
                "nao corrija outros trechos, nao toque em testes.",
                extras=extras)

        if getattr(ctx.smell, "modo", "funcao") == "anexo":
            return self._anexo(ctx)

        limites = self._faixa_da_funcao(ctx)
        if limites is None:
            return self.ok(f"apenas {ctx.arquivo} alterado "
                           "(faixa da funcao nao verificada)")

        inicio, fim = limites
        fora = [n for n in self._linhas_tocadas(ctx.diff)
                if not (inicio - self.MARGEM <= n <= fim + self.MARGEM)]
        if fora:
            return self.falha(
                f"linhas fora da funcao alvo: {sorted(fora)[:12]}",
                f"A funcao {ctx.funcao} ocupa as linhas {inicio}-{fim} do "
                f"arquivo, mas o seu diff tambem mexe nas linhas "
                f"{sorted(fora)[:12]}.\n\n"
                "Restrinja a mudanca ao corpo da funcao alvo.",
                fora=sorted(fora)[:50], inicio=inicio, fim=fim)

        adicionadas, removidas = ctx.ws.linhas_alteradas()
        return self.ok(
            f"1 arquivo, dentro de {ctx.funcao} "
            f"(linhas {inicio}-{fim}, +{adicionadas} -{removidas})",
            inicio=inicio, fim=fim,
            adicionadas=adicionadas, removidas=removidas)

    def _anexo(self, ctx: GateContext) -> GateResult:
        """No modo anexo, aceita só acréscimos no fim do arquivo."""
        removidas = [l for l in ctx.diff.splitlines()
                     if l.startswith("-") and not l.startswith("---")]
        try:
            n = len(ctx.ws.git("show", f"HEAD:{ctx.arquivo}").out.splitlines())
        except Exception:
            n = None
        fora = ([] if n is None else
                [l for l in self._linhas_tocadas(ctx.diff)
                 if l < n - self.MARGEM])
        if removidas or fora:
            return self.falha(
                "anexo fora do fim do arquivo"
                + (f": linhas {sorted(fora)[:12]}" if fora else
                   f": {len(removidas)} linha(s) removida(s)"),
                "Para este smell so e permitido ACRESCENTAR funcoes novas ao "
                "final do arquivo. Nao altere nem remova nenhuma linha "
                "existente.", fora=sorted(fora)[:50])
        adicionadas, _ = ctx.ws.linhas_alteradas()
        return self.ok(f"1 arquivo, so acrescimos no fim (+{adicionadas})",
                       adicionadas=adicionadas)

    def _faixa_da_funcao(self, ctx: GateContext) -> tuple[int, int] | None:
        """Linhas da função alvo no arquivo original."""
        try:
            original = ctx.ws.git("show", f"HEAD:{ctx.arquivo}").out
            no = encontrar_funcao(ast.parse(original), ctx.funcao)
        except Exception:
            return None
        if no is None:
            return None
        fim = getattr(no, "end_lineno", None) or no.lineno
        return no.lineno, fim

    @staticmethod
    def _linhas_tocadas(diff: str) -> list[int]:
        """Linhas do arquivo original citadas nos cabeçalhos do diff."""
        import re
        linhas: list[int] = []
        for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+", diff, re.M):
            inicio = int(m.group(1))
            tamanho = int(m.group(2) or 1)
            linhas.extend(range(inicio, inicio + max(tamanho, 1)))
        return linhas
