"""Leitura do .env e do config/experiment.yaml.

    from stacksmell.config import carregar
    cfg = carregar()
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class SSHConfig:
    """Acesso por SSH à máquina alvo."""
    host: str
    port: int
    user: str
    key: str | None
    password: str | None

    def validar(self) -> None:
        if not self.host:
            raise ValueError("SB_SSH_HOST nao definido no .env")
        if not (self.key or self.password):
            raise ValueError("defina SB_SSH_KEY ou SB_SSH_PASSWORD no .env")


@dataclass(frozen=True)
class OpenStackConfig:
    """Credenciais do OpenStack."""
    auth_url: str
    username: str
    password: str
    project_name: str
    user_domain_id: str
    project_domain_id: str
    region_name: str

    def as_env(self) -> dict[str, str]:
        """Variáveis de ambiente para o Rally e o cliente do OpenStack."""
        return {
            "OS_AUTH_URL": self.auth_url,
            "OS_USERNAME": self.username,
            "OS_PASSWORD": self.password,
            "OS_PROJECT_NAME": self.project_name,
            "OS_USER_DOMAIN_ID": self.user_domain_id,
            "OS_PROJECT_DOMAIN_ID": self.project_domain_id,
            "OS_REGION_NAME": self.region_name,
            "OS_IDENTITY_API_VERSION": "3",
            "OS_INTERFACE": "public",
        }


@dataclass(frozen=True)
class LLMConfig:
    """Chave e modelos do gerador e do juiz."""
    api_key: str
    modelo: str
    modelo_juiz: str

    def validar(self) -> None:
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY nao definido. Gere uma chave gratuita em "
                "https://aistudio.google.com/apikey")


@dataclass(frozen=True)
class ModuloConfig:
    """Um serviço do OpenStack avaliado: repositório, serviços, processos e cargas."""
    nome: str
    repo_remoto: str
    repo_url: str
    pacote: str
    testes: str
    servicos: list[str]
    grupos_processo: list[str]
    profile_processos: list[str]
    smoke: str
    cenarios_rally: dict[str, str]
    areas_quentes: list[str] = field(default_factory=list)
    areas_frias: list[str] = field(default_factory=list)
    cargas: dict[str, "CargaConfig"] = field(default_factory=dict)
    cenario_escrita: str | None = None
    funcao_principal: str | None = None


@dataclass(frozen=True)
class CargaConfig:
    """Um nível de carga: taxa e concorrência da leitura e da criação."""
    nome: str
    rps: float
    concorrencia: int
    rps_escrita: float | None = None
    concorrencia_escrita: int | None = None


def _cargas(bruto: dict) -> dict[str, CargaConfig]:
    return {nome: CargaConfig(
                nome=nome, rps=float(c["rps"]),
                concorrencia=int(c.get("concorrencia", c["rps"]) or 1),
                rps_escrita=(float(c["rps_escrita"])
                             if c.get("rps_escrita") else None),
                concorrencia_escrita=(int(c["concorrencia_escrita"])
                                      if c.get("concorrencia_escrita") else None))
            for nome, c in (bruto or {}).items()}


@dataclass(frozen=True)
class BateriaConfig:
    """Um conjunto de rodadas: módulos, smells, doses, cargas e repetições."""
    nome: str
    modulos: list[str]
    smells: list[str]
    doses: list[int]
    localizacoes: list[str]
    cargas: list[str]
    repeticoes: int
    medir_tambem: list[str] = field(default_factory=list)

    @property
    def e_controle(self) -> bool:
        return "__sem_patch__" in self.smells


@dataclass(frozen=True)
class AgenteConfig:
    """Parâmetros da geração dos patches."""
    max_tentativas: int
    temperatura: float
    ordem_portoes: list[str]
    boot_habilitado: bool
    juiz_habilitado: bool
    cobertura_min: float = 1.0
    max_variaveis_novas: int = 1


@dataclass(frozen=True)
class Config:
    """Configuração completa do experimento."""
    raiz: Path
    nome: str
    janela_s: int
    aquecimento_s: int
    verificacao_s: int
    timeout_servico_s: int
    disco_livre_min_gb: int
    memoria_livre_min_gb: float
    memoria_retomada_min_gb: float
    avisos_log_a_cada: int
    dir_dados: Path
    dir_trabalho: Path
    dir_saida: Path
    ssh: SSHConfig
    openstack: OpenStackConfig
    llm: LLMConfig
    prometheus_url: str
    python_remoto: str
    modulos: dict[str, ModuloConfig]
    cargas: dict[str, CargaConfig]
    sla: dict[str, float]
    baterias: dict[str, BateriaConfig]
    agente: AgenteConfig
    cru: dict[str, Any]
    grupos_compartilhados: dict[str, list[str]] = field(default_factory=dict)

    @property
    def dir_patches(self) -> Path:
        return self.dir_dados / "patches"

    @property
    def dir_runs(self) -> Path:
        return self.dir_dados / "runs"

    @property
    def dir_profiles(self) -> Path:
        return self.dir_dados / "profiles"

    @property
    def dir_reports(self) -> Path:
        return self.dir_dados / "reports"

    @property
    def dir_logs(self) -> Path:
        return self.dir_dados / "logs"

    def preparar_diretorios(self) -> None:
        for d in (self.dir_patches, self.dir_runs, self.dir_profiles,
                  self.dir_reports, self.dir_logs, self.dir_trabalho,
                  self.dir_saida):
            d.mkdir(parents=True, exist_ok=True)

    def modulo(self, nome: str) -> ModuloConfig:
        if nome not in self.modulos:
            raise KeyError(
                f"modulo '{nome}' nao existe em experiment.yaml "
                f"(disponiveis: {', '.join(self.modulos)})")
        return self.modulos[nome]

    def carga(self, modulo: str, nome: str) -> CargaConfig:
        """A carga do módulo com esse nome ou, se não houver, a carga global."""
        return self.modulo(modulo).cargas.get(nome) or self.cargas[nome]


def _env(nome: str, padrao: str = "") -> str:
    return os.getenv(nome, padrao).strip()


def _env_int(nome: str, padrao: int) -> int:
    v = _env(nome)
    return int(v) if v else padrao


@lru_cache(maxsize=1)
def carregar(caminho_yaml: str | None = None) -> Config:
    """Lê o .env e o experiment.yaml. O resultado fica em memória."""
    load_dotenv(RAIZ / ".env")

    yml_path = Path(caminho_yaml) if caminho_yaml else RAIZ / "config" / "experiment.yaml"
    if not yml_path.is_absolute():
        yml_path = RAIZ / yml_path
    if not yml_path.exists():
        raise FileNotFoundError(f"configuracao nao encontrada: {yml_path}")

    with yml_path.open(encoding="utf-8") as f:
        cru = yaml.safe_load(f)

    exp = cru["experimento"]
    cam = cru.get("caminhos", {})

    modulos = {
        nome: ModuloConfig(
            nome=nome,
            repo_remoto=m["repo_remoto"],
            repo_url=m["repo_url"],
            pacote=m["pacote"],
            testes=m["testes"],
            servicos=list(m["servicos"]),
            grupos_processo=list(m["grupos_processo"]),
            profile_processos=list(m.get("profile_processos", m["grupos_processo"])),
            smoke=m["smoke"],
            cenarios_rally=dict(m["cenarios_rally"]),
            areas_quentes=list(m.get("areas_quentes", [])),
            areas_frias=list(m.get("areas_frias", [])),
            cargas=_cargas(m.get("cargas")),
            funcao_principal=m.get("funcao_principal"),
            cenario_escrita=m.get("cenario_escrita"),
        )
        for nome, m in cru["modulos"].items()
    }

    cargas = _cargas(cru["cargas"])

    baterias = {
        nome: BateriaConfig(
            nome=nome,
            modulos=list(b["modulos"]),
            smells=list(b["smells"]),
            doses=[int(d) for d in b["doses"]],
            localizacoes=list(b["localizacoes"]),
            cargas=list(b["cargas"]),
            repeticoes=int(b["repeticoes"]),
            medir_tambem=list(b.get("medir_tambem", [])),
        )
        for nome, b in cru["baterias"].items()
    }

    ag = cru["agente"]
    agente = AgenteConfig(
        max_tentativas=int(ag["max_tentativas"]),
        temperatura=float(ag["temperatura"]),
        ordem_portoes=list(ag["ordem_portoes"]),
        boot_habilitado=bool(ag.get("boot_habilitado", True)),
        juiz_habilitado=bool(ag.get("juiz_habilitado", True)),
        cobertura_min=float(ag.get("cobertura_min", 1.0)),
        max_variaveis_novas=int(ag.get("max_variaveis_novas", 1)),
    )

    return Config(
        raiz=RAIZ,
        nome=exp["nome"],
        janela_s=int(exp["janela_s"]),
        aquecimento_s=int(exp["aquecimento_s"]),
        verificacao_s=int(exp["verificacao_s"]),
        timeout_servico_s=int(exp.get("timeout_servico_s", 120)),
        disco_livre_min_gb=int(exp.get("disco_livre_min_gb", 8)),
        memoria_livre_min_gb=float(exp.get("memoria_livre_min_gb", 3)),
        memoria_retomada_min_gb=float(exp.get("memoria_retomada_min_gb", 8)),
        avisos_log_a_cada=int(exp.get("avisos_log_a_cada", 0)),
        dir_dados=RAIZ / cam.get("dados", "data"),
        dir_trabalho=RAIZ / cam.get("trabalho", "work"),
        dir_saida=RAIZ / cam.get("saida", "out"),
        ssh=SSHConfig(
            host=_env("SB_SSH_HOST"),
            port=_env_int("SB_SSH_PORT", 22),
            user=_env("SB_SSH_USER", "stack"),
            key=_env("SB_SSH_KEY") or None,
            password=_env("SB_SSH_PASSWORD") or None,
        ),
        openstack=OpenStackConfig(
            auth_url=_env("OS_AUTH_URL"),
            username=_env("OS_USERNAME", "admin"),
            password=_env("OS_PASSWORD"),
            project_name=_env("OS_PROJECT_NAME", "admin"),
            user_domain_id=_env("OS_USER_DOMAIN_ID", "default"),
            project_domain_id=_env("OS_PROJECT_DOMAIN_ID", "default"),
            region_name=_env("OS_REGION_NAME", "RegionOne"),
        ),
        llm=LLMConfig(
            api_key=_env("GEMINI_API_KEY"),
            modelo=_env("SB_LLM_MODEL", "gemini-3.8-flash"),
            modelo_juiz=_env("SB_JUDGE_MODEL", "gemini-pro-latest"),
        ),
        prometheus_url=_env("SB_PROMETHEUS_URL", "http://localhost:9090"),
        python_remoto=_env("SB_PYTHON_REMOTO")
        or exp.get("python_remoto", "python3"),
        modulos=modulos,
        cargas=cargas,
        sla={k: float(v) for k, v in cru.get("sla", {}).items()},
        baterias=baterias,
        agente=agente,
        cru=cru,
        grupos_compartilhados={k: list(v) for k, v in
                               (cru.get("grupos_compartilhados") or {}).items()},
    )
