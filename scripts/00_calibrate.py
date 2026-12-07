#!/usr/bin/env python3
"""Calibração com o SDK do OpenStack: vazão e latência da API por nível de concorrência.

Mede a operação de leitura da carga de cada módulo e sugere os níveis de carga, sem alterar a
configuração.

    python scripts/00_calibrate.py
    python scripts/00_calibrate.py --modulo nova --duracao 8
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openstack  # noqa: E402
from keystoneauth1 import session as ks_session  # noqa: E402
from keystoneauth1.identity import v3  # noqa: E402

from stacksmell.config import carregar  # noqa: E402

NIVEIS = [1, 2, 4, 8, 16, 32, 64]


def _conexao(env):
    return openstack.connect(
        auth_url=env["OS_AUTH_URL"], username=env["OS_USERNAME"],
        password=env["OS_PASSWORD"], project_name=env["OS_PROJECT_NAME"],
        user_domain_id=env["OS_USER_DOMAIN_ID"],
        project_domain_id=env["OS_PROJECT_DOMAIN_ID"],
        region_name=env["OS_REGION_NAME"], api_timeout=30)


def _operacao(modulo: str, env):
    """Devolve uma função que faz uma requisição da carga do módulo."""
    if modulo == "nova":
        conn = _conexao(env)
        return lambda: list(conn.compute.servers(details=True))
    if modulo == "neutron":
        conn = _conexao(env)
        return lambda: list(conn.network.networks())
    if modulo == "keystone":
        url = env["OS_AUTH_URL"].rstrip("/")
        sess = ks_session.Session()

        def emitir_e_validar():
            auth = v3.Password(
                auth_url=url, username=env["OS_USERNAME"],
                password=env["OS_PASSWORD"], project_name=env["OS_PROJECT_NAME"],
                user_domain_id=env["OS_USER_DOMAIN_ID"],
                project_domain_id=env["OS_PROJECT_DOMAIN_ID"])
            tok = auth.get_token(sess)
            sess.get(f"{url}/v3/auth/tokens",
                     headers={"X-Auth-Token": tok, "X-Subject-Token": tok},
                     raise_exc=True)
        return emitir_e_validar
    raise ValueError(f"modulo sem operacao de calibracao: {modulo}")


def _nivel(modulo: str, env, conc: int, dur: float):
    fim = time.time() + dur
    lats: list[float] = []
    erros = [0]
    trava = threading.Lock()

    def worker():
        op = _operacao(modulo, env)
        try:
            op()
        except Exception:
            pass
        while time.time() < fim:
            t0 = time.time()
            try:
                op()
                with trava:
                    lats.append(time.time() - t0)
            except Exception:
                with trava:
                    erros[0] += 1

    ths = [threading.Thread(target=worker) for _ in range(conc)]
    t0 = time.time()
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    decorrido = time.time() - t0
    lats.sort()

    def pct(p):
        return lats[min(len(lats) - 1, int(p * len(lats)))] if lats else float("nan")
    return len(lats) / decorrido, pct(0.5), pct(0.95), erros[0]


def calibrar(modulo: str, env, dur: float) -> float:
    print(f"\n=== {modulo}")
    print(f"{'conc':>5} {'req/s':>9} {'p50(ms)':>9} {'p95(ms)':>9} {'erros':>7}")
    teto = 0.0
    for conc in NIVEIS:
        vazao, p50, p95, erros = _nivel(modulo, env, conc, dur)
        print(f"{conc:>5} {vazao:>9.1f} {p50*1000:>9.1f} {p95*1000:>9.1f} "
              f"{erros:>7}", flush=True)
        teto = max(teto, vazao)
        if erros > 0:
            print("  (erros apareceram — parando a rampa aqui)")
            break
    print(f"teto de {modulo} ~ {teto:.0f} req/s")
    return teto


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--modulo", action="append", dest="modulos",
                   help="repetivel; padrao: todos do experiment.yaml")
    p.add_argument("--duracao", type=float, default=8.0,
                   help="segundos por nivel de concorrencia (padrao 8)")
    args = p.parse_args()

    cfg = carregar()
    env = cfg.openstack.as_env()
    modulos = args.modulos or list(cfg.modulos)
    print(f"alvo: {env['OS_AUTH_URL']} | usuario {env['OS_USERNAME']} "
          f"| projeto {env['OS_PROJECT_NAME']}")

    tetos = {m: calibrar(m, env, args.duracao) for m in modulos}
    menor = min(tetos, key=tetos.get)
    t = tetos[menor]
    print("\n" + "=" * 50)
    for m, v in tetos.items():
        print(f"  {m:10s} teto ~ {v:5.0f} req/s")
    print(f"menor teto: {menor} ({t:.0f} req/s)")
    print(f"Sugestao p/ experiment.yaml:  baixo ~ {t*0.25:.0f} req/s   "
          f"|   alto ~ {t*0.75:.0f} req/s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
