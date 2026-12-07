"""Sequência dos portões que validam um patch.

A ordem de execução vem do experiment.yaml e vai do portão mais barato ao mais caro:

    aplica -> raio -> variaveis -> detector -> cobertura -> testes -> boot

O patch só é aprovado se passar em todos. Os portões de testes e de boot usam a máquina alvo.
"""

from __future__ import annotations

from .base import Gate, GateContext, caminho_de_teste
from .g1_aplica import GateAplica
from .g2_testes import GateTestes
from .g3_detector import GateDetector
from .g4_raio import GateRaio
from .g5_boot import GateBoot
from .g6_cobertura import GateCobertura
from .g7_variaveis import GateVariaveis
from ..log import get as get_log
from ..models import GateResult

log = get_log("stacksmell.gates")

_PORTOES: dict[str, type[Gate]] = {
    "aplica": GateAplica,
    "raio": GateRaio,
    "detector": GateDetector,
    "testes": GateTestes,
    "boot": GateBoot,
    "cobertura": GateCobertura,
    "variaveis": GateVariaveis,
}


class Pipeline:
    """Executa os portões em ordem e para no primeiro que falhar."""

    def __init__(self, ordem: list[str] | None = None):
        ordem = list(ordem or ["aplica", "raio", "detector", "testes", "boot"])
        if "aplica" in ordem:
            ordem.remove("aplica")
        self.ordem = ["aplica"] + ordem
        desconhecidos = [n for n in self.ordem if n not in _PORTOES]
        if desconhecidos:
            raise ValueError(
                f"portoes desconhecidos em ordem_portoes: {desconhecidos} "
                f"(validos: {', '.join(_PORTOES)})")

    def run(self, ctx: GateContext) -> tuple[bool, list[GateResult]]:
        """Devolve se o patch foi aprovado e os resultados. O estado do código é restaurado no fim."""
        resultados: list[GateResult] = []
        aplicado_remoto = False
        try:
            for nome in self.ordem:
                gate = _PORTOES[nome]()

                if gate.remoto:
                    if ctx.remote is None:
                        resultados.append(GateResult(
                            gate=nome, ok=True,
                            detalhe="sem conexao com a VM; portao pulado",
                            dados={"pulado": True}))
                        continue
                    if not aplicado_remoto:
                        ok, erro = self._aplicar_remoto(ctx)
                        if not ok:
                            resultados.append(GateResult(
                                gate=nome, ok=False,
                                detalhe=f"nao foi possivel aplicar na VM: {erro}",
                                feedback=("O diff nao pode ser aplicado na "
                                          f"maquina alvo:\n{erro}")))
                            return False, resultados
                        aplicado_remoto = True

                r = gate.run(ctx)
                resultados.append(r)
                nivel = log.info if r.ok else log.warning
                nivel("portao %-9s %s — %s", nome,
                      "OK" if r.ok else "FALHOU", r.detalhe)
                if not r.ok:
                    return False, resultados

            return True, resultados

        finally:
            self._restaurar(ctx, aplicado_remoto)

    @staticmethod
    def _aplicar_remoto(ctx: GateContext) -> tuple[bool, str]:
        mod = ctx.cfg.modulo(ctx.patch.modulo)
        repo = mod.repo_remoto
        limpo, sujo = ctx.remote.git_limpo(repo)
        if not limpo:
            ctx.remote.git_restaurar(repo)
        r = ctx.remote.git_aplicar(repo, ctx.diff)
        if not r.ok:
            return False, r.err.strip()[:1500]
        ctx.aplicado_remoto = True
        return True, ""

    @staticmethod
    def _restaurar(ctx: GateContext, aplicado_remoto: bool) -> None:
        try:
            ctx.ws.restaurar()
            ctx.aplicado_local = False
        except Exception as e:
            log.error("falha ao restaurar o workspace local: %s", e)

        if aplicado_remoto and ctx.remote is not None:
            mod = ctx.cfg.modulo(ctx.patch.modulo)
            try:
                ctx.remote.git_restaurar(mod.repo_remoto)
                ctx.remote.limpar_pycache(mod.repo_remoto)
                ctx.remote.systemctl_restart(mod.servicos)
                ctx.aplicado_remoto = False
            except Exception as e:
                log.error("falha ao restaurar a VM apos os portoes: %s", e)


__all__ = ["Gate", "GateContext", "GateResult", "Pipeline",
           "caminho_de_teste"]
