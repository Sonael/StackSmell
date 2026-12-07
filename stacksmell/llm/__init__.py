"""Provedores de modelo de linguagem."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import LLM, CotaEsgotada, LLMError, Mensagem, Resposta
from .gemini import Gemini

if TYPE_CHECKING:
    from ..config import Config

_PROVEDORES = {"gemini": Gemini}


def criar(cfg: "Config", *, juiz: bool = False,
          modelo: str | None = None) -> LLM:
    """Cria o provedor configurado. Com `juiz=True`, usa o modelo do juiz."""
    cfg.llm.validar()
    nome_modelo = modelo or (cfg.llm.modelo_juiz if juiz else cfg.llm.modelo)
    return Gemini(api_key=cfg.llm.api_key, modelo=nome_modelo)


__all__ = ["LLM", "LLMError", "CotaEsgotada", "Mensagem", "Resposta",
           "Gemini", "criar"]
