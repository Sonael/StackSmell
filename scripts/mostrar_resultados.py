#!/usr/bin/env python3
"""Mostra no terminal o resumo dos resultados de uma análise.

Uma linha por smell, com a variação média de CPU, memória e latência. O `*` marca os resultados
significativos e com efeito não desprezível.

    python scripts/mostrar_resultados.py          # lê out/
    python scripts/mostrar_resultados.py pasta    # lê outra pasta
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

METRICAS = {"cpu_proc_pct_media": "CPU %", "mem_proc_mb_media": "Memoria %",
            "lat_p50": "Lat. p50 %", "lat_p95": "Lat. p95 %"}


def main() -> int:
    pasta = Path(sys.argv[1] if len(sys.argv) > 1 else "out")
    t = pd.read_csv(pasta / "testes.csv")
    t = t[t["metrica"].isin(METRICAS)]
    t["celula"] = t["delta_pct"].map("{:+.1f}".format) + t.apply(
        lambda r: " *" if r["significativo"] and r["efeito_magnitude"] != "desprezivel"
        else "", axis=1)

    for (modulo, carga), g in t.groupby(["modulo", "carga"]):
        tab = g.pivot_table(index="smell_id", columns="metrica", values="celula",
                            aggfunc="first")[[m for m in METRICAS if m in set(g["metrica"])]]
        tab.columns = [METRICAS[c] for c in tab.columns]
        tab.insert(0, "rodadas", g.groupby("smell_id")["n"].max())
        tab.index = tab.index.str.replace("__sem_patch__", "(sem smell)")
        print(f"\n== {modulo} / carga {carga}   (* = significativo)\n")
        print(tab.to_string())

    estab = pasta / "estabilidade.csv"
    if estab.exists():
        print("\n== estabilidade (verificacao vs baseline, %)\n")
        print(pd.read_csv(estab).round(2).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
