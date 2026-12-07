"""Métricas do servidor, lidas do Prometheus."""

from .prometheus import Prometheus, PrometheusError, Serie
from . import queries

__all__ = ["Prometheus", "PrometheusError", "Serie", "queries"]
