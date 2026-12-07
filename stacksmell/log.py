"""Registro de mensagens no console e em arquivo."""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

_CONFIGURED = False


def setup(nome: str = "stacksmell", dir_logs: Path | None = None,
          nivel: int = logging.INFO) -> logging.Logger:
    """Configura o registro uma vez e devolve o logger com o nome dado."""
    global _CONFIGURED
    root = logging.getLogger()

    if not _CONFIGURED:
        root.setLevel(logging.DEBUG)
        fmt = logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)-22s %(message)s",
            datefmt="%H:%M:%S",
        )

        console = logging.StreamHandler(sys.stdout)
        console.setLevel(nivel)
        console.setFormatter(fmt)
        root.addHandler(console)

        if dir_logs is not None:
            dir_logs.mkdir(parents=True, exist_ok=True)
            carimbo = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            arquivo = logging.FileHandler(
                dir_logs / f"{nome}_{carimbo}.log", encoding="utf-8")
            arquivo.setLevel(logging.DEBUG)
            arquivo.setFormatter(fmt)
            root.addHandler(arquivo)

        logging.getLogger("paramiko").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("openstack").setLevel(logging.WARNING)
        logging.getLogger("keystoneauth").setLevel(logging.WARNING)

        _CONFIGURED = True

    return logging.getLogger(nome)


def get(nome: str) -> logging.Logger:
    return logging.getLogger(nome)
