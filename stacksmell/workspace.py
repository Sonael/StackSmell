"""Cópia local dos repositórios do OpenStack, no mesmo commit da máquina alvo."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .log import get

log = get("stacksmell.workspace")


class WorkspaceError(RuntimeError):
    pass


@dataclass
class Resultado:
    rc: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


class Workspace:
    """Clone local de um módulo do OpenStack."""

    def __init__(self, raiz: Path, modulo: str, repo_url: str):
        self.modulo = modulo
        self.repo_url = repo_url
        self.path = Path(raiz) / modulo

    def _git(self, *args: str, entrada: str | None = None,
             timeout: int = 600) -> Resultado:
        cmd = ["git", "-C", str(self.path), *args]
        log.debug("git %s", " ".join(args)[:300])
        p = subprocess.run(
            cmd, input=entrada, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout)
        return Resultado(p.returncode, p.stdout, p.stderr)

    def git(self, *args: str, check: bool = True, **kw) -> Resultado:
        r = self._git(*args, **kw)
        if check and not r.ok:
            raise WorkspaceError(
                f"git {' '.join(args)} falhou (rc={r.rc}):\n{r.err.strip()[:2000]}")
        return r

    def preparar(self, commit: str | None = None) -> None:
        """Garante o clone e, se dado, fixa o commit."""
        if not (self.path / ".git").exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            log.info("clonando %s em %s (pode demorar)", self.repo_url, self.path)
            p = subprocess.run(
                ["git", "clone", self.repo_url, str(self.path)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=3600)
            if p.returncode != 0:
                raise WorkspaceError(
                    f"falha ao clonar {self.repo_url}:\n{p.stderr.strip()[:2000]}")

        if commit:
            atual = self.head()
            if atual != commit:
                log.info("fixando %s em %s", self.modulo, commit[:12])
                self.git("fetch", "--all", "--quiet")
                self.git("checkout", "--force", commit)
        self.restaurar()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").out.strip()

    def limpo(self) -> tuple[bool, str]:
        sujo = self.git("status", "--porcelain").out.strip()
        return (not sujo), sujo

    def restaurar(self) -> None:
        self.git("checkout", "--", ".")
        self.git("clean", "-fdq")

    def remover(self) -> None:
        if self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)

    def aplicar(self, diff: str, *, so_verificar: bool = False) -> Resultado:
        args = ["apply", "--whitespace=nowarn"]
        if so_verificar:
            args.append("--check")
        args.append("-")
        return self._git(*args, entrada=diff)

    def diff_stat(self) -> str:
        return self.git("diff", "--stat").out

    def arquivos_alterados(self) -> list[str]:
        saida = self.git("diff", "--name-only").out.strip()
        return [l.strip() for l in saida.splitlines() if l.strip()]

    def linhas_alteradas(self) -> tuple[int, int]:
        """Linhas adicionadas e removidas, somando todos os arquivos."""
        saida = self.git("diff", "--numstat").out.strip()
        add = rem = 0
        for linha in saida.splitlines():
            partes = linha.split("\t")
            if len(partes) >= 2:
                if partes[0].isdigit():
                    add += int(partes[0])
                if partes[1].isdigit():
                    rem += int(partes[1])
        return add, rem

    def ler(self, relativo: str) -> str:
        p = self.path / relativo
        if not p.exists():
            raise WorkspaceError(f"arquivo nao existe em {self.modulo}: {relativo}")
        return p.read_text(encoding="utf-8", errors="replace")

    def existe(self, relativo: str) -> bool:
        return (self.path / relativo).exists()

    def caminho(self, relativo: str) -> Path:
        return self.path / relativo

    def buscar(self, padrao: str, subdir: str = "") -> list[str]:
        base = self.path / subdir if subdir else self.path
        return sorted(
            str(p.relative_to(self.path)).replace("\\", "/")
            for p in base.rglob(padrao)
            if ".git" not in p.parts)


class WorkspaceManager:
    """Um clone por módulo, criado quando é pedido."""

    def __init__(self, raiz: Path, modulos: dict):
        self.raiz = Path(raiz)
        self.modulos = modulos
        self._cache: dict[str, Workspace] = {}

    def get(self, modulo: str, commit: str | None = None) -> Workspace:
        if modulo not in self._cache:
            mc = self.modulos[modulo]
            ws = Workspace(self.raiz, modulo, mc.repo_url)
            ws.preparar(commit)
            self._cache[modulo] = ws
        elif commit and self._cache[modulo].head() != commit:
            self._cache[modulo].preparar(commit)
        return self._cache[modulo]
