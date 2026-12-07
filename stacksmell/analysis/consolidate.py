"""Consolidação das rodadas em uma tabela.

Cada rodada vira uma linha com o valor de cada métrica nas janelas e a diferença entre elas. A
latência e a taxa de sucesso vêm do relatório do Rally, e a CPU, a memória e o disco por serviço vêm
do Prometheus, consultado pelos horários das janelas. A janela de verificação gera as colunas de
deriva do ambiente.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from ..agent.store import PatchStore
from ..config import Config
from ..log import get
from ..metrics import Prometheus
from ..workload import parse_relatorio

log = get("stacksmell.analysis")

CHAVES = ["run_id", "bateria", "modulo", "smell_id", "dose", "localizacao",
          "carga", "repeticao", "ordem", "patch_id"]

METRICAS_CLIENTE = ["lat_media", "lat_p50", "lat_p95", "lat_p99", "lat_max",
                    "taxa_sucesso", "iteracoes", "erros"]

METRICAS_DERIVA = ["cpu_proc_pct_media", "mem_proc_mb_media", "lat_p50"]

JANELAS = ("baseline", "injetado", "verificacao")


def _ler_um(caminho: Path):
    try:
        return parse_relatorio(json.loads(caminho.read_text(encoding="utf-8")))
    except json.JSONDecodeError:
        log.warning("relatorio do Rally ilegivel: %s", caminho)
        return None


def _ler_rally(caminho: str | None) -> dict[str, Any]:
    """Métricas do Rally para uma janela, incluindo a tarefa de criação quando ela existe."""
    if not caminho or not Path(caminho).exists():
        return {}
    r = _ler_um(Path(caminho))
    if r is None:
        return {}
    saida = {"iteracoes": r.iteracoes, "erros": r.erros,
             "taxa_sucesso": r.taxa_sucesso}
    saida.update(r.percentis())
    p = Path(caminho)
    esc = p.with_name(f"{p.stem}_escrita{p.suffix}")
    if esc.exists() and (e := _ler_um(esc)) is not None:
        saida["iteracoes_escrita"] = e.iteracoes
        saida["erros_escrita"] = e.erros
        saida.update({k.replace("lat_", "lat_escrita_"): v
                      for k, v in e.percentis().items()})
        n = r.iteracoes + e.iteracoes
        saida["taxa_sucesso"] = (1.0 - (r.erros + e.erros) / n) if n else 0.0
    return saida


def _janela(registro: dict, rotulo: str) -> dict | None:
    for j in registro.get("janelas", []):
        if j.get("rotulo") == rotulo:
            return j
    return None


def consolidar(cfg: Config, *, incluir_descartadas: bool = False,
               prom: Prometheus | None = None) -> pd.DataFrame:
    """Monta a tabela com uma linha por rodada."""
    prom = prom or Prometheus(cfg.prometheus_url)
    store = PatchStore(cfg.dir_patches)

    arquivos = sorted(cfg.dir_runs.glob("run_*.json"))
    if not arquivos:
        raise FileNotFoundError(
            f"nenhuma rodada em {cfg.dir_runs}. Rode scripts/03_run_experiment.py")

    disponivel, msg = prom.disponivel()
    if not disponivel:
        log.warning("Prometheus indisponivel (%s): so as metricas de cliente "
                    "serao consolidadas", msg)

    linhas: list[dict[str, Any]] = []
    for arq in arquivos:
        reg = json.loads(arq.read_text(encoding="utf-8"))
        if reg.get("status") != "ok" and not incluir_descartadas:
            continue

        spec = reg.get("spec", {})
        linha: dict[str, Any] = {k: spec.get(k) for k in CHAVES}
        linha["run_id"] = reg.get("run_id")
        linha["status"] = reg.get("status")
        linha["motivo_descarte"] = reg.get("motivo_descarte")
        linha["commit_base"] = reg.get("commit_base")
        linha["desvio_verificacao"] = reg.get("desvio_verificacao")

        grupos = (cfg.modulo(spec["modulo"]).grupos_processo
                  if spec.get("modulo") in cfg.modulos else [])

        bat = cfg.baterias.get(spec.get("bateria"))
        extras = {m: cfg.modulo(m).grupos_processo
                  for m in (bat.medir_tambem if bat else [])
                  if m in cfg.modulos and m != spec.get("modulo")}
        extras.update(cfg.grupos_compartilhados)

        for rotulo in JANELAS:
            j = _janela(reg, rotulo)
            if j is None:
                continue
            for k, v in _ler_rally(j.get("rally_report")).items():
                linha[f"{k}_{rotulo}"] = v
            if not disponivel:
                continue
            for prefixo, gs in [("", grupos)] + [(f"{m}_", g)
                                                 for m, g in extras.items()]:
                if not gs:
                    continue
                try:
                    for k, v in prom.coletar_janela(
                            gs, j["inicio"], j["fim"]).items():
                        linha[f"{prefixo}{k}_{rotulo}"] = v
                except Exception as e:
                    log.warning("Prometheus falhou em %s/%s%s: %s",
                                reg.get("run_id"), prefixo, rotulo, e)

        pid = spec.get("patch_id")
        if pid and pid != "__sem_patch__" and store.existe(pid):
            meta = store.carregar_meta(pid)
            fracao = meta.get("fracao_executada")
            linha["fracao_executada"] = fracao
            linha["dose_efetiva"] = meta.get(
                "dose_efetiva",
                spec.get("dose") * fracao if fracao is not None
                else spec.get("dose"))
            for det, m in store.carregar_delta(pid).items():
                linha[f"estatico_{det}_antes"] = m.get("antes")
                linha[f"estatico_{det}_depois"] = m.get("depois")
                linha[f"estatico_{det}_delta"] = m.get("delta")
            judge = store.carregar_judge(pid)
            linha["judge_fiel"] = judge.get("fiel")
            linha["judge_severidade"] = judge.get("severidade")

        linhas.append(linha)

    df = pd.DataFrame(linhas)
    if df.empty:
        return df

    df = _calcular_deltas(df)
    df = _calcular_deriva(df)
    log.info("consolidadas %d rodadas (%d colunas)", len(df), len(df.columns))
    return df


def _calcular_deltas(df: pd.DataFrame) -> pd.DataFrame:
    """Cria a diferença absoluta e a percentual de cada métrica entre as duas janelas."""
    bases = {c[:-len("_baseline")] for c in df.columns
             if c.endswith("_baseline")}
    for base in sorted(bases):
        col_b, col_i = f"{base}_baseline", f"{base}_injetado"
        if col_i not in df.columns:
            continue
        b = pd.to_numeric(df[col_b], errors="coerce")
        i = pd.to_numeric(df[col_i], errors="coerce")
        df[f"{base}_delta"] = i - b
        df[f"{base}_delta_pct"] = ((i - b) / b.replace(0, pd.NA)) * 100
    return df


def _calcular_deriva(df: pd.DataFrame) -> pd.DataFrame:
    """Diferença percentual entre a janela de verificação e a janela sem o smell."""
    df = df.copy()
    for m in METRICAS_DERIVA:
        col_b, col_v = f"{m}_baseline", f"{m}_verificacao"
        if col_b not in df.columns or col_v not in df.columns:
            continue
        b = pd.to_numeric(df[col_b], errors="coerce")
        v = pd.to_numeric(df[col_v], errors="coerce")
        df[f"{m}_deriva_pct"] = ((v - b) / b.replace(0, pd.NA)) * 100
    return df


def salvar(df: pd.DataFrame, cfg: Config,
           nome: str = "consolidado.csv") -> Path:
    cfg.dir_saida.mkdir(parents=True, exist_ok=True)
    destino = cfg.dir_saida / nome
    df.to_csv(destino, index=False, encoding="utf-8")
    log.info("tabela consolidada em %s", destino)
    return destino


def carregar(cfg: Config, nome: str = "consolidado.csv") -> pd.DataFrame:
    caminho = cfg.dir_saida / nome
    if not caminho.exists():
        raise FileNotFoundError(f"tabela nao encontrada: {caminho}")
    return pd.read_csv(caminho)
