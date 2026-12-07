"""Portão `aplica`: o patch aplica e o arquivo resultante é Python válido."""

from __future__ import annotations

from .base import Gate, GateContext
from ..models import GateResult


class GateAplica(Gate):
    """Aplica o diff na cópia local e compila o arquivo."""
    nome = "aplica"

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.diff.strip():
            return self.falha(
                "diff vazio",
                "Voce nao devolveu nenhum diff. Responda apenas com um diff "
                "unificado valido, comecando por '--- a/' e '+++ b/'.")

        limpo, sujo = ctx.ws.limpo()
        if not limpo:
            ctx.ws.restaurar()

        verificacao = ctx.ws.aplicar(ctx.diff, so_verificar=True)
        if not verificacao.ok:
            return self.falha(
                "git apply --check recusou o patch",
                "O diff nao encaixa no arquivo. Erro do git:\n"
                f"{verificacao.err.strip()[:1200]}\n\n"
                "Gere o diff de novo a partir do conteudo exato do arquivo "
                "que te foi mostrado, com as linhas de contexto corretas.",
                stderr=verificacao.err.strip()[:2000])

        aplicacao = ctx.ws.aplicar(ctx.diff)
        if not aplicacao.ok:
            return self.falha(
                "git apply falhou apos passar no --check",
                f"O git recusou aplicar o diff:\n{aplicacao.err.strip()[:1200]}",
                stderr=aplicacao.err.strip()[:2000])

        ctx.aplicado_local = True

        try:
            fonte = ctx.ws.ler(ctx.arquivo)
        except Exception as e:
            return self.falha(
                f"arquivo alvo ilegivel apos o patch: {e}",
                f"Depois de aplicar o diff o arquivo {ctx.arquivo} nao pode "
                "ser lido. Verifique o caminho no cabecalho do diff.")

        try:
            compile(fonte, ctx.arquivo, "exec")
        except SyntaxError as e:
            return self.falha(
                f"SyntaxError linha {e.lineno}: {e.msg}",
                "O arquivo resultante nao e Python valido.\n"
                f"Erro: linha {e.lineno}, coluna {e.offset}: {e.msg}\n"
                f"Trecho: {(e.text or '').strip()}\n\n"
                "Atencao especial a indentacao: o corpo que voce envolveu "
                "precisa ser reindentado por inteiro.",
                lineno=e.lineno, msg=e.msg)

        adicionadas, removidas = ctx.ws.linhas_alteradas()
        return self.ok(f"aplicado e compilando (+{adicionadas} -{removidas})",
                       adicionadas=adicionadas, removidas=removidas)
