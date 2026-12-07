"""Limpeza e verificação do ambiente entre as rodadas.

Só são removidos os recursos cujo nome tem os prefixos de teste conhecidos.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import Config
from ..log import get

log = get("stacksmell.cleanup")

PREFIXOS = (r"^s_rally_", r"^c_rally_", r"^rally_", r"^test_", r"^stacksmell_")
RE_TESTE = re.compile("|".join(PREFIXOS))


@dataclass
class Relatorio:
    removidos: dict[str, int] = field(default_factory=dict)
    erros: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.removidos.values())

    def __str__(self) -> str:
        if not self.total and not self.erros:
            return "nada a limpar"
        partes = [f"{k}={v}" for k, v in self.removidos.items() if v]
        s = ", ".join(partes) or "0"
        return s + (f" | {len(self.erros)} erro(s)" if self.erros else "")


def _conectar(cfg: Config):
    import openstack
    env = cfg.openstack.as_env()
    return openstack.connect(
        auth_url=env["OS_AUTH_URL"],
        username=env["OS_USERNAME"],
        password=env["OS_PASSWORD"],
        project_name=env["OS_PROJECT_NAME"],
        user_domain_id=env["OS_USER_DOMAIN_ID"],
        project_domain_id=env["OS_PROJECT_DOMAIN_ID"],
        region_name=env["OS_REGION_NAME"],
    )


def _e_de_teste(nome: str | None) -> bool:
    return bool(nome) and bool(RE_TESTE.search(nome))


def limpar(cfg: Config, *, modulos: list[str] | None = None) -> Relatorio:
    """Remove os recursos de teste que sobraram."""
    rel = Relatorio()
    try:
        conn = _conectar(cfg)
    except Exception as e:
        rel.erros.append(f"conexao: {type(e).__name__}: {e}")
        return rel

    alvos = set(modulos or ["nova", "keystone"])

    if "nova" in alvos:
        rel.removidos["servidores"] = _remover(
            rel, conn.compute.servers, conn.compute.delete_server, "servidor")

    if "keystone" in alvos:
        rel.removidos["projetos"] = _remover(
            rel, conn.identity.projects, conn.identity.delete_project,
            "projeto")
        rel.removidos["usuarios"] = _remover(
            rel, conn.identity.users, conn.identity.delete_user, "usuario")

    for chave, listar, apagar, rotulo in (
        ("redes", _attr(conn, "network", "networks"),
         _attr(conn, "network", "delete_network"), "rede"),
        ("volumes", _attr(conn, "block_storage", "volumes"),
         _attr(conn, "block_storage", "delete_volume"), "volume"),
        ("imagens", _attr(conn, "image", "images"),
         _attr(conn, "image", "delete_image"), "imagem"),
    ):
        if listar and apagar:
            rel.removidos[chave] = _remover(rel, listar, apagar, rotulo)

    if rel.total:
        log.info("limpeza: %s", rel)
    return rel


def _attr(conn, servico: str, atributo: str):
    """Lê um atributo de um serviço da conexão e tolera o serviço desabilitado."""
    try:
        return getattr(getattr(conn, servico), atributo, None)
    except Exception:
        return None


def _remover(rel: Relatorio, listar, apagar, rotulo: str) -> int:
    n = 0
    try:
        itens = list(listar())
    except Exception as e:
        rel.erros.append(f"listar {rotulo}: {type(e).__name__}: {e}")
        return 0

    for item in itens:
        nome = getattr(item, "name", None)
        if not _e_de_teste(nome):
            continue
        try:
            apagar(item, ignore_missing=True)
            n += 1
        except TypeError:
            try:
                apagar(item)
                n += 1
            except Exception as e:
                rel.erros.append(f"apagar {rotulo} {nome}: {e}")
        except Exception as e:
            rel.erros.append(f"apagar {rotulo} {nome}: {e}")
    return n


NOVA_MANAGE = "/opt/stack/data/venv/bin/nova-manage --config-file /etc/nova/nova.conf"

_SQL_ESTADO = (
    "SELECT 'nova_instancias', COUNT(*) FROM nova_cell1.instances;"
    "SELECT 'nova_instancias_apagadas', COUNT(*) FROM nova_cell1.instances WHERE deleted <> 0;"
    "SELECT 'nova_acoes', COUNT(*) FROM nova_cell1.instance_actions;"
    "SELECT 'nova_api_mapeamentos', COUNT(*) FROM nova_api.instance_mappings;"
    "SELECT 'neutron_portas', COUNT(*) FROM neutron.ports;"
    "SELECT 'neutron_redes', COUNT(*) FROM neutron.networks;"
    "SELECT 'keystone_projetos', COUNT(*) FROM keystone.project;"
)


def limpar_banco_nova(remote) -> str:
    """Retira do banco do Nova os servidores já apagados."""
    r1 = remote.run(f"{NOVA_MANAGE} db archive_deleted_rows --all-cells --until-complete",
                    timeout=600)
    r2 = remote.run(f"{NOVA_MANAGE} db purge --all --all-cells", timeout=600)
    if r1.rc not in (0, 1) or r2.rc not in (0, 3):
        raise RuntimeError(f"nova-manage falhou (archive rc={r1.rc}, purge rc={r2.rc}): "
                           f"{(r1.err or r2.err).strip()[:300]}")
    return f"archive rc={r1.rc}, purge rc={r2.rc}"


def estado_ambiente(remote) -> dict:
    """Lê o estado da máquina alvo no início da rodada."""
    cmd = (f'mysql -N -e "{_SQL_ESTADO}" 2>/dev/null; '
           "awk '/^(MemAvailable|SUnreclaim):/ {print $1, $2}' /proc/meminfo; "
           "df -k / | awk 'NR==2 {print \"disco_livre_kb\", $4}'")
    r = remote.run(cmd, timeout=60)
    estado: dict = {}
    for linha in r.out.splitlines():
        partes = linha.replace(":", "").split()
        if len(partes) == 2 and partes[1].isdigit():
            estado[partes[0]] = int(partes[1])
    for k in ("MemAvailable", "SUnreclaim", "disco_livre_kb"):
        if k in estado:
            estado[k.replace("_kb", "") + "_mb"] = round(estado.pop(k) / 1024)
    return estado


LIMITE_LINHAS_LOG = 2000
RE_NIVEL = re.compile(r" (ERROR|WARNING|CRITICAL) ")
RE_SERVICO = re.compile(r"\s(devstack@[\w.-]+)\[\d+\]:")


def resumir_avisos(texto: str, limite: int = LIMITE_LINHAS_LOG) -> dict:
    """Conta erros, avisos e exceções em linhas de log já filtradas."""
    res: dict = {"erros": 0, "avisos": 0, "tracebacks": 0, "por_servico": {},
                 "truncado": False}
    n = 0
    for linha in texto.splitlines():
        if not linha.strip():
            continue
        n += 1
        m = RE_NIVEL.search(linha)
        tb = "Traceback" in linha
        res["tracebacks"] += tb
        if not m:
            continue
        tipo = "avisos" if m.group(1) == "WARNING" else "erros"
        res[tipo] += 1
        s = RE_SERVICO.search(linha)
        c = res["por_servico"].setdefault(s.group(1) if s else "?", {"erros": 0, "avisos": 0})
        c[tipo] += 1
    res["truncado"] = n >= limite
    return res


def _utc(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC")


def contar_avisos_log(remote, janelas, servicos: list[str], timeout_s: int = 30) -> dict:
    """Conta os avisos e os erros dos serviços do módulo em cada janela."""
    unid = " ".join(f"-u {shlex.quote(s)}" for s in servicos)
    out = {}
    for j in janelas:
        cmd = (f"timeout {timeout_s} sudo -n journalctl {unid} "
               f"--since {shlex.quote(_utc(j.inicio))} --until {shlex.quote(_utc(j.fim))} "
               "-o short-iso --no-pager 2>/dev/null "
               "| grep -E ' (ERROR|WARNING|CRITICAL) |Traceback' "
               f"| head -n {LIMITE_LINHAS_LOG}")
        r = remote.run(cmd, timeout=timeout_s + 30)
        res = resumir_avisos(r.out)
        res["rc"] = r.rc if hasattr(r, "rc") else None
        out[j.rotulo] = res
    return out


def amostrar_avisos(run_id: str, a_cada: int) -> bool:
    """Escolhe cerca de uma rodada a cada `a_cada`, pelo identificador dela."""
    if a_cada <= 0:
        return False
    return int(run_id, 16) % a_cada == 0


def verificar_memoria(cfg: Config, estado: dict) -> tuple[bool, str]:
    """Interrompe a execução se a memória livre da máquina alvo estiver baixa."""
    livre = estado.get("MemAvailable_mb")
    if livre is None:
        return True, "memoria nao medida"
    if livre / 1024 < cfg.memoria_livre_min_gb:
        return False, (f"memoria livre {livre / 1024:.1f} GB abaixo do minimo "
                       f"{cfg.memoria_livre_min_gb} GB (memoria do kernel presa: "
                       f"{estado.get('SUnreclaim_mb', '?')} MB)")
    return True, f"{livre / 1024:.1f} GB livres"


def verificar_disco(cfg: Config, remote) -> tuple[bool, str]:
    """Interrompe a execução se o disco da máquina alvo estiver cheio."""
    try:
        livre = remote.disco_livre_gb("/")
    except Exception as e:
        return True, f"nao foi possivel medir o disco: {e}"
    if livre < cfg.disco_livre_min_gb:
        return False, (f"disco livre {livre:.1f} GB abaixo do minimo "
                       f"{cfg.disco_livre_min_gb} GB")
    return True, f"{livre:.1f} GB livres"
