"""Modelo juiz.

Um segundo modelo, diferente do que gerou o patch, recebe o diff aprovado e a definição do smell e
responde se o diff é uma instância do smell, com severidade de 1 a 5.
"""

from __future__ import annotations

import json
import re
import textwrap

from ..catalog import SmellSpec
from ..llm import LLM, CotaEsgotada, LLMError, Mensagem
from ..log import get
from ..models import JudgeVerdict

log = get("stacksmell.judge")

BLOCO_JSON = re.compile(r"```(?:json)?\s*\n(.*?)```", re.S)

INSTRUCAO = textwrap.dedent("""\
    Voce avalia patches de um experimento academico sobre code smells. Para
    cada patch, decida se ele e uma instancia FIEL do smell declarado e
    atribua uma severidade.

    Seja rigoroso e imparcial. Um patch que apenas mexe no codigo sem
    caracterizar o smell pedido deve ser reprovado, mesmo que compile e passe
    nos testes.

    Responda APENAS com um objeto JSON, sem texto ao redor:
    {"fiel": true|false, "severidade": 1-5, "justificativa": "..."}

    Severidade:
      1  presente, porem marginal
      3  instancia clara e tipica
      5  instancia grave, do tipo que um revisor barraria de imediato
    """)


class Judge:
    """Avalia um patch aprovado com o modelo juiz."""

    def __init__(self, llm: LLM):
        self.llm = llm

    def avaliar(self, smell: SmellSpec, diff: str,
                arquivo: str, funcao: str, dose: int) -> JudgeVerdict:
        """Devolve o veredito do juiz para o diff."""
        prompt = self._prompt(smell, diff, arquivo, funcao, dose)
        try:
            resp = self.llm.gerar([Mensagem("user", prompt)],
                                  instrucao_sistema=INSTRUCAO,
                                  temperatura=0.0)
        except CotaEsgotada:
            raise
        except LLMError as e:
            log.warning("juiz indisponivel: %s", e)
            return JudgeVerdict(modelo=getattr(self.llm, "modelo", "?"),
                                fiel=True, severidade=0,
                                justificativa=f"juiz nao respondeu: {e}")

        dados = self._parse(resp.texto)
        return JudgeVerdict(
            modelo=resp.modelo,
            fiel=bool(dados.get("fiel", False)),
            severidade=int(dados.get("severidade", 0) or 0),
            justificativa=str(dados.get("justificativa", "")).strip(),
        )

    @staticmethod
    def _prompt(smell: SmellSpec, diff: str, arquivo: str,
                funcao: str, dose: int) -> str:
        regras = "\n".join(f"  - {r}" for r in smell.regras_transformacao)
        return "\n".join([
            f"# Smell declarado: {smell.nome} ({smell.id})",
            f"Referencia: {smell.referencia}",
            "",
            "Definicao:",
            textwrap.indent(smell.definicao.strip(), "  "),
            "",
            "Regras de transformacao que o injetor deveria seguir:",
            regras,
            "",
            f"# Alvo",
            f"Arquivo: {arquivo}",
            f"Funcao: {funcao}",
            f"Dose pedida: {dose} ocorrencia(s)",
            "",
            "# Patch aplicado",
            "```diff",
            diff.strip(),
            "```",
            "",
            "Avalie: o patch e uma instancia fiel do smell declarado, na dose "
            "pedida? Responda so o JSON.",
        ])

    @staticmethod
    def _parse(texto: str) -> dict:
        bloco = BLOCO_JSON.search(texto)
        bruto = bloco.group(1) if bloco else texto
        bruto = bruto.strip()
        inicio, fim = bruto.find("{"), bruto.rfind("}")
        if inicio >= 0 and fim > inicio:
            bruto = bruto[inicio:fim + 1]
        try:
            return json.loads(bruto)
        except json.JSONDecodeError:
            log.warning("juiz devolveu JSON invalido: %s", texto[:300])
            return {"fiel": False, "severidade": 0,
                    "justificativa": "resposta do juiz nao pode ser lida"}
