"""Laço de geração de um patch.

O prompt é montado, o modelo devolve a função alterada, o diff é construído e passa pelos portões.
Quando um portão reprova, a mensagem de erro volta ao modelo como novo pedido, até o limite de
tentativas. O patch aprovado é avaliado pelo juiz e gravado.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from . import prompt as P
from .judge import Judge
from .store import PatchStore
from ..catalog import SmellSpec
from ..config import Config
from ..gates import GateContext, Pipeline
from ..llm import LLM, CotaEsgotada, LLMError, Mensagem
from ..log import get
from ..models import (GateResult, GenerationAttempt, JudgeVerdict, PatchSpec,
                      Target)
from ..workspace import Workspace

log = get("stacksmell.agent")


@dataclass
class ResultadoGeracao:
    """Resultado da geração de um patch: aprovado ou não, tentativas e veredito do juiz."""
    patch: PatchSpec
    aprovado: bool
    diff: str = ""
    tentativas: list[GenerationAttempt] = None
    portoes: list[GateResult] = None
    veredito: JudgeVerdict | None = None
    motivo: str = ""
    caminho: Path | None = None

    def __post_init__(self):
        self.tentativas = self.tentativas or []
        self.portoes = self.portoes or []


class Generator:
    """Gera um patch para um smell, uma função alvo e uma dose."""

    def __init__(self, cfg: Config, llm: LLM, store: PatchStore,
                 juiz: Judge | None = None, remote=None):
        self.cfg = cfg
        self.llm = llm
        self.store = store
        self.juiz = juiz
        self.remote = remote
        self.pipeline = Pipeline(cfg.agente.ordem_portoes)

    def _contexto(self, smell: SmellSpec, alvo: Target,
                  fonte_arquivo: str) -> str:
        """Texto extra do prompt: as linhas que a carga executa e, se pedido, o código dos auxiliares."""
        from ..profiling.cobertura import carregar_executadas

        partes = []
        if smell.exige_execucao and alvo.localizacao == "quente":
            executadas = (carregar_executadas(self.cfg, alvo.modulo) or {}
                          ).get(alvo.arquivo)
            if executadas:
                partes.append(P.contexto_execucao(
                    fonte_arquivo, alvo.arquivo, alvo.funcao, executadas))
        if getattr(smell, "mostrar_auxiliares", False):
            partes.append(P.contexto_auxiliares(
                fonte_arquivo, alvo.arquivo, alvo.funcao))
        return "\n\n".join(p for p in partes if p)

    def gerar(self, smell: SmellSpec, alvo: Target, dose: int,
              ws: Workspace, *, forcar: bool = False) -> ResultadoGeracao:
        """Tenta gerar o patch até ser aprovado ou até o limite de tentativas."""
        patch = PatchSpec(
            modulo=alvo.modulo, smell_id=smell.id, dose=dose,
            localizacao=alvo.localizacao, arquivo=alvo.arquivo,
            funcao=alvo.funcao, commit_base=ws.head())

        if self.store.existe(patch.patch_id) and not forcar:
            log.info("patch ja existe, pulando: %s", patch.patch_id)
            return ResultadoGeracao(
                patch=patch, aprovado=True,
                diff=self.store.carregar_diff(patch.patch_id),
                motivo="ja existia no catalogo")

        log.info("gerando %s (modelo=%s)", patch.patch_id,
                 getattr(self.llm, "modelo", "?"))

        ws.restaurar()
        fonte_arquivo = ws.ler(alvo.arquivo)
        try:
            fonte_funcao = P.fonte_da_funcao(fonte_arquivo, alvo.arquivo,
                                             alvo.funcao)
        except P.PromptError as e:
            return ResultadoGeracao(patch=patch, aprovado=False,
                                    motivo=f"alvo invalido: {e}")

        historico: list[Mensagem] = [
            Mensagem("user", P.montar(
                smell, alvo, fonte_funcao, dose,
                contexto_extra=self._contexto(smell, alvo, fonte_arquivo)))]
        tentativas: list[GenerationAttempt] = []

        for n in range(1, self.cfg.agente.max_tentativas + 1):
            inicio = time.time()
            try:
                resp = self.llm.gerar(
                    historico,
                    instrucao_sistema=P.INSTRUCAO_SISTEMA,
                    temperatura=self.cfg.agente.temperatura)
            except CotaEsgotada:
                raise
            except LLMError as e:
                log.error("chamada ao modelo falhou: %s", e)
                tentativas.append(GenerationAttempt(
                    tentativa=n, modelo=getattr(self.llm, "modelo", "?"),
                    prompt=historico[-1].texto, resposta="", diff="",
                    duracao_s=round(time.time() - inicio, 2)))
                break

            att = GenerationAttempt(
                tentativa=n, modelo=resp.modelo,
                prompt=historico[-1].texto, resposta=resp.texto, diff="",
                tokens_entrada=resp.tokens_entrada,
                tokens_saida=resp.tokens_saida,
                duracao_s=resp.duracao_s)
            historico.append(Mensagem("model", resp.texto))

            try:
                nova = P.extrair_funcao(resp.texto)
                if getattr(smell, "modo", "funcao") == "anexo":
                    diff = P.construir_anexo(fonte_arquivo, alvo.arquivo, nova)
                else:
                    diff = P.construir_diff(fonte_arquivo, alvo.arquivo,
                                            alvo.funcao, nova)
                att.diff = diff
            except P.PromptError as e:
                att.portoes = [GateResult(gate="formato", ok=False,
                                          detalhe=str(e), feedback=str(e))]
                tentativas.append(att)
                log.warning("tentativa %d: formato invalido — %s", n, e)
                historico.append(Mensagem("user", self._retomar(str(e))))
                continue

            ctx = GateContext(cfg=self.cfg, smell=smell, patch=patch,
                              diff=diff, ws=ws, remote=self.remote)
            aprovado, portoes = self.pipeline.run(ctx)
            att.portoes = portoes
            att.aprovado = aprovado
            tentativas.append(att)

            if aprovado:
                return self._concluir(patch, smell, alvo, dose, diff,
                                      portoes, ctx, tentativas)

            falha = next(p for p in portoes if not p.ok)
            log.warning("tentativa %d/%d barrada no portao '%s': %s",
                        n, self.cfg.agente.max_tentativas, falha.gate,
                        falha.detalhe)
            historico.append(Mensagem("user", self._retomar(
                falha.feedback or falha.detalhe)))

        motivo = (f"esgotadas {self.cfg.agente.max_tentativas} tentativas"
                  if tentativas else "nenhuma tentativa concluida")
        caminho = self.store.registrar_falha(patch, tentativas, motivo)
        return ResultadoGeracao(patch=patch, aprovado=False,
                                tentativas=tentativas, motivo=motivo,
                                caminho=caminho)

    def _concluir(self, patch: PatchSpec, smell: SmellSpec, alvo: Target,
                  dose: int, diff: str, portoes: list[GateResult],
                  ctx: GateContext,
                  tentativas: list[GenerationAttempt]) -> ResultadoGeracao:
        veredito = None
        if self.juiz is not None and self.cfg.agente.juiz_habilitado:
            veredito = self.juiz.avaliar(smell, diff, alvo.arquivo,
                                         alvo.funcao, dose)
            log.info("juiz: fiel=%s severidade=%s", veredito.fiel,
                     veredito.severidade)

        medidas = self._medidas(ctx)
        fracao = next((p.dados.get("fracao") for p in portoes
                       if p.gate == "cobertura"), None)
        caminho = self.store.salvar(
            patch=patch, diff=diff, portoes=portoes, medidas=medidas,
            tentativas=tentativas, veredito=veredito,
            extra={"camada": smell.camada,
                   "smell_nome": smell.nome,
                   "controle_negativo": smell.controle_negativo,
                   "preservacao": smell.preservacao.escopo,
                   "fracao_executada": fracao,
                   "dose_efetiva": (round(dose * fracao, 2)
                                    if fracao is not None else None)})

        log.info("APROVADO %s em %d tentativa(s)",
                 patch.patch_id, len(tentativas))
        return ResultadoGeracao(patch=patch, aprovado=True, diff=diff,
                                tentativas=tentativas, portoes=portoes,
                                veredito=veredito, caminho=caminho)

    @staticmethod
    def _medidas(ctx: GateContext) -> dict:
        saida: dict = {}
        for nome, antes in ctx.medidas_antes.items():
            depois = ctx.medidas_depois.get(nome)
            saida[nome] = {
                "antes": antes.valor,
                "depois": depois.valor if depois else None,
                "delta": (depois.valor - antes.valor) if depois else None,
                "detalhe_antes": antes.detalhe,
                "detalhe_depois": depois.detalhe if depois else {},
            }
        return saida

    @staticmethod
    def _retomar(feedback: str) -> str:
        return (
            "O patch que voce devolveu foi REJEITADO pela validacao "
            "automatica.\n\n"
            f"{feedback}\n\n"
            "Corrija e devolva novamente a funcao completa, em um unico bloco "
            "```python, respeitando todas as restricoes originais.")
