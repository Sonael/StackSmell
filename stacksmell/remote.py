"""Acesso à máquina alvo por SSH: comandos, arquivos, git e serviços."""

from __future__ import annotations

import io
import shlex
import socket
import stat
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterable, Iterator

import paramiko

from .config import Config, SSHConfig
from .log import get

log = get("stacksmell.remote")


class RemoteError(RuntimeError):
    pass


@dataclass
class Resultado:
    rc: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.rc == 0

    def raise_for_status(self, cmd: str) -> "Resultado":
        if not self.ok:
            raise RemoteError(
                f"comando falhou (rc={self.rc}): {cmd}\n"
                f"stdout: {self.out.strip()[:2000]}\n"
                f"stderr: {self.err.strip()[:2000]}")
        return self


class Remote:
    """Conexão SSH reutilizada. Pode ser usada com `with`."""

    def __init__(self, ssh_cfg: SSHConfig, timeout_padrao: int = 120):
        ssh_cfg.validar()
        self.cfg = ssh_cfg
        self.timeout_padrao = timeout_padrao
        self._client: paramiko.SSHClient | None = None
        self._sftp: paramiko.SFTPClient | None = None

    def conectar(self) -> "Remote":
        if self._client is not None:
            return self
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs: dict = dict(
            hostname=self.cfg.host,
            port=self.cfg.port,
            username=self.cfg.user,
            timeout=20,
            banner_timeout=30,
            auth_timeout=30,
        )
        if self.cfg.key:
            kwargs["key_filename"] = self.cfg.key
        if self.cfg.password:
            kwargs["password"] = self.cfg.password
        log.debug("conectando em %s@%s:%s", self.cfg.user, self.cfg.host, self.cfg.port)
        cli.connect(**kwargs)
        self._client = cli
        return self

    def fechar(self) -> None:
        if self._sftp is not None:
            try:
                self._sftp.close()
            finally:
                self._sftp = None
        if self._client is not None:
            try:
                self._client.close()
            finally:
                self._client = None

    def __enter__(self) -> "Remote":
        return self.conectar()

    def __exit__(self, *exc) -> None:
        self.fechar()

    @property
    def client(self) -> paramiko.SSHClient:
        if self._client is None:
            self.conectar()
        assert self._client is not None
        return self._client

    @property
    def sftp(self) -> paramiko.SFTPClient:
        if self._sftp is None:
            self._sftp = self.client.open_sftp()
        return self._sftp

    def run(self, cmd: str, *, timeout: int | None = None,
            env: dict[str, str] | None = None, check: bool = False,
            cwd: str | None = None) -> Resultado:
        """Executa um comando. As variáveis de `env` entram antes do comando."""
        prefixo = ""
        if env:
            prefixo = " ".join(f"{k}={shlex.quote(str(v))}"
                               for k, v in env.items()) + " "
        completo = f"cd {shlex.quote(cwd)} && {prefixo}{cmd}" if cwd else prefixo + cmd

        log.debug("run: %s", completo[:400])
        _, stdout, stderr = self.client.exec_command(
            completo, timeout=timeout or self.timeout_padrao)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        res = Resultado(rc, out, err)
        return res.raise_for_status(completo) if check else res

    def sudo(self, cmd: str, **kw) -> Resultado:
        return self.run(f"sudo -n {cmd}", **kw)

    def existe(self, caminho: str) -> bool:
        try:
            self.sftp.stat(caminho)
            return True
        except IOError:
            return False

    def ler_texto(self, caminho: str) -> str:
        with self.sftp.open(caminho, "r") as f:
            return f.read().decode("utf-8", "replace")

    def escrever_texto(self, caminho: str, conteudo: str) -> None:
        with self.sftp.open(caminho, "w") as f:
            f.write(conteudo.encode("utf-8"))

    def enviar(self, local: str, remoto: str) -> None:
        self.sftp.put(str(local), remoto)

    def baixar(self, remoto: str, local: str) -> None:
        self.sftp.get(remoto, str(local))

    def listar(self, diretorio: str) -> list[str]:
        try:
            return sorted(self.sftp.listdir(diretorio))
        except IOError:
            return []

    def git(self, repo: str, args: str, **kw) -> Resultado:
        return self.run(f"git -C {shlex.quote(repo)} {args}", **kw)

    def git_head(self, repo: str) -> str:
        return self.git(repo, "rev-parse HEAD", check=True).out.strip()

    def git_limpo(self, repo: str) -> tuple[bool, str]:
        """Diz se o repositório está sem alterações."""
        r = self.git(repo, "status --porcelain", check=True)
        sujo = r.out.strip()
        return (not sujo), sujo

    def git_restaurar(self, repo: str) -> None:
        """Volta o repositório ao estado do último commit."""
        self.git(repo, "checkout -- .", check=True)
        self.git(repo, "clean -fd", check=True)

    def git_aplicar(self, repo: str, diff: str, *, so_verificar: bool = False) -> Resultado:
        """Aplica um diff unificado no repositório."""
        flag = "--check " if so_verificar else ""
        cmd = f"git -C {shlex.quote(repo)} apply {flag}--whitespace=nowarn -"
        _, stdout, stderr = self.client.exec_command(cmd, timeout=120)
        stdout.channel.sendall(diff.encode("utf-8"))
        stdout.channel.shutdown_write()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        return Resultado(rc, out, err)

    def systemctl_restart(self, servicos: Iterable[str]) -> None:
        for s in servicos:
            log.info("reiniciando %s", s)
            self.sudo(f"systemctl restart {shlex.quote(s)}", timeout=180, check=True)

    def systemctl_ativo(self, servico: str) -> bool:
        r = self.run(f"systemctl is-active {shlex.quote(servico)}")
        return r.out.strip() == "active"

    def esperar_servicos(self, servicos: Iterable[str], timeout: int = 120) -> tuple[bool, str]:
        """Espera todos os serviços ficarem ativos."""
        limite = time.time() + timeout
        servicos = list(servicos)
        while time.time() < limite:
            inativos = [s for s in servicos if not self.systemctl_ativo(s)]
            if not inativos:
                return True, ""
            time.sleep(2)
        return False, f"servicos nao ativos apos {timeout}s: {', '.join(inativos)}"

    def limpar_pycache(self, repo: str) -> None:
        """Remove os arquivos de bytecode do repositório."""
        self.run(
            f"find {shlex.quote(repo)} -name __pycache__ -type d "
            f"-exec rm -rf {{}} + 2>/dev/null || true")

    def disco_livre_gb(self, caminho: str = "/") -> float:
        r = self.run(f"df -BG --output=avail {shlex.quote(caminho)} | tail -1", check=True)
        return float(r.out.strip().rstrip("G"))

    def porta_aberta(self, porta: int, timeout: float = 3.0) -> bool:
        s = socket.socket()
        s.settimeout(timeout)
        try:
            s.connect((self.cfg.host, porta))
            return True
        except OSError:
            return False
        finally:
            s.close()

    def uptime_servico(self, servico: str) -> str:
        r = self.run(
            f"systemctl show {shlex.quote(servico)} "
            f"--property=ActiveEnterTimestamp --value")
        return r.out.strip()


@contextmanager
def conectar(cfg: Config) -> Iterator[Remote]:
    """Abre a conexão com a máquina alvo: `with conectar(cfg) as r`."""
    r = Remote(cfg.ssh, timeout_padrao=cfg.timeout_servico_s)
    try:
        yield r.conectar()
    finally:
        r.fechar()
