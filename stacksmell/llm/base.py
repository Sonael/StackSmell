"""Interface de um provedor de modelo de linguagem."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

Papel = Literal["user", "model"]


@dataclass
class Mensagem:
    """Uma mensagem da conversa com o modelo."""
    papel: Papel
    texto: str


@dataclass
class Resposta:
    """Texto devolvido pelo modelo, com o número de tokens e a duração."""
    texto: str
    modelo: str
    tokens_entrada: int | None = None
    tokens_saida: int | None = None
    duracao_s: float | None = None
    bruto: dict = field(default_factory=dict)


class LLMError(RuntimeError):
    pass


class CotaEsgotada(LLMError):
    """A cota diária do provedor acabou. A geração deve parar e ser retomada depois."""


class LLM(ABC):
    """Um provedor de modelo de linguagem."""

    nome: str = "abstrato"

    @abstractmethod
    def gerar(self, mensagens: list[Mensagem], *,
              instrucao_sistema: str | None = None,
              temperatura: float = 0.0,
              max_tokens: int | None = None) -> Resposta:
        ...

    def gerar_texto(self, prompt: str, **kw) -> Resposta:
        return self.gerar([Mensagem("user", prompt)], **kw)
