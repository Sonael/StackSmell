#!/usr/bin/env python3
"""Vazão máxima de cada API medida com o Rally.

Para cada taxa pedida, roda o cenário de leitura por alguns segundos no código original e compara a
taxa pedida com a obtida. A API saturou quando a taxa obtida fica abaixo da pedida e a latência
cresce. Não deve ser executado durante a Etapa 3.

    python scripts/teto_rally.py
    python scripts/teto_rally.py --modulo nova --ritmo 6 --ritmo 8 --duracao 60
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stacksmell.config import carregar  # noqa: E402

RITMOS = {"nova": [4, 6, 8], "neutron": [10, 14, 18], "keystone": [6, 9, 12]}


def medir(cfg, env, modulo: str, rps: float, duracao: int) -> None:
    rally = cfg.cru.get("rally", {})
    comando = rally.get("comando", "rally")
    deployment = rally.get("deployment", "devstack")
    m = cfg.modulo(modulo)
    tarefa = cfg.raiz / m.cenarios_rally["alto"]
    conc = cfg.carga(modulo, "alto").concorrencia
    args = json.dumps({"duration": duracao, "rps": rps, "concurrency": conc,
                       "timeout": 60})

    p = subprocess.run(
        f"{comando} --plugin-paths={shlex.quote(str(cfg.raiz / 'config/rally/plugins'))} "
        f"task start --env {shlex.quote(deployment)} "
        f"--task {shlex.quote(str(tarefa))} --task-args {shlex.quote(args)}",
        shell=True, capture_output=True, text=True, env=env, timeout=900)
    uuid = next((t for t in p.stdout.split()
                 if len(t) == 36 and t.count("-") == 4), None)
    if not uuid:
        print(f"{modulo:9s} pedido {rps:5.1f} req/s | FALHOU: "
              f"{(p.stdout + p.stderr)[-300:]}", flush=True)
        return

    with tempfile.TemporaryDirectory() as tmp:
        destino = Path(tmp) / "relatorio.json"
        subprocess.run(f"{comando} task report --json --uuid {uuid} "
                       f"--out {shlex.quote(str(destino))}",
                       shell=True, capture_output=True, env=env)
        bruto = json.loads(destino.read_text(encoding="utf-8"))

    w = bruto["tasks"][0]["subtasks"][0]["workloads"][0]
    its = w["data"]
    ok = sorted(i["duration"] for i in its if not i.get("error"))
    erros = sum(1 for i in its if i.get("error"))
    obtido = len(its) / w["load_duration"]
    p50 = f"{ok[len(ok) // 2]:.3f}s" if ok else "-"
    print(f"{modulo:9s} conc {conc:2d} | pedido {rps:5.1f} req/s | "
          f"obtido {obtido:5.1f} req/s | p50 {p50} | erros {erros}", flush=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--modulo", action="append", dest="modulos",
                   help="repetivel; padrao: nova, neutron e keystone")
    p.add_argument("--ritmo", action="append", type=float, dest="ritmos",
                   help="req/s a testar; repetivel; padrao: RITMOS do modulo")
    p.add_argument("--duracao", type=int, default=30,
                   help="segundos de carga por ritmo (padrao 30)")
    args = p.parse_args()

    cfg = carregar()
    env = {**os.environ, **cfg.openstack.as_env()}
    for modulo in args.modulos or list(RITMOS):
        for rps in args.ritmos or RITMOS.get(modulo, []):
            medir(cfg, env, modulo, rps, args.duracao)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
