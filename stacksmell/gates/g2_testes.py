"""Portão `testes`: os testes do OpenStack continuam passando.

Os testes do módulo alterado rodam na máquina alvo com o `unittest`, no ambiente virtual do
DevStack. Quando há falha, os mesmos testes rodam sobre o código original, e só reprovam o patch as
falhas que não ocorrem nele.
"""

from __future__ import annotations

import re
import shlex

from .base import Gate, GateContext, caminho_de_teste
from ..log import get as get_log
from ..models import GateResult

log = get_log("stacksmell.gates")

RE_FALHA = re.compile(r"^(?:FAIL|ERROR):\s*(.+)$", re.M)
RE_RAN = re.compile(r"^Ran \d+ test.*$", re.M)
RE_ZERO = re.compile(r"^Ran 0 tests\b", re.M)
TIMEOUT_S = 900

_BASELINE: dict[tuple[str, str], set[str]] = {}


class GateTestes(Gate):
    """Roda os testes ligados ao arquivo alterado."""
    nome = "testes"
    remoto = True

    def run(self, ctx: GateContext) -> GateResult:
        mod = ctx.cfg.modulo(ctx.patch.modulo)
        alvos = caminho_de_teste(mod.pacote, ctx.arquivo)
        if not alvos:
            return self.ok("sem alvo de teste derivavel; portao pulado",
                           pulado=True)

        if ctx.remote is None:
            return self.ok("sem conexao com a VM; portao pulado", pulado=True)

        especifico = self._alvo_existente(
            ctx, mod.repo_remoto,
            alvos[:1] + self._espelhados_acima(mod.pacote, ctx.arquivo))
        importadores = ([] if especifico else
                        self._testes_que_importam(ctx, mod.repo_remoto,
                                                  mod.pacote, ctx.arquivo))
        if not especifico and not importadores:
            especifico = self._alvo_existente(
                ctx, mod.repo_remoto,
                self._funcionais(mod.pacote, ctx.arquivo))
        alvo = (especifico or (importadores[0] if importadores else None)
                or self._alvo_existente(ctx, mod.repo_remoto, alvos[1:]))
        if alvo is None:
            return self.ok(
                f"nenhum teste encontrado para {ctx.arquivo}; portao pulado",
                pulado=True, tentados=alvos)

        py = ctx.cfg.python_remoto
        if alvo.endswith(".py"):
            arquivos = [especifico] if especifico else importadores
            modulos_teste = " ".join(shlex.quote(a[:-3].replace("/", "."))
                                     for a in arquivos)
            cmd = f"{shlex.quote(py)} -m unittest {modulos_teste}"
        else:
            cmd = (f"{shlex.quote(py)} -m unittest discover "
                   f"-s {shlex.quote(alvo)} -p 'test_*.py'")
        log.info("portao 2: %s", cmd)

        try:
            r = ctx.remote.run(cmd, cwd=mod.repo_remoto, timeout=TIMEOUT_S)
        except Exception as e:
            self._matar_suite(ctx, cmd)
            return self.falha(
                f"a suite nao terminou em {TIMEOUT_S // 60} min "
                f"({type(e).__name__})",
                "Com o seu patch a suite de testes do OpenStack nao terminou "
                f"em {TIMEOUT_S // 60} minutos (no codigo limpo ela termina em "
                "poucos minutos). O patch provavelmente criou um laco que nao "
                "termina ou uma lentidao extrema em algum teste — isso e "
                "mudanca de comportamento. Refaca mantendo o mesmo "
                "comportamento observavel e custo limitado por ocorrencia.",
                comando=cmd)
        saida = (r.out + "\n" + r.err).strip()

        if RE_ZERO.search(saida) and especifico:
            outros = [a for a in self._testes_que_importam(
                          ctx, mod.repo_remoto, mod.pacote, ctx.arquivo)
                      if a != especifico]
            if outros:
                cmd = f"{shlex.quote(py)} -m unittest " + " ".join(
                    shlex.quote(a[:-3].replace("/", ".")) for a in outros)
                log.info("portao 2: 0 testes no espelhado; tentando %s", cmd)
                try:
                    r = ctx.remote.run(cmd, cwd=mod.repo_remoto,
                                       timeout=TIMEOUT_S)
                except Exception as e:
                    self._matar_suite(ctx, cmd)
                    return self.falha(
                        f"a suite nao terminou em {TIMEOUT_S // 60} min "
                        f"({type(e).__name__})",
                        "Com o seu patch a suite de testes nao terminou a "
                        "tempo: provavelmente um laco que nao termina ou uma "
                        "lentidao extrema. Refaca mantendo o comportamento.",
                        comando=cmd)
                saida = (r.out + "\n" + r.err).strip()
        if RE_ZERO.search(saida):
            return self.ok("a suite encontrada roda 0 testes; portao sem oraculo",
                           pulado=True, comando=cmd)

        falhas = [m.group(1).strip() for m in RE_FALHA.finditer(saida)]
        excluidos = ctx.smell.preservacao.testes_excluidos
        reais = [f for f in falhas
                 if not any(e and e in f for e in excluidos)]

        preexistentes: list[str] = []
        if reais and not r.ok:
            try:
                base = self._falhas_do_limpo(ctx, mod.repo_remoto, cmd)
            except Exception as e:
                return self.falha(
                    "nao foi possivel medir o codigo limpo",
                    f"Erro ao rodar os testes sobre o codigo limpo: {e}",
                    falhas=reais[:15])
            preexistentes = [f for f in reais if f in base]
            reais = [f for f in reais if f not in base]
            nao_carrega = [f for f in preexistentes if "_FailedTest" in f]
            if nao_carrega and not reais:
                return self.ok(
                    f"suite nao carrega nem no codigo limpo ({len(nao_carrega)} "
                    "modulo(s) de teste); portao sem oraculo",
                    pulado=True, nao_carrega=nao_carrega[:15])

        if r.ok or not reais:
            nota = ""
            if excluidos and falhas:
                nota = (f" | {len(falhas)} falha(s) tolerada(s) por "
                        f"preservacao={ctx.smell.preservacao.escopo}")
            if preexistentes:
                nota += (f" | {len(preexistentes)} falha(s) pre-existente(s) "
                         "no codigo limpo, tolerada(s)")
            return self.ok(f"{self._resumo(saida)}{nota}", excluidos=excluidos,
                           preexistentes=preexistentes[:15])

        return self.falha(
            f"{len(reais)} teste(s) quebrado(s)",
            "O codigo com o smell NAO passou nos testes do OpenStack. Isso "
            "significa que voce alterou o comportamento, e nao apenas a forma "
            "do codigo.\n\n"
            "Testes que quebraram:\n"
            + ("\n".join(f"  - {f}" for f in reais[:15]) or "  (ver saida abaixo)")
            + "\n\nSaida do unittest (final):\n"
            + self._cauda(saida, 2500)
            + "\n\nRefaca o patch preservando exatamente o comportamento "
              "observavel: mesmas entradas, mesmas saidas, mesmos efeitos "
              "colaterais.",
            falhas=reais[:15], rc=r.rc)

    @staticmethod
    def _falhas_do_limpo(ctx: GateContext, repo: str, cmd: str) -> set[str]:
        """Falhas dos mesmos testes sobre o código original."""
        chave = (repo, cmd)
        if chave not in _BASELINE:
            log.info("portao 2: houve falha; medindo a mesma suite no codigo limpo")
            ctx.remote.git_restaurar(repo)
            ctx.remote.limpar_pycache(repo)
            try:
                r = ctx.remote.run(cmd, cwd=repo, timeout=TIMEOUT_S)
            finally:
                ap = ctx.remote.git_aplicar(repo, ctx.diff)
                ctx.remote.limpar_pycache(repo)
                if not ap.ok:
                    raise RuntimeError(
                        f"falha ao reaplicar o patch: {ap.err.strip()[:300]}")
            saida = r.out + "\n" + r.err
            _BASELINE[chave] = {m.group(1).strip()
                                for m in RE_FALHA.finditer(saida)}
        return _BASELINE[chave]

    @staticmethod
    def _matar_suite(ctx: GateContext, cmd: str) -> None:
        """Encerra os testes que continuaram rodando depois do tempo limite."""
        alvo = cmd.split(" -m unittest ", 1)[-1][:120]
        try:
            ctx.remote.run(f"pkill -f {shlex.quote('[u]nittest ' + alvo)}",
                           timeout=30)
        except Exception as e:
            log.warning("nao consegui encerrar a suite pendurada: %s", e)

    @staticmethod
    def _espelhados_acima(pacote: str, arquivo: str) -> list[str]:
        """Arquivos de teste com o mesmo nome nos diretórios acima do espelho do arquivo."""
        partes = arquivo.replace("\\", "/").split("/")
        if len(partes) < 3 or partes[0] != pacote:
            return []
        base, dirs = partes[-1], partes[1:-1]
        return ["/".join([pacote, "tests", "unit", *dirs[:i], f"test_{base}"])
                for i in range(len(dirs) - 1, -1, -1)]

    @staticmethod
    def _funcionais(pacote: str, arquivo: str) -> list[str]:
        """Arquivos de teste funcional correspondentes ao arquivo."""
        partes = arquivo.replace("\\", "/").split("/")
        if len(partes) < 2 or partes[0] != pacote:
            return []
        base, dirs = partes[-1], partes[1:-1]
        raiz = [pacote, "tests", "functional"]
        cand = ["/".join(raiz + dirs + [f"test_{base}"])]
        if dirs:
            cand.append("/".join(raiz + dirs[:-1] + [f"test_{dirs[-1]}.py"]))
        return cand

    @staticmethod
    def _testes_que_importam(ctx: GateContext, repo: str, pacote: str,
                             arquivo: str, maximo: int = 3) -> list[str]:
        """Arquivos de teste unitário que importam o módulo alterado."""
        pontos = arquivo[:-3].replace("/", ".")
        if "." not in pontos:
            return []
        pai, nome = pontos.rsplit(".", 1)
        padrao = (rf"{re.escape(pontos)}\b|from {re.escape(pai)} import "
                  rf"(\(|.*\b{re.escape(nome)}\b)")
        if "." in pai:
            avo, nome_pai = pai.rsplit(".", 1)
            padrao += (rf"|from {re.escape(avo)} import .*\b{re.escape(nome_pai)}\b"
                       rf"|import {re.escape(pai)}\b")
        r = ctx.remote.run(
            f"grep -rlE {shlex.quote(padrao)} {shlex.quote(pacote)}/tests/unit "
            f"--include='test_*.py' | sort | head -{maximo}", cwd=repo)
        return [l.strip() for l in r.out.splitlines() if l.strip()]

    @staticmethod
    def _alvo_existente(ctx: GateContext, repo: str,
                        alvos: list[str]) -> str | None:
        for a in alvos:
            if ctx.remote.existe(f"{repo}/{a}"):
                return a
        return None

    @staticmethod
    def _resumo(saida: str) -> str:
        m = RE_RAN.search(saida)
        return m.group(0).strip() if m else "testes passaram"

    @staticmethod
    def _cauda(texto: str, n: int) -> str:
        return texto[-n:] if len(texto) > n else texto
