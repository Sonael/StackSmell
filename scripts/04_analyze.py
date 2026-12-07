#!/usr/bin/env python3
"""Etapa 4: análise dos resultados.

    python scripts/04_analyze.py
    python scripts/04_analyze.py --baterias controle_ruido
    python scripts/04_analyze.py --sem-prometheus     # só as métricas do Rally

Arquivos gerados em out/:

    consolidado.csv      uma linha por rodada
    testes.csv           um teste por configuração e métrica
    anova.csv            ANOVA de smell e carga, por módulo
    estabilidade.csv     deriva do ambiente por métrica
    dose_resposta.png, ranking_efeito.png, antes_depois.png
    resumo.md            resumo dos resultados
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from stacksmell import log as slog  # noqa: E402
from stacksmell.agent import PatchStore  # noqa: E402
from stacksmell.analysis import consolidate, plots, stats  # noqa: E402
from stacksmell.config import carregar  # noqa: E402
from stacksmell.metrics import Prometheus  # noqa: E402


def _tabela_md(df: pd.DataFrame, fmt: str) -> str:
    """Converte uma tabela em texto Markdown."""
    def celula(v) -> str:
        if isinstance(v, float):
            return "" if pd.isna(v) else format(v, fmt)
        return str(v)
    linhas = ["| " + " | ".join(map(str, df.columns)) + " |",
              "|" + "---|" * len(df.columns)]
    for _, r in df.iterrows():
        linhas.append("| " + " | ".join(celula(v) for v in r) + " |")
    return "\n".join(linhas)


def escrever_resumo(cfg, df: pd.DataFrame, testes: pd.DataFrame,
                    dose: dict, controle: dict, store: PatchStore,
                    estab: pd.DataFrame, ruido: dict,
                    anova: pd.DataFrame) -> Path:
    linhas = ["# Resumo da analise", ""]

    linhas += ["## Rodadas", "",
               f"- consolidadas: **{len(df)}**"]
    if "status" in df.columns:
        for status, n in df["status"].value_counts().items():
            linhas.append(f"- {status}: {n}")
    if "modulo" in df.columns:
        linhas.append("- por modulo: " + ", ".join(
            f"{m} ({n})" for m, n in df["modulo"].value_counts().items()))

    linhas += ["", "## Controle negativo", "",
               f"- status: **{controle.get('status')}**",
               f"- {controle.get('mensagem', '')}"]
    if controle.get("metricas"):
        linhas.append(f"- metricas suspeitas: {', '.join(controle['metricas'])}")

    linhas += ["", "## Controle de ruido (sem smell nos dois lados)", "",
               f"- status: **{ruido.get('status')}**",
               f"- {ruido.get('mensagem', '')}"]
    if ruido.get("metricas"):
        linhas.append(f"- metricas suspeitas: {', '.join(ruido['metricas'])}")
    tab = ruido.get("tabela")
    if tab is not None and not tab.empty:
        linhas += ["", _tabela_md(tab, ".4g")]

    linhas += ["", "## Estabilidade do ambiente (janela de verificacao)", "",
               "- ao fim de cada rodada o codigo volta ao limpo e e medido de "
               "novo; deriva = (verificacao - baseline) / baseline",
               "- registrada como diagnostico: nenhuma rodada e descartada "
               "por ela", ""]
    if estab.empty:
        linhas.append("- sem dados de verificacao consolidados")
    else:
        linhas.append(_tabela_md(estab, ".2f"))

    if "erro" not in dose:
        linhas += ["", "## Curva dose-resposta", ""]
        linhas.append(f"- x = {dose['x']}, y = {dose['y']}; "
                      "uma regressao por modulo e smell")
        for g in dose["grupos"]:
            nome = f"{g.get('modulo')} / {g.get('smell_id')}"
            if "erro" in g:
                linhas.append(f"  - {nome}: nao calculada ({g['erro']})")
            else:
                linhas.append(
                    f"  - {nome}: inclinacao {g['coeficiente']:+.4g}, "
                    f"R2 {g['r2']:.3f}, p {g['p_valor']:.2e}, n {g['n']}")

    linhas += ["", "## ANOVA fatorial (smell x carga, um por modulo)", "",
               "- resposta: diferenca com smell - sem smell (%) de cada rodada; "
               "ANOVA classica se os residuos forem normais, ART (postos "
               "alinhados) se nao forem", ""]
    if anova.empty or "efeito" not in anova.columns:
        motivo = (anova["erro"].dropna().iloc[0]
                  if not anova.empty and "erro" in anova.columns else "sem dados")
        linhas.append(f"- nao calculada: {motivo}")
    else:
        cols = [c for c in ("modulo", "carga", "metrica", "metodo", "efeito",
                            "F", "p_valor", "eta2_parcial", "significativo")
                if c in anova.columns]
        linhas.append(_tabela_md(anova.dropna(subset=["efeito"])[cols], ".4g"))

    if not testes.empty:
        sig = testes[testes["significativo"] &
                     (testes["efeito_magnitude"] != "desprezivel")]
        linhas += ["", "## Efeitos significativos e nao desprezíveis", "",
                   f"- {len(sig)} de {len(testes)} testes", ""]
        if not sig.empty:
            cols = [c for c in ("modulo", "smell_id", "carga", "metrica",
                                "delta_pct", "p_valor", "efeito",
                                "efeito_magnitude") if c in sig.columns]
            topo = sig.reindex(sig["efeito"].abs().sort_values(
                ascending=False).index)[cols].head(15)
            linhas.append(_tabela_md(topo, ".4g"))

    prop = stats.metricas_propagacao(df)
    linhas += ["", "## Propagacao (smell num modulo, efeito medido no outro)", ""]
    sub = (testes[testes["metrica"].isin(prop)]
           if prop and not testes.empty else pd.DataFrame())
    if not prop:
        linhas.append("- sem rodadas de propagacao consolidadas ainda")
    elif sub.empty:
        linhas.append("- rodadas de propagacao ainda insuficientes "
                      "(3 ou mais por configuracao)")
    else:
        cols = [c for c in ("modulo", "smell_id", "metrica", "n", "delta_pct",
                            "p_valor", "significativo", "efeito_magnitude")
                if c in sub.columns]
        linhas.append(_tabela_md(sub[cols], ".4g"))

    ids = set(store.ids())
    faltando = [f for f in store.falhas() if f.get("patch_id") not in ids]
    linhas += ["", "## Geracao de patches", "",
               f"- patches no catalogo: {len(ids)}",
               f"- combinacoes sem patch: {len(faltando)}"]
    for f in faltando:
        linhas.append(f"  - {f.get('patch_id')}: {f.get('motivo')} "
                      f"(ultima funcao tentada: {f.get('funcao')})")

    nomes = [m.capitalize() for m in cfg.modulos]
    modulos = ", ".join(nomes[:-1]) + " e " + nomes[-1] if len(nomes) > 1 \
        else nomes[0]
    linhas += ["", "## Para as ameacas a validade", "",
               "- variacao natural do ambiente: ver a bateria controle_ruido "
               "e a secao de estabilidade (deriva da verificacao)",
               "- taxa de descarte de rodadas e motivos: coluna "
               "`motivo_descarte` do consolidado (com --incluir-descartadas) "
               f"e {len(list((cfg.dir_runs / 'descartadas').glob('*.json')))} "
               "descarte(s) ja refeito(s) em data/runs/descartadas/",
               f"- {len(nomes)} modulos apenas ({modulos}): a generalizacao "
               "do ranking de impacto e limitada a eles",
               "- smell parcialmente executado: a carga passa por apenas parte "
               "dos trechos injetados (coluna `fracao_executada`); por isso a "
               "curva usa a dose efetiva, nao a nominal", ""]

    cfg.dir_saida.mkdir(parents=True, exist_ok=True)
    destino = cfg.dir_saida / "resumo.md"
    destino.write_text("\n".join(linhas), encoding="utf-8")
    return destino


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--baterias", action="append",
                   help="filtra por bateria; repetivel")
    p.add_argument("--incluir-descartadas", action="store_true")
    p.add_argument("--sem-prometheus", action="store_true")
    p.add_argument("--metrica", default="cpu_proc_pct_media",
                   help="metrica principal dos graficos (padrao: CPU por "
                        "servico, robusta; use lat_p95 para latencia)")
    p.add_argument("--reconsolidar", action="store_true",
                   help="ignora out/consolidado.csv e recalcula do zero")
    args = p.parse_args()

    cfg = carregar()
    cfg.preparar_diretorios()
    log = slog.setup("analise", cfg.dir_logs)
    store = PatchStore(cfg.dir_patches)

    csv = cfg.dir_saida / "consolidado.csv"
    if csv.exists() and not args.reconsolidar:
        df = consolidate.carregar(cfg)
        log.info("consolidado carregado de %s (%d linhas)", csv, len(df))
    else:
        prom = None if args.sem_prometheus else Prometheus(cfg.prometheus_url)
        df = consolidate.consolidar(
            cfg, incluir_descartadas=args.incluir_descartadas, prom=prom)
        if df.empty:
            log.error("nenhuma rodada valida para analisar")
            return 1
        consolidate.salvar(df, cfg)

    if args.baterias and "bateria" in df.columns:
        df = df[df["bateria"].isin(args.baterias)]
        log.info("filtrado para %s: %d linhas", args.baterias, len(df))

    testes = stats.por_configuracao(df)
    if testes.empty:
        log.warning("nenhum teste pode ser calculado (amostra pequena?)")
    else:
        stats.salvar(testes, cfg)
        sig = testes[testes["significativo"]]
        log.info("%d de %d testes significativos (alfa=%.2f)",
                 len(sig), len(testes), stats.ALFA)

    controle = stats.checar_controle_negativo(testes)
    nivel = log.info if controle.get("status") == "ok" else log.warning
    nivel("controle negativo: %s — %s", controle.get("status"),
          controle.get("mensagem"))

    ruido = stats.checar_controle_ruido(testes)
    nivel = log.info if ruido.get("status") == "ok" else log.warning
    nivel("controle de ruido: %s — %s", ruido.get("status"),
          ruido.get("mensagem"))

    estab = stats.estabilidade(df)
    if estab.empty:
        log.warning("estabilidade: sem janela de verificacao consolidada "
                    "(consolidado antigo? use --reconsolidar)")
    else:
        estab.to_csv(cfg.dir_saida / "estabilidade.csv", index=False,
                     encoding="utf-8")
        for _, e in estab.iterrows():
            log.info("deriva %s: mediana %.2f%%, max %.2f%% (n %d)",
                     e["metrica"], e["desvio_abs_mediana_pct"],
                     e["desvio_abs_max_pct"], e["n"])

    dose = stats.dose_resposta_por_grupo(df, y=f"{args.metrica}_delta")
    if "erro" in dose:
        log.warning("dose-resposta: %s", dose["erro"])
    else:
        for g in dose["grupos"]:
            log.info("dose-resposta %s/%s: %s", g.get("modulo"),
                     g.get("smell_id"), g.get("interpretacao", g.get("erro")))
    (cfg.dir_saida / "dose_resposta.json").write_text(
        json.dumps(dose, ensure_ascii=False, indent=2), encoding="utf-8")

    anova = stats.anova_por_grupo(df)
    if not anova.empty:
        anova.to_csv(cfg.dir_saida / "anova.csv", index=False, encoding="utf-8")
    if anova.empty or "efeito" not in anova.columns:
        log.warning("ANOVA fatorial nao calculada (precisa de 2+ smells e "
                    "2+ cargas, todas as combinacoes)")
    else:
        for _, a in anova.dropna(subset=["efeito"]).iterrows():
            log.info("ANOVA %s/%s %s %s: F=%.2f p=%.3g (%s)", a.get("modulo"),
                     a.get("carga"), a["metrica"], a["efeito"], a["F"],
                     a["p_valor"], a["metodo"])

    figuras = []
    f = plots.dose_resposta(df, cfg, y=f"{args.metrica}_delta")
    if f:
        figuras.append(f)
    f = plots.ranking_efeito(testes, cfg, metrica=args.metrica)
    if f:
        figuras.append(f)
    f = plots.antes_depois(df, cfg, metrica=args.metrica)
    if f:
        figuras.append(f)
    log.info("%d figura(s) gerada(s)", len(figuras))

    resumo = escrever_resumo(cfg, df, testes, dose, controle, store, estab,
                             ruido, anova)
    log.info("resumo em %s", resumo)
    log.info("saida completa em %s", cfg.dir_saida)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
