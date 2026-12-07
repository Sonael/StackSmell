"""Frequência sob carga: quantas vezes cada função roda por operação do Rally.

Um invólucro da aplicação WSGI liga o cProfile durante cada requisição, e cada processo grava os
seus dados. A configuração original do uWSGI é restaurada ao fim.
Saída: data/profiles/chamadas_<modulo>.json.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from ..config import Config
from ..log import get
from .cobertura import (DIR_REMOTO, _servico_api, desligar,
                        instalar_involucro)

log = get("stacksmell.profiling")

_INVOLUCRO = '''"""Involucro TEMPORARIO do stacksmell (Etapa 1, frequencia). Pode apagar."""
import atexit
import cProfile
import importlib
import os
import time

_original = importlib.import_module("{alvo}").application

_perfil = cProfile.Profile()
_req = [0]
_ultimo = [time.monotonic()]


def _salvar():
    pid = os.getpid()
    try:
        _perfil.dump_stats("{dados}/{pacote}.%d.prof" % pid)
        with open("{dados}/{pacote}.%d.req" % pid, "w") as f:
            f.write(str(_req[0]))
    except Exception:
        pass


atexit.register(_salvar)
try:
    import uwsgi
    uwsgi.atexit = _salvar
except Exception:
    pass


def application(environ, start_response):
    try:
        _perfil.enable()
        ligado = True
    except Exception:          # outro profiler ativo: atende sem medir
        ligado = False
    try:
        return _original(environ, start_response)
    finally:
        if ligado:
            _perfil.disable()
            _req[0] += 1
            if time.monotonic() - _ultimo[0] > 10:
                _ultimo[0] = time.monotonic()
                _salvar()
'''

_EXPORTAR = '''import glob, json, os, pstats, sys
pacote, repo = sys.argv[1], sys.argv[2]
base = os.path.join("{dados}", pacote)
reqs = 0
for f in glob.glob(base + ".*.req"):
    try:
        reqs += int(open(f).read().strip() or 0)
    except ValueError:
        pass
arqs = glob.glob(base + ".*.prof")
funcoes = []
if arqs:
    st = pstats.Stats(*arqs)
    for (arq, linha, nome), (primitivas, chamadas, tt, ct, _) in st.stats.items():
        rel = os.path.relpath(arq, repo)
        if rel.startswith("..") or not arq.endswith(".py"):
            continue
        funcoes.append({{"arquivo": rel, "linha": linha, "funcao": nome,
                        "chamadas": chamadas, "tempo_proprio_s": round(tt, 6),
                        "tempo_total_s": round(ct, 6)}})
print(json.dumps({{"requisicoes": reqs, "funcoes": funcoes}}))
'''


def ligar(cfg: Config, remote, modulo: str) -> str:
    """Instala o invólucro do cProfile na API do módulo."""
    pacote = cfg.modulo(modulo).pacote
    return instalar_involucro(cfg, remote, modulo, "sb_prof", _INVOLUCRO,
                              f"{pacote}.*.prof {pacote}.*.req")


def exportar(cfg: Config, remote, modulo: str) -> dict:
    mod = cfg.modulo(modulo)
    script = f"{DIR_REMOTO}/exportar_frequencia.py"
    remote.escrever_texto(script, _EXPORTAR.format(dados=f"{DIR_REMOTO}/dados"))
    r = remote.run(f"{shlex.quote(cfg.python_remoto)} {script} "
                   f"{mod.pacote} {shlex.quote(mod.repo_remoto)}",
                   check=True, timeout=600)
    return json.loads(r.out.strip().splitlines()[-1])


def resumir(bruto: dict, operacoes: int | None = None) -> list[dict]:
    """Chamadas de cada função por operação e por requisição, das mais usadas para as menos usadas."""
    n = bruto.get("requisicoes") or 0
    soma: dict[tuple[str, str], dict] = {}
    for f in bruto.get("funcoes", []):
        k = (f["arquivo"], f["funcao"])
        s = soma.setdefault(k, {"arquivo": k[0], "funcao": k[1],
                                "linha": f["linha"], "chamadas": 0,
                                "tempo_proprio_s": 0.0, "tempo_total_s": 0.0})
        s["chamadas"] += f["chamadas"]
        s["tempo_proprio_s"] += f["tempo_proprio_s"]
        s["tempo_total_s"] += f["tempo_total_s"]
    saida = []
    for s in soma.values():
        s["por_requisicao"] = round(s["chamadas"] / n, 4) if n else None
        s["por_operacao"] = (round(s["chamadas"] / operacoes, 4)
                             if operacoes else None)
        saida.append(s)
    return sorted(saida, key=lambda s: s["chamadas"], reverse=True)


def medir_frequencia(cfg: Config, remote, driver, modulo: str,
                     duracao: int = 120, carga: str = "baixo") -> Path:
    """Liga o cProfile, roda a carga, exporta o resultado e restaura o serviço."""
    mod = cfg.modulo(modulo)
    servico = _servico_api(mod)
    try:
        ligar(cfg, remote, modulo)
        log.info("carga de %ds (%s) em %s sob cProfile", duracao, carga, modulo)
        res = driver.executar(mod, cfg.carga(modulo, carga), duracao,
                              rotulo=f"frequencia_{modulo}")
        operacoes = getattr(res, "iteracoes", None)
        if operacoes is not None and getattr(res, "escrita", None):
            operacoes += res.escrita.iteracoes
        remote.sudo(f"systemctl stop {shlex.quote(servico)}", check=True)
        bruto = exportar(cfg, remote, modulo)
    finally:
        desligar(cfg, remote, modulo)

    funcoes = resumir(bruto, operacoes)
    destino = cfg.dir_profiles / f"chamadas_{modulo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(
        {"modulo": modulo, "servico": servico, "carga": carga,
         "duracao_s": duracao, "operacoes": operacoes,
         "requisicoes": bruto.get("requisicoes"),
         "funcoes": funcoes}, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("frequencia de %s: %s operacao(oes), %d requisicao(oes) HTTP, "
             "%d funcao(oes) -> %s", modulo, operacoes,
             bruto.get("requisicoes") or 0, len(funcoes), destino)
    for f in funcoes[:10]:
        log.info("  %8s/op  %s :: %s", f["por_operacao"], f["arquivo"],
                 f["funcao"])
    return destino


def carregar_chamadas(cfg: Config, modulo: str
                      ) -> dict[tuple[str, str], float] | None:
    """Chamadas por operação de cada função, ou None se a frequência não foi medida."""
    caminho = cfg.dir_profiles / f"chamadas_{modulo}.json"
    if not caminho.exists():
        return None
    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    return {(f["arquivo"], f["funcao"]):
            (f.get("por_operacao") if f.get("por_operacao") is not None
             else f.get("por_requisicao")) or 0.0
            for f in bruto["funcoes"]}
