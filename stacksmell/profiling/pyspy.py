"""Caracterização por amostragem com o py-spy.

O py-spy observa os processos do serviço e grava as pilhas de chamadas. As funções são ordenadas
pelo tempo em que aparecem nas amostras.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..config import Config, ModuloConfig
from ..log import get
from ..models import Target
from ..remote import Remote

log = get("stacksmell.profiling")

RE_FRAME = re.compile(r"^(?P<func>.+?)\s+\((?P<arquivo>[^:]+):(?P<linha>\d+)\)$")


@dataclass
class Amostragem:
    modulo: str
    total_amostras: int
    inclusivo: Counter
    proprio: Counter
    linhas: dict[tuple[str, str], int]


def pids_de(remote: Remote, padroes: list[str]) -> dict[str, list[int]]:
    """Identificadores dos processos cuja linha de comando casa com os padrões."""
    saida: dict[str, list[int]] = {}
    for padrao in padroes:
        r = remote.run(f"pgrep -f {padrao!r} || true")
        pids = [int(l) for l in r.out.split() if l.strip().isdigit()]
        if pids:
            saida[padrao] = pids
        else:
            log.warning("nenhum processo casou com '%s'", padrao)
    return saida


def gravar(remote: Remote, pid: int, duracao: int, *,
           taxa: int = 100, destino_remoto: str = "/tmp") -> str:
    """Roda o py-spy em um processo e devolve as pilhas gravadas."""
    arquivo = f"{destino_remoto}/pyspy_{pid}.txt"
    cmd = (f"sudo -n py-spy record --pid {pid} --duration {duracao} "
           f"--rate {taxa} --format raw --nonblocking --output {arquivo}")
    log.info("py-spy: pid=%s por %ss", pid, duracao)
    r = remote.run(cmd, timeout=duracao + 120)
    if not r.ok:
        log.error("py-spy falhou no pid %s: %s", pid, r.err.strip()[:400])
        return ""
    try:
        conteudo = remote.ler_texto(arquivo)
    finally:
        remote.run(f"sudo -n rm -f {arquivo} || true")
    return conteudo


def _frame(texto: str) -> tuple[str, str, int] | None:
    m = RE_FRAME.match(texto.strip())
    if not m:
        return None
    return m.group("func"), m.group("arquivo"), int(m.group("linha"))


def _relativo(caminho: str, repo_remoto: str) -> str | None:
    """Converte o caminho do arquivo na máquina alvo no caminho dentro do repositório."""
    raiz = repo_remoto.rstrip("/") + "/"
    if not caminho.startswith(raiz):
        return None
    return caminho[len(raiz):]


def analisar(bruto: str, modulo: str, repo_remoto: str) -> Amostragem:
    inclusivo: Counter = Counter()
    proprio: Counter = Counter()
    linhas: dict[tuple[str, str], int] = {}
    total = 0

    for linha in bruto.splitlines():
        linha = linha.strip()
        if not linha:
            continue
        partes = linha.rsplit(" ", 1)
        if len(partes) != 2 or not partes[1].isdigit():
            continue
        pilha, n = partes[0], int(partes[1])
        total += n

        quadros = []
        for texto in pilha.split(";"):
            f = _frame(texto)
            if f is None:
                continue
            func, arq, num = f
            rel = _relativo(arq, repo_remoto)
            if rel is None:
                continue
            quadros.append((rel, func, num))

        vistos = set()
        for rel, func, num in quadros:
            chave = (rel, func)
            linhas.setdefault(chave, num)
            if chave not in vistos:
                inclusivo[chave] += n
                vistos.add(chave)
        if quadros:
            rel, func, _ = quadros[-1]
            proprio[(rel, func)] += n

    return Amostragem(modulo=modulo, total_amostras=total,
                      inclusivo=inclusivo, proprio=proprio, linhas=linhas)


def ranking(amostra: Amostragem, *, minimo_pct: float = 0.5,
            limite: int = 60) -> list[Target]:
    if amostra.total_amostras == 0:
        return []
    alvos: list[Target] = []
    for (arquivo, funcao), n in amostra.inclusivo.most_common():
        pct = 100.0 * n / amostra.total_amostras
        if pct < minimo_pct:
            continue
        alvos.append(Target(
            modulo=amostra.modulo, arquivo=arquivo, funcao=funcao,
            pct_tempo=round(pct, 2), localizacao="quente",
            linha=amostra.linhas.get((arquivo, funcao))))
        if len(alvos) >= limite:
            break
    return alvos


def _instrucoes(no) -> int:
    """Número de instruções do corpo da função."""
    import ast
    return sum(1 for filho in no.body
               for f in ast.walk(filho) if isinstance(f, ast.stmt))


def faixa_de_tamanho(ws, alvos: list[Target]) -> tuple[int, int]:
    """Faixa de tamanho, em instruções, das funções mais executadas."""
    import ast
    tamanhos: list[int] = []
    for alvo in alvos[:30]:
        try:
            arvore = ast.parse(ws.ler(alvo.arquivo))
        except Exception:
            continue
        for no in ast.walk(arvore):
            if (isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and no.name == alvo.funcao):
                tamanhos.append(_instrucoes(no))
                break
    if not tamanhos:
        return (4, 200)
    tamanhos.sort()
    meio = len(tamanhos) // 2
    mediana = tamanhos[meio]
    return (max(4, int(mediana * 0.5)), max(8, int(mediana * 2.0)))


def caminho_frio(ws, amostra: Amostragem, modulo: str, pacote: str, *,
                 quantos: int = 20,
                 faixa: tuple[int, int] | None = None) -> list[Target]:
    """Funções do módulo que não apareceram em nenhuma amostra."""
    import ast

    if amostra.total_amostras == 0:
        log.warning("caminho frio pedido sem amostragem: TODA funcao pareceria "
                    "fria. Rode o profiling antes.")
        return []

    executadas = {(a, f) for (a, f) in amostra.inclusivo}
    minimo, maximo = faixa or (4, 200)
    frios: list[Target] = []

    for rel in ws.buscar("*.py", subdir=pacote):
        if "/tests/" in rel or rel.endswith("__init__.py"):
            continue
        try:
            arvore = ast.parse(ws.ler(rel))
        except Exception:
            continue
        for no in ast.walk(arvore):
            if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if no.name.startswith("__"):
                continue
            if (rel, no.name) in executadas:
                continue
            if not (minimo <= _instrucoes(no) <= maximo):
                continue
            frios.append(Target(modulo=modulo, arquivo=rel, funcao=no.name,
                                pct_tempo=0.0, localizacao="frio",
                                linha=no.lineno))
            if len(frios) >= quantos:
                return frios
    return frios


def caracterizar(cfg: Config, remote: Remote, modulo: str, duracao: int,
                 ws=None) -> tuple[list[Target], Path]:
    """Roda o py-spy e grava a lista das funções executadas e das não executadas."""
    mod: ModuloConfig = cfg.modulo(modulo)
    mapa = pids_de(remote, mod.profile_processos)
    if not mapa:
        raise RuntimeError(
            f"nenhum processo de {modulo} encontrado na VM. "
            "Os servicos estao rodando?")

    bruto_total: list[str] = []
    for padrao, pids in mapa.items():
        for pid in pids[:2]:
            bruto_total.append(gravar(remote, pid, duracao))

    amostra = analisar("\n".join(bruto_total), modulo, mod.repo_remoto)
    log.info("%s: %d amostras, %d funcoes distintas",
             modulo, amostra.total_amostras, len(amostra.inclusivo))

    quentes = ranking(amostra)
    frios: list[Target] = []
    faixa = None

    if ws is not None and quentes:
        faixa = faixa_de_tamanho(ws, quentes)
        frios = caminho_frio(ws, amostra, modulo, mod.pacote, faixa=faixa)
        log.info("%s: %d alvo(s) frio(s), tamanho entre %d e %d instrucoes",
                 modulo, len(frios), *faixa)
    elif ws is None:
        log.warning("sem workspace: o grupo de caminho frio nao foi montado "
                    "e a bateria quente_vs_frio ficara sem alvo")

    alvos = quentes + frios
    destino = cfg.dir_profiles / f"hot_path_{modulo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(
        {"modulo": modulo,
         "total_amostras": amostra.total_amostras,
         "duracao_s": duracao,
         "quentes": len(quentes),
         "frios": len(frios),
         "faixa_instrucoes": list(faixa) if faixa else None,
         "alvos": [a.to_dict() for a in alvos]},
        ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("ranking salvo em %s (%d quente(s), %d frio(s))",
             destino, len(quentes), len(frios))
    return alvos, destino


def carregar_alvos(cfg: Config, modulo: str) -> list[Target]:
    """Lê as funções candidatas gravadas para o módulo."""
    caminho = cfg.dir_profiles / f"hot_path_{modulo}.json"
    if not caminho.exists():
        raise FileNotFoundError(
            f"ranking de {modulo} nao encontrado em {caminho}. "
            "Rode scripts/01_characterize.py antes.")
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    return [Target.from_dict(a) for a in dados["alvos"]]
