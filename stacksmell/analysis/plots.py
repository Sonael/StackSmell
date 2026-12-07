"""Figuras da análise: dose e resposta, tamanho de efeito por smell e médias das duas janelas."""

from __future__ import annotations

from pathlib import Path

import matplotlib
import matplotlib.ticker
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from ..config import Config  # noqa: E402
from ..log import get  # noqa: E402

log = get("stacksmell.plots")

SERIES = ["#0091A0", "#B4530C", "#6D4C9F"]
POS, NEG, NEUTRO = "#B4530C", "#0091A0", "#9AA2A8"
TINTA, TINTA2, TINTA3 = "#12212E", "#4A5568", "#8A8577"
SUPERFICIE, GRADE = "#FCFCFB", "#E4E2DC"


def estilo(ax) -> None:
    ax.set_facecolor(SUPERFICIE)
    ax.figure.set_facecolor(SUPERFICIE)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    for lado in ("left", "bottom"):
        ax.spines[lado].set_color(GRADE)
        ax.spines[lado].set_linewidth(1.0)
    ax.tick_params(colors=TINTA3, labelsize=9, length=3, width=1.0)
    ax.grid(True, color=GRADE, linewidth=0.8, alpha=0.9)
    ax.set_axisbelow(True)
    for lbl in ax.get_xticklabels() + ax.get_yticklabels():
        lbl.set_color(TINTA2)


def _salvar(fig, cfg: Config, nome: str) -> Path:
    cfg.dir_saida.mkdir(parents=True, exist_ok=True)
    destino = cfg.dir_saida / nome
    fig.savefig(destino, dpi=200, bbox_inches="tight", facecolor=SUPERFICIE)
    plt.close(fig)
    log.info("figura salva em %s", destino)
    return destino


ROTULOS = {
    "cpu_proc_pct_media": "CPU dos processos, %",
    "mem_proc_mb_media": "memoria dos processos, MB",
    "lat_p50": "latencia p50, segundos",
    "lat_p95": "latencia p95, segundos",
    "lat_p99": "latencia p99, segundos",
    "lat_media": "latencia media, segundos",
    "taxa_sucesso": "taxa de sucesso",
}


def rotulo(metrica: str) -> str:
    base = metrica[:-len("_delta")] if metrica.endswith("_delta") else metrica
    return ROTULOS.get(base, base)


def dose_resposta(df: pd.DataFrame, cfg: Config, *,
                  x: str = "dose_efetiva",
                  y: str = "cpu_proc_pct_media_delta",
                  nome: str = "dose_resposta.png") -> Path | None:
    """Um painel por módulo e uma série por smell, com a dose no eixo horizontal."""
    faltam = [c for c in (x, y, "modulo", "smell_id") if c not in df.columns]
    if faltam:
        log.warning("dose-resposta: colunas ausentes: %s", ", ".join(faltam))
        return None

    d = df[["modulo", "smell_id", x, y]].copy()
    d[x] = pd.to_numeric(d[x], errors="coerce")
    d[y] = pd.to_numeric(d[y], errors="coerce")
    d = d.dropna()
    d = d[d[x] > 0]
    d = d[d.groupby(["modulo", "smell_id"])[x].transform("nunique") >= 2]
    if len(d) < 4:
        log.warning("dose-resposta: apenas %d pontos com duas ou mais doses",
                    len(d))
        return None

    smells = sorted(d["smell_id"].unique())
    if len(smells) > len(SERIES):
        log.warning("dose-resposta: %d smells e %d cores; mostrando %s",
                    len(smells), len(SERIES), smells[:len(SERIES)])
        smells = smells[:len(SERIES)]
    cor = dict(zip(smells, SERIES))
    modulos = sorted(d["modulo"].unique())

    fig, eixos = plt.subplots(1, len(modulos), figsize=(4.4 * len(modulos), 4.6),
                              squeeze=False)
    for ax, mod in zip(eixos[0], modulos):
        estilo(ax)
        ax.set_xscale("log")
        ax.axhline(0, color=TINTA3, linewidth=1.0, zorder=2)
        for smell in smells:
            g = d[(d["modulo"] == mod) & (d["smell_id"] == smell)]
            if g.empty:
                continue
            ax.scatter(g[x], g[y], s=40, color=cor[smell], alpha=0.75,
                       edgecolor=SUPERFICIE, linewidth=1.2, zorder=3,
                       label=smell)
            if g[x].nunique() >= 2:
                coef, intercepto = np.polyfit(g[x], g[y], 1)
                grade = np.geomspace(g[x].min(), g[x].max(), 100)
                ax.plot(grade, coef * grade + intercepto, color=cor[smell],
                        linewidth=1.6, zorder=4)
        ax.set_xticks([1, 5, 30])
        ax.xaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())
        ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
        ax.set_title(mod, fontsize=11, color=TINTA, loc="left")
        ax.set_xlabel("dose efetiva (escala log)", fontsize=10, color=TINTA2)
    eixos[0][0].set_ylabel(f"Δ {rotulo(y)} (injetado − baseline)",
                           fontsize=10, color=TINTA2)

    alcas, nomes = [], []
    for ax in eixos[0]:
        for a, n in zip(*ax.get_legend_handles_labels()):
            if n not in nomes:
                alcas.append(a)
                nomes.append(n)
    leg = fig.legend(alcas, nomes, frameon=False, fontsize=10,
                     loc="lower center", ncols=len(nomes),
                     bbox_to_anchor=(0.5, -0.04))
    for texto in leg.get_texts():
        texto.set_color(TINTA2)
    fig.suptitle("Curva dose-resposta: dose injetada × degradacao medida",
                 fontsize=12, color=TINTA, x=0.01, ha="left")
    fig.tight_layout()
    return _salvar(fig, cfg, nome)


def ranking_efeito(testes: pd.DataFrame, cfg: Config, *,
                   metrica: str = "lat_p95",
                   nome: str = "ranking_efeito.png") -> Path | None:
    """Barras horizontais com o tamanho de efeito de cada smell."""
    if testes.empty or "metrica" not in testes.columns:
        return None
    d = testes[testes["metrica"] == metrica].copy()
    if d.empty:
        log.warning("ranking: nenhum teste para a metrica %s", metrica)
        return None

    d = (d.groupby("smell_id", as_index=False)
           .agg(efeito=("efeito", "mean"),
                significativo=("significativo", "any"),
                magnitude=("efeito_magnitude", "first"))
           .sort_values("efeito"))

    cores = [POS if v > 0.05 else NEG if v < -0.05 else NEUTRO
             for v in d["efeito"]]
    alturas = np.arange(len(d))

    fig, ax = plt.subplots(figsize=(7.6, 0.52 * len(d) + 2.0))
    estilo(ax)
    ax.grid(axis="y", visible=False)

    ax.barh(alturas, d["efeito"], height=0.62, color=cores, zorder=3)
    ax.axvline(0, color=TINTA3, linewidth=1.0, zorder=4)

    for i, (valor, sig, mag) in enumerate(
            zip(d["efeito"], d["significativo"], d["magnitude"])):
        direcao = "piorou" if valor > 0 else "melhorou" if valor < 0 else "sem efeito"
        marca = "" if sig else "  n.s."
        ax.text(valor + (0.02 if valor >= 0 else -0.02), i,
                f"{valor:+.2f}  {direcao} ({mag}){marca}",
                va="center", ha="left" if valor >= 0 else "right",
                fontsize=9, color=TINTA2)

    ax.set_yticks(alturas)
    ax.set_yticklabels(d["smell_id"], fontsize=10, color=TINTA)
    ax.set_xlabel("tamanho de efeito (positivo = degradou)",
                  fontsize=10, color=TINTA2)
    ax.set_title(f"Impacto por code smell — {metrica}",
                 fontsize=12, color=TINTA, pad=12, loc="left")
    limite = max(abs(d["efeito"].min()), abs(d["efeito"].max())) * 1.75 + 0.15
    ax.set_xlim(-limite, limite)
    return _salvar(fig, cfg, nome)


def antes_depois(df: pd.DataFrame, cfg: Config, *,
                 metrica: str = "lat_p95",
                 chaves: tuple[str, ...] = ("modulo", "smell_id", "carga"),
                 nome: str = "antes_depois.png") -> Path | None:
    """Média de cada configuração nas duas janelas."""
    col_b, col_i = f"{metrica}_baseline", f"{metrica}_injetado"
    if col_b not in df.columns or col_i not in df.columns:
        return None

    chaves = tuple(c for c in chaves if c in df.columns)
    d = (df.groupby(list(chaves), dropna=False)[[col_b, col_i]]
           .mean().reset_index().dropna())
    if d.empty:
        return None

    d["rotulo"] = d[list(chaves)].astype(str).agg(" · ".join, axis=1)
    d = d.sort_values(col_i)
    y = np.arange(len(d))

    fig, ax = plt.subplots(figsize=(8.0, 0.46 * len(d) + 2.2))
    estilo(ax)
    ax.grid(axis="y", visible=False)

    for i, (b, inj) in enumerate(zip(d[col_b], d[col_i])):
        ax.plot([b, inj], [i, i], color=GRADE, linewidth=2.0, zorder=2)

    ax.scatter(d[col_b], y, s=64, color=SERIES[0], zorder=3,
               edgecolor=SUPERFICIE, linewidth=1.6, label="baseline")
    ax.scatter(d[col_i], y, s=64, color=SERIES[1], zorder=4,
               edgecolor=SUPERFICIE, linewidth=1.6, label="injetado")

    ax.set_yticks(y)
    ax.set_yticklabels(d["rotulo"], fontsize=9, color=TINTA)
    ax.set_xlabel(rotulo(metrica), fontsize=10, color=TINTA2)
    ax.set_title(f"Baseline e injetado por configuracao — {metrica}",
                 fontsize=12, color=TINTA, pad=12, loc="left")

    leg = ax.legend(frameon=False, fontsize=10, loc="lower right",
                    ncols=2, handletextpad=0.5)
    for texto in leg.get_texts():
        texto.set_color(TINTA2)
    return _salvar(fig, cfg, nome)


def todos(df: pd.DataFrame, testes: pd.DataFrame,
          cfg: Config) -> list[Path]:
    saidas = [
        dose_resposta(df, cfg),
        ranking_efeito(testes, cfg),
        antes_depois(df, cfg),
    ]
    return [s for s in saidas if s is not None]
