"""Gerador de carga pelo SDK do OpenStack, alternativa leve ao Rally.

Faz a operação de leitura do módulo na taxa pedida e grava um relatório no formato que a análise lê.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import openstack

from ..config import CargaConfig, Config, ModuloConfig
from ..log import get
from .rally import ResultadoCarga

log = get("stacksmell.workload")


class SDKDriver:
    """Gera carga chamando a API do OpenStack em threads."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.env = cfg.openstack.as_env()
        sdk = cfg.cru.get("sdk", {}) if hasattr(cfg, "cru") else {}
        self.api_timeout: int = int(sdk.get("api_timeout_s", 30))
        self.local = True
        self.remote = None
        self._tl = threading.local()

    def disponivel(self) -> tuple[bool, str]:
        try:
            conn = self._conn()
            list(conn.identity.projects())
            return True, "sdk ok"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    def executar(self, modulo: ModuloConfig, carga: CargaConfig,
                 duracao: int, rotulo: str) -> ResultadoCarga:
        servico, recurso = modulo.smoke.split(".", 1)
        rps = max(0.1, float(carga.rps))
        intervalo = 1.0 / rps
        conc = max(1, int(carga.concorrencia))

        registros: list[tuple[float, bool]] = []
        lock = threading.Lock()
        sem = threading.BoundedSemaphore(conc)

        def uma_chamada() -> None:
            t0 = time.time()
            erro = False
            try:
                conn = self._conn()
                list(getattr(getattr(conn, servico), recurso)())
            except Exception:
                erro = True
            finally:
                dt = time.time() - t0
                with lock:
                    registros.append((dt, erro))
                sem.release()

        inicio = _iso()
        t_fim = time.time() + duracao
        with ThreadPoolExecutor(max_workers=conc) as ex:
            while time.time() < t_fim:
                loop0 = time.time()
                if sem.acquire(timeout=intervalo):
                    ex.submit(uma_chamada)
                dormir = intervalo - (time.time() - loop0)
                if dormir > 0:
                    time.sleep(dormir)
            ex.shutdown(wait=True)
        fim = _iso()

        duracoes = [d for d, _ in registros]
        erros = sum(1 for _, e in registros if e)
        relatorio = self._gravar_relatorio(rotulo, registros)

        res = ResultadoCarga(
            cenario=f"sdk:{modulo.smoke}", iteracoes=len(registros),
            erros=erros, duracoes=duracoes, inicio=inicio, fim=fim,
            relatorio=relatorio)
        log.info("carga %s: %s", rotulo, res.resumo())
        return res

    def _conn(self):
        """Conexão da thread atual."""
        c = getattr(self._tl, "conn", None)
        if c is None:
            c = openstack.connect(
                auth_url=self.env["OS_AUTH_URL"], username=self.env["OS_USERNAME"],
                password=self.env["OS_PASSWORD"],
                project_name=self.env["OS_PROJECT_NAME"],
                user_domain_id=self.env["OS_USER_DOMAIN_ID"],
                project_domain_id=self.env["OS_PROJECT_DOMAIN_ID"],
                region_name=self.env["OS_REGION_NAME"],
                api_timeout=self.api_timeout)
            self._tl.conn = c
        return c

    def _gravar_relatorio(self, rotulo: str,
                          registros: list[tuple[float, bool]]) -> str | None:
        """Grava o relatório com a duração e o erro de cada requisição."""
        try:
            destino: Path = self.cfg.dir_reports / f"{rotulo}.json"
            destino.parent.mkdir(parents=True, exist_ok=True)
            itens = [{"duration": d, "error": ("erro" if e else None)}
                     for d, e in registros]
            destino.write_text(json.dumps(itens), encoding="utf-8")
            return str(destino)
        except Exception as e:
            log.warning("nao gravou relatorio do sdk (%s): %s", rotulo, e)
            return None


def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
