"""Cliente do Prometheus.

A execução grava só o início e o fim de cada janela. Na análise, esses horários viram consultas
por intervalo.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests

from ..log import get
from . import queries

log = get("stacksmell.metrics")


class PrometheusError(RuntimeError):
    pass


def _ts(momento: str | float | datetime) -> float:
    """Converte uma data ISO 8601, um datetime ou um número em segundos desde 1970."""
    if isinstance(momento, (int, float)):
        return float(momento)
    if isinstance(momento, datetime):
        return momento.timestamp()
    texto = momento.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(texto)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


@dataclass
class Serie:
    """Uma série temporal devolvida pelo Prometheus."""
    consulta: str
    pontos: list[tuple[float, float]]

    @property
    def valores(self) -> list[float]:
        return [v for _, v in self.pontos]

    def resumo(self) -> dict[str, float | None]:
        v = [x for x in self.valores if x == x]
        if not v:
            return {"media": None, "p50": None, "p95": None,
                    "max": None, "min": None, "n": 0}
        v_ord = sorted(v)
        def pct(p: float) -> float:
            k = max(0, min(len(v_ord) - 1, int(round(p * (len(v_ord) - 1)))))
            return v_ord[k]
        return {
            "media": statistics.fmean(v),
            "p50": pct(0.50),
            "p95": pct(0.95),
            "max": v_ord[-1],
            "min": v_ord[0],
            "n": len(v),
        }


class Prometheus:
    """Consultas ao Prometheus por instante e por intervalo."""

    def __init__(self, url: str, timeout: int = 60):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self._sessao = requests.Session()

    def disponivel(self) -> tuple[bool, str]:
        try:
            r = self._sessao.get(f"{self.url}/-/healthy", timeout=10)
            return r.status_code == 200, r.text.strip()[:200]
        except requests.RequestException as e:
            return False, f"{type(e).__name__}: {e}"

    def intervalo(self, consulta: str, inicio, fim,
                  passo: str = "5s") -> Serie:
        dados = self._get("/api/v1/query_range", {
            "query": consulta,
            "start": _ts(inicio),
            "end": _ts(fim),
            "step": passo,
        })
        resultados = dados.get("result") or []
        pontos: list[tuple[float, float]] = []
        for serie in resultados:
            for t, v in serie.get("values", []):
                try:
                    pontos.append((float(t), float(v)))
                except (TypeError, ValueError):
                    continue
        pontos.sort()
        return Serie(consulta=consulta, pontos=pontos)

    def instante(self, consulta: str, momento=None) -> float | None:
        params: dict[str, Any] = {"query": consulta}
        if momento is not None:
            params["time"] = _ts(momento)
        dados = self._get("/api/v1/query", params)
        resultados = dados.get("result") or []
        if not resultados:
            return None
        try:
            return float(resultados[0]["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    def coletar_janela(self, grupos: list[str], inicio, fim,
                       passo: str = "5s") -> dict[str, Any]:
        """Resumo de cada métrica do conjunto padrão em uma janela."""
        saida: dict[str, Any] = {}
        for nome, consulta in queries.conjunto(grupos).items():
            try:
                resumo = self.intervalo(consulta, inicio, fim, passo).resumo()
            except PrometheusError as e:
                log.warning("consulta '%s' falhou: %s", nome, e)
                resumo = {"media": None, "p50": None, "p95": None,
                          "max": None, "min": None, "n": 0}
            for estatistica, valor in resumo.items():
                saida[f"{nome}_{estatistica}"] = valor
        return saida

    def _get(self, rota: str, params: dict) -> dict:
        try:
            r = self._sessao.get(f"{self.url}{rota}", params=params,
                                 timeout=self.timeout)
        except requests.RequestException as e:
            raise PrometheusError(
                f"Prometheus inacessivel em {self.url}: {e}") from e

        if r.status_code != 200:
            raise PrometheusError(
                f"Prometheus respondeu {r.status_code}: {r.text[:400]}")

        corpo = r.json()
        if corpo.get("status") != "success":
            raise PrometheusError(
                f"consulta rejeitada: {corpo.get('error', corpo)}")
        return corpo.get("data", {})
