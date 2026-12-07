"""Cobertura sob carga: quais linhas a carga executa.

A API do módulo roda temporariamente com o coverage.py enquanto o Rally aplica a carga. Um
invólucro importa a aplicação WSGI original e liga a medição só depois, e a configuração original
do uWSGI é restaurada ao fim. Saída: data/profiles/executadas_<modulo>.json.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from ..config import Config, ModuloConfig
from ..log import get

log = get("stacksmell.profiling")

DIR_REMOTO = "/opt/stack/sbcov"

_INVOLUCRO = '''"""Involucro TEMPORARIO do stacksmell (Etapa 1, cobertura). Pode apagar."""
import importlib
import time

_original = importlib.import_module("{alvo}").application

# so depois da aplicacao carregada: a inicializacao nao entra na medicao
import atexit
import coverage


def _concorrencia():
    try:
        import eventlet.patcher
        if eventlet.patcher.is_monkey_patched("thread"):
            return ["eventlet"]
    except Exception:
        pass
    return ["thread"]


_cov = coverage.Coverage(data_file="{dados}/{pacote}.cov", data_suffix=True,
                         source_pkgs=["{pacote}"], concurrency=_concorrencia(),
                         config_file=False)
_cov.start()
atexit.register(_cov.save)
try:
    import uwsgi
    uwsgi.atexit = _cov.save
except Exception:
    pass
_ultimo = [time.monotonic()]


def application(environ, start_response):
    try:
        return _original(environ, start_response)
    finally:
        if time.monotonic() - _ultimo[0] > 10:
            _ultimo[0] = time.monotonic()
            try:
                _cov.save()
            except Exception:
                pass
'''

_EXPORTAR = '''import glob, json, os, sys
import coverage
pacote, repo = sys.argv[1], sys.argv[2]
base = os.path.join("{dados}", pacote + ".cov")
if not glob.glob(base + ".*"):
    print("{{}}"); sys.exit(0)
cov = coverage.Coverage(data_file=base)
cov.combine(keep=True)
d = cov.get_data()
saida = {{}}
for f in d.measured_files():
    rel = os.path.relpath(f, repo)
    if not rel.startswith(".."):
        saida[rel] = sorted(d.lines(f) or [])
print(json.dumps(saida))
'''


def _servico_api(mod: ModuloConfig) -> str:
    """Serviço da API do módulo, que é o primeiro da lista."""
    return mod.servicos[0]


def _ini_do_servico(remote, servico: str) -> str:
    r = remote.run(f"systemctl cat {shlex.quote(servico)}", check=True)
    m = re.search(r"--ini\s+(\S+)", r.out)
    if not m:
        raise RuntimeError(f"{servico} nao roda sob uWSGI (sem --ini)")
    return m.group(1)


def _modulo_wsgi(remote, ini: str) -> str:
    original = ini + ".sb-orig" if remote.existe(ini + ".sb-orig") else ini
    m = re.search(r"^module\s*=\s*([\w.]+):application\s*$",
                  remote.ler_texto(original), re.M)
    if not m:
        raise RuntimeError(f"'module = ...:application' nao encontrado em {original}")
    return m.group(1)


def instalar_involucro(cfg: Config, remote, modulo: str, prefixo: str,
                       modelo: str, limpar: str) -> str:
    """Instala um invólucro da aplicação WSGI e aponta o uWSGI da API para ele."""
    mod = cfg.modulo(modulo)
    servico = _servico_api(mod)
    ini = _ini_do_servico(remote, servico)
    alvo = _modulo_wsgi(remote, ini)
    dados = f"{DIR_REMOTO}/dados"

    remote.run(f"mkdir -p {dados} && rm -f {dados}/{limpar}", check=True)
    remote.escrever_texto(f"{DIR_REMOTO}/{prefixo}_{mod.pacote}.py",
                          modelo.format(alvo=alvo, dados=dados,
                                        pacote=mod.pacote))
    q = shlex.quote(ini)
    remote.sudo(f"cp -n {q} {q}.sb-orig", check=True)
    remote.sudo(f"sed -i -E 's#^module = .*#module = {prefixo}_{mod.pacote}:application#' {q}",
                check=True)
    remote.run(f"grep -q '^pythonpath = {DIR_REMOTO}$' {q} || "
               f"echo 'pythonpath = {DIR_REMOTO}' | sudo -n tee -a {q} >/dev/null",
               check=True)
    log.info("%s LIGADO em %s (%s -> %s_%s)", prefixo, servico, alvo, prefixo,
             mod.pacote)
    remote.systemctl_restart([servico])
    ok, msg = remote.esperar_servicos([servico])
    if not ok:
        raise RuntimeError(f"{servico} nao voltou com {prefixo} ligado: {msg}")
    return ini


def ligar(cfg: Config, remote, modulo: str) -> str:
    """Instala o invólucro da cobertura e devolve o arquivo de configuração do uWSGI."""
    pacote = cfg.modulo(modulo).pacote
    return instalar_involucro(cfg, remote, modulo, "sb_cov", _INVOLUCRO,
                              f"{pacote}.cov*")


def desligar(cfg: Config, remote, modulo: str) -> None:
    """Restaura a configuração original do uWSGI e reinicia a API."""
    mod = cfg.modulo(modulo)
    servico = _servico_api(mod)
    ini = _ini_do_servico(remote, servico)
    if remote.existe(ini + ".sb-orig"):
        remote.sudo(f"mv -f {shlex.quote(ini)}.sb-orig {shlex.quote(ini)}", check=True)
        log.info("involucro DESLIGADO em %s (.ini original restaurado)", servico)
    remote.systemctl_restart([servico])
    ok, msg = remote.esperar_servicos([servico])
    if not ok:
        log.error("%s nao voltou apos restaurar o .ini: %s", servico, msg)


def exportar(cfg: Config, remote, modulo: str) -> dict[str, list[int]]:
    mod = cfg.modulo(modulo)
    script = f"{DIR_REMOTO}/exportar.py"
    remote.escrever_texto(script, _EXPORTAR.format(dados=f"{DIR_REMOTO}/dados"))
    r = remote.run(f"{shlex.quote(cfg.python_remoto)} {script} "
                   f"{mod.pacote} {shlex.quote(mod.repo_remoto)}",
                   check=True, timeout=600)
    return json.loads(r.out.strip().splitlines()[-1])


def medir_cobertura(cfg: Config, remote, driver, modulo: str,
                    duracao: int = 120, carga: str = "baixo",
                    cargas: list[str] | None = None) -> Path:
    """Liga a cobertura, roda a carga, exporta o resultado e restaura o serviço.

    Com várias cargas, grava a interseção das linhas executadas em cada uma.
    """
    mod = cfg.modulo(modulo)
    servico = _servico_api(mod)
    linhas: dict[str, list[int]] | None = None
    for c in (cargas or [carga]):
        try:
            ligar(cfg, remote, modulo)
            log.info("carga de %ds (%s) em %s sob cobertura", duracao, c, modulo)
            res = driver.executar(mod, cfg.carga(modulo, c), duracao,
                                  rotulo=f"cobertura_{modulo}_{c}")
            log.info("carga da cobertura: %s", getattr(res, "__dict__", res))
            remote.sudo(f"systemctl stop {shlex.quote(servico)}", check=True)
            desta = exportar(cfg, remote, modulo)
        finally:
            desligar(cfg, remote, modulo)
        log.info("cobertura com a carga %s: %d arquivo(s)", c, len(desta))
        linhas = desta if linhas is None else {
            arq: sorted(set(ls) & set(desta[arq]))
            for arq, ls in linhas.items()
            if arq in desta and set(ls) & set(desta[arq])}
    carga = "+".join(cargas) if cargas else carga

    destino = cfg.dir_profiles / f"executadas_{modulo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(
        {"modulo": modulo, "servico": servico, "carga": carga,
         "duracao_s": duracao, "arquivos": linhas},
        ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("cobertura de %s: %d arquivo(s) com linhas executadas -> %s",
             modulo, len(linhas), destino)
    return destino


def carregar_executadas(cfg: Config, modulo: str) -> dict[str, set[int]] | None:
    """Linhas executadas por arquivo, ou None se a cobertura não foi medida."""
    caminho = cfg.dir_profiles / f"executadas_{modulo}.json"
    if not caminho.exists():
        return None
    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    return {arq: set(linhas) for arq, linhas in bruto["arquivos"].items()}
