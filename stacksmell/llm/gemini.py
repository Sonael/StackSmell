"""Cliente da API do Gemini por REST.

Respeita o `Retry-After` do servidor e espera cada vez mais entre as novas tentativas.
"""

from __future__ import annotations

import random
import re
import time

import requests

from .base import LLM, CotaEsgotada, LLMError, Mensagem, Resposta
from ..log import get

log = get("stacksmell.llm")

BASE = "https://generativelanguage.googleapis.com/v1beta/models"
RETENTAVEIS = {429, 500, 502, 503, 504}


class Gemini(LLM):
    """Provedor do Gemini."""
    nome = "gemini"

    def __init__(self, api_key: str, modelo: str = "gemini-2.5-flash",
                 timeout: int = 180, max_retentativas: int = 5):
        if not api_key:
            raise LLMError(
                "GEMINI_API_KEY vazia. Gere uma chave gratuita em "
                "https://aistudio.google.com/apikey e coloque no .env")
        self.api_key = api_key
        self.modelo = modelo
        self.timeout = timeout
        self.max_retentativas = max_retentativas
        self._sessao = requests.Session()

    def gerar(self, mensagens: list[Mensagem], *,
              instrucao_sistema: str | None = None,
              temperatura: float = 0.0,
              max_tokens: int | None = None) -> Resposta:
        if not mensagens:
            raise LLMError("nenhuma mensagem para enviar")

        corpo: dict = {
            "contents": [
                {"role": m.papel, "parts": [{"text": m.texto}]}
                for m in mensagens
            ],
            "generationConfig": {
                "temperature": temperatura,
                "candidateCount": 1,
            },
        }
        if max_tokens:
            corpo["generationConfig"]["maxOutputTokens"] = max_tokens
        if instrucao_sistema:
            corpo["systemInstruction"] = {"parts": [{"text": instrucao_sistema}]}

        url = f"{BASE}/{self.modelo}:generateContent"
        inicio = time.time()
        dados = self._post(url, corpo)
        duracao = time.time() - inicio

        texto = self._extrair_texto(dados)
        uso = dados.get("usageMetadata", {})

        return Resposta(
            texto=texto,
            modelo=self.modelo,
            tokens_entrada=uso.get("promptTokenCount"),
            tokens_saida=uso.get("candidatesTokenCount"),
            duracao_s=round(duracao, 2),
            bruto={"usageMetadata": uso,
                   "finishReason": self._motivo(dados)},
        )

    def _post(self, url: str, corpo: dict) -> dict:
        ultimo_erro = ""
        for tentativa in range(1, self.max_retentativas + 1):
            try:
                r = self._sessao.post(
                    url,
                    params={"key": self.api_key},
                    json=corpo,
                    timeout=self.timeout,
                    headers={"Content-Type": "application/json"},
                )
            except requests.RequestException as e:
                ultimo_erro = f"{type(e).__name__}: {e}"
                self._esperar(tentativa, None)
                continue

            if r.status_code == 200:
                return r.json()

            ultimo_erro = f"HTTP {r.status_code}: {r.text[:600]}"

            if r.status_code == 429 and "per day" in r.text.lower():
                m = re.search(r"retry in ([\dhms.]+)", r.text)
                raise CotaEsgotada(
                    f"cota diaria do modelo {self.modelo} esgotada"
                    + (f"; libera em {m.group(1)}" if m else ""))

            if r.status_code in RETENTAVEIS and tentativa < self.max_retentativas:
                log.warning("gemini %s — tentativa %d/%d",
                            r.status_code, tentativa, self.max_retentativas)
                self._esperar(tentativa, r.headers.get("Retry-After"))
                continue

            if r.status_code in (400, 403):
                raise LLMError(
                    f"requisicao recusada pelo Gemini ({r.status_code}). "
                    f"Verifique a chave e o nome do modelo '{self.modelo}'.\n"
                    f"{r.text[:600]}")
            raise LLMError(f"falha na chamada ao Gemini: {ultimo_erro}")

        raise LLMError(
            f"Gemini nao respondeu apos {self.max_retentativas} tentativas. "
            f"Ultimo erro: {ultimo_erro}")

    @staticmethod
    def _esperar(tentativa: int, retry_after: str | None) -> None:
        if retry_after:
            try:
                time.sleep(min(float(retry_after), 120))
                return
            except ValueError:
                pass
        espera = min(2 ** tentativa + random.uniform(0, 1.5), 90)
        time.sleep(espera)

    @staticmethod
    def _extrair_texto(dados: dict) -> str:
        candidatos = dados.get("candidates") or []
        if not candidatos:
            bloqueio = dados.get("promptFeedback", {}).get("blockReason")
            raise LLMError(
                f"resposta sem candidatos"
                + (f" (bloqueada: {bloqueio})" if bloqueio else ""))
        partes = candidatos[0].get("content", {}).get("parts") or []
        texto = "".join(p.get("text", "") for p in partes).strip()
        if not texto:
            motivo = candidatos[0].get("finishReason", "desconhecido")
            raise LLMError(f"resposta vazia (finishReason={motivo})")
        return texto

    @staticmethod
    def _motivo(dados: dict) -> str | None:
        candidatos = dados.get("candidates") or []
        return candidatos[0].get("finishReason") if candidatos else None
