"""Geração de carga com o Rally.

Cada janela roda uma tarefa de leitura e, na carga mista, uma tarefa de criação em paralelo.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import CargaConfig, Config, ModuloConfig
from ..log import get

log = get("stacksmell.workload")

PASTA_PLUGINS = "config/rally/plugins"


class RallyError(RuntimeError):
    pass


@dataclass
class ResultadoCarga:
    """Latência, vazão e taxa de sucesso medidas pelo cliente."""
    cenario: str
    iteracoes: int
    erros: int
    duracoes: list[float] = field(default_factory=list)
    inicio: str = ""
    fim: str = ""
    relatorio: str | None = None
    escrita: "ResultadoCarga | None" = None

    @property
    def taxa_sucesso(self) -> float:
        """Taxa de sucesso de todas as operações da janela."""
        n = self.iteracoes + (self.escrita.iteracoes if self.escrita else 0)
        e = self.erros + (self.escrita.erros if self.escrita else 0)
        return 0.0 if not n else 1.0 - e / n

    def percentis(self) -> dict[str, float]:
        if not self.duracoes:
            return {}
        import numpy as np
        a = np.asarray(self.duracoes, dtype=float)
        return {
            "lat_media": float(a.mean()),
            "lat_p50": float(np.percentile(a, 50)),
            "lat_p95": float(np.percentile(a, 95)),
            "lat_p99": float(np.percentile(a, 99)),
            "lat_max": float(a.max()),
            "lat_min": float(a.min()),
        }

    def resumo(self) -> dict[str, Any]:
        d = {"cenario": self.cenario, "iteracoes": self.iteracoes,
             "erros": self.erros, "taxa_sucesso": round(self.taxa_sucesso, 4)}
        d.update({k: round(v, 4) for k, v in self.percentis().items()})
        if self.escrita is not None:
            d["escrita"] = {"iteracoes": self.escrita.iteracoes,
                            "erros": self.escrita.erros,
                            **{k: round(v, 4) for k, v
                               in self.escrita.percentis().items()}}
        return d


class RallyDriver:
    """Executa as tarefas do Rally e lê os relatórios."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        rally = cfg.cru.get("rally", {})
        self.comando: str = rally.get("comando", "rally")
        self.local: bool = bool(rally.get("local", True))
        self.deployment: str = rally.get("deployment", "devstack")
        self.timeout_extra: int = int(rally.get("timeout_extra_s", 300))
        self.config_escrita: str | None = rally.get("config_escrita")
        self.remote = None

    def disponivel(self) -> tuple[bool, str]:
        rc, out, err = self._exec(f"{self.comando} --version", timeout=60)
        return (rc == 0), (out or err).strip()

    def executar(self, modulo: ModuloConfig, carga: CargaConfig,
                 duracao: int, rotulo: str) -> ResultadoCarga:
        """Aplica a carga pelo tempo dado e devolve as métricas do cliente."""
        tarefa = (modulo.cenarios_rally.get(carga.nome)
                  or modulo.cenarios_rally.get("leitura"))
        escrita = (modulo.cenario_escrita
                   if getattr(carga, "rps_escrita", None) else None)
        if not tarefa and not escrita:
            raise RallyError(
                f"modulo {modulo.nome} nao tem cenario para a carga "
                f"'{carga.nome}' em experiment.yaml")
        if getattr(carga, "rps_escrita", None) and not escrita:
            raise RallyError(f"carga '{carga.nome}' tem rps_escrita, mas o "
                             f"modulo {modulo.nome} nao tem cenario_escrita")

        jobs: dict[str, tuple[str, dict, str | None]] = {}
        if carga.rps > 0 and tarefa:
            jobs["leitura"] = (tarefa, {
                "duration": duracao, "rps": carga.rps,
                "concurrency": carga.concorrencia, "timeout": max(60, duracao)},
                None)
        if escrita:
            jobs["escrita"] = (escrita, {
                "duration": duracao, "rps": carga.rps_escrita,
                "concurrency": carga.concorrencia_escrita or 1,
                "timeout": max(60, duracao)},
                self.config_escrita if "leitura" in jobs else None)

        inicio = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        uuids: dict[str, str] = {}
        falhas: dict[str, Exception] = {}

        def disparar(nome: str) -> None:
            try:
                uuids[nome] = self._iniciar(jobs[nome][0], jobs[nome][1],
                                            duracao, conf=jobs[nome][2])
            except Exception as e:  # noqa: BLE001
                falhas[nome] = e

        import threading
        threads = [threading.Thread(target=disparar, args=(n,)) for n in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        fim = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if falhas:
            raise next(iter(falhas.values()))

        resultados: dict[str, ResultadoCarga] = {}
        for nome, uuid in uuids.items():
            sufixo = "" if nome == "leitura" else "_escrita"
            destino = self.cfg.dir_reports / f"{rotulo}{sufixo}.json"
            r = self._parse(self._relatorio(uuid, destino, conf=jobs[nome][2]),
                            cenario=Path(jobs[nome][0]).stem)
            r.inicio, r.fim, r.relatorio = inicio, fim, str(destino)
            resultados[nome] = r

        res = resultados.get("leitura") or ResultadoCarga(
            cenario="", iteracoes=0, erros=0, inicio=inicio, fim=fim)
        res.escrita = resultados.get("escrita")
        log.info("carga %s: %s", rotulo, res.resumo())
        return res

    def _rally(self, conf: str | None) -> str:
        """Comando do Rally, com o arquivo de configuração quando houver."""
        return (f"{self.comando} --config-file {shlex.quote(os.path.expanduser(conf))}"
                if conf else self.comando)

    def _iniciar(self, tarefa: str, args: dict, duracao: int,
                 conf: str | None = None) -> str:
        caminho = self.cfg.raiz / tarefa
        if self.local and not caminho.exists():
            raise RallyError(f"arquivo de cenario nao existe: {caminho}")

        args_json = json.dumps(args)
        plugins = (self.cfg.raiz / PASTA_PLUGINS) if self.local else PASTA_PLUGINS
        cmd = (f"{self._rally(conf)} --plugin-paths={shlex.quote(str(plugins))} "
               f"task start --env {shlex.quote(self.deployment)} "
               f"--task {shlex.quote(str(caminho) if self.local else tarefa)} "
               f"--task-args {shlex.quote(args_json)}")

        rc, out, err = self._exec(cmd, timeout=duracao + self.timeout_extra)
        saida = out + "\n" + err
        if rc == 2 and self._uuid(saida):
            log.warning("tarefa %s terminou com o SLA do Rally violado (rc=2); "
                        "seguindo com o relatorio", Path(tarefa).name)
        elif rc != 0:
            raise RallyError(
                f"rally task start falhou (rc={rc}):\n{saida.strip()[-2500:]}")

        uuid = self._uuid(saida)
        if not uuid:
            raise RallyError(
                f"nao consegui extrair o uuid da tarefa:\n{saida.strip()[-1500:]}")
        return uuid

    def _relatorio(self, uuid: str, destino: Path,
                   conf: str | None = None) -> dict:
        destino.parent.mkdir(parents=True, exist_ok=True)

        if self.local:
            cmd = (f"{self._rally(conf)} task report --json "
                   f"--uuid {uuid} --out {shlex.quote(str(destino))}")
            rc, out, err = self._exec(cmd, timeout=300)
            if rc == 0 and destino.exists():
                return json.loads(destino.read_text(encoding="utf-8"))
            rc, out, err = self._exec(f"{self._rally(conf)} task results {uuid}",
                                      timeout=300)
            if rc != 0:
                raise RallyError(f"nao consegui obter o resultado: {err[:1200]}")
            destino.write_text(out, encoding="utf-8")
            return json.loads(out)

        remoto = f"/tmp/rally_{uuid}.json"
        cmd = f"{self._rally(conf)} task report --json --uuid {uuid} --out {remoto}"
        rc, out, err = self._exec(cmd, timeout=300)
        if rc != 0:
            raise RallyError(f"rally task report falhou: {err[:1200]}")
        conteudo = self.remote.ler_texto(remoto)
        self.remote.run(f"rm -f {remoto}")
        destino.write_text(conteudo, encoding="utf-8")
        return json.loads(conteudo)

    def _exec(self, cmd: str, timeout: int) -> tuple[int, str, str]:
        if self.local:
            env = {**os.environ, **self.cfg.openstack.as_env()}
            log.debug("rally local: %s", cmd[:300])
            p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               timeout=timeout, env=env)
            return p.returncode, p.stdout, p.stderr
        if self.remote is None:
            raise RallyError("rally remoto pedido, mas sem conexao SSH")
        r = self.remote.run(cmd, env=self.cfg.openstack.as_env(),
                            timeout=timeout)
        return r.rc, r.out, r.err

    @staticmethod
    def _uuid(saida: str) -> str | None:
        """Identificador da tarefa na saída do Rally."""
        import re
        uuid = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
        m = re.search(r"Task\s+" + uuid, saida) or re.search(uuid, saida)
        return m.group(1) if m else None

    @staticmethod
    def _parse(bruto: Any, cenario: str) -> ResultadoCarga:
        return parse_relatorio(bruto, cenario)


def parse_relatorio(bruto: Any, cenario: str = "") -> ResultadoCarga:
    """Extrai as durações e os erros de um relatório do Rally."""
    duracoes: list[float] = []
    erros = 0

    def visitar(no: Any) -> None:
        nonlocal erros
        if isinstance(no, dict):
            if "duration" in no and ("error" in no or "atomic_actions" in no):
                try:
                    duracoes.append(float(no["duration"]))
                except (TypeError, ValueError):
                    return
                if no.get("error"):
                    erros += 1
                return
            for v in no.values():
                visitar(v)
        elif isinstance(no, list):
            for v in no:
                visitar(v)

    visitar(bruto)
    return ResultadoCarga(cenario=cenario, iteracoes=len(duracoes),
                          erros=erros, duracoes=duracoes)
