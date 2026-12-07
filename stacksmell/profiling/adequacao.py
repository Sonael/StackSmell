"""Pré-condição entre um smell e a função que vai recebê-lo.

Antes de chamar o modelo, verifica na árvore sintática se o smell cabe na função. Por exemplo, o
log excessivo exige um logger no módulo.
"""

from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass
from typing import Callable

from ..detectors.base import encontrar_funcao, nome_chamada, profundidade_atributo
from ..detectors.proprios import Naming, NPlusOne, loggers_do_modulo
from ..log import get
from ..models import Target

log = get("stacksmell.adequacao")

NoFuncao = ast.FunctionDef | ast.AsyncFunctionDef
_NAMING = Naming()


@dataclass(frozen=True)
class Avaliacao:
    """Resultado da pré-condição: se a função serve e o motivo quando não serve."""
    adequado: bool
    motivo: str = ""


def _instrucoes(no: NoFuncao) -> int:
    """Número de instruções do corpo da função."""
    return sum(1 for filho in no.body
               for f in ast.walk(filho) if isinstance(f, ast.stmt))


def _atribuicoes_locais(no: NoFuncao) -> int:
    nomes = {f.id for f in ast.walk(no)
             if isinstance(f, ast.Name) and isinstance(f.ctx, ast.Store)}
    parametros = {a.arg for a in
                  (no.args.posonlyargs + no.args.args + no.args.kwonlyargs)}
    return len(nomes - parametros)


def _renomeaveis(no: NoFuncao) -> int:
    """Variáveis locais cujo nome ainda não é opaco."""
    nomes = {f.id for f in ast.walk(no)
             if isinstance(f, ast.Name) and isinstance(f.ctx, ast.Store)}
    parametros = {a.arg for a in
                  (no.args.posonlyargs + no.args.args + no.args.kwonlyargs)}
    return sum(1 for n in nomes - parametros if not _NAMING._opaco(n))


def _chamadas_self(no: NoFuncao) -> int:
    return sum(1 for f in ast.walk(no)
               if isinstance(f, ast.Call)
               and nome_chamada(f).startswith(("self.", "cls.")))


def _colaboradores(no: NoFuncao) -> int:
    """Objetos, fora `self` e `cls`, dos quais a função lê atributos."""
    raizes: set[str] = set()
    for f in ast.walk(no):
        if not isinstance(f, ast.Attribute):
            continue
        if profundidade_atributo(f) < 2:
            continue
        base: ast.AST = f
        while isinstance(base, (ast.Attribute, ast.Call, ast.Subscript)):
            base = base.func if isinstance(base, ast.Call) else base.value
        if isinstance(base, ast.Name) and base.id not in ("self", "cls", "mcs"):
            raizes.add(base.id)
    return len(raizes)


def _chamadas_de_dados(no: NoFuncao) -> int:
    n = 0
    for f in ast.walk(no):
        if not isinstance(f, ast.Call):
            continue
        nome = nome_chamada(f)
        if not nome:
            continue
        if (NPlusOne.PADRAO_ACESSO.search(nome)
                or any(nome.startswith(p) for p in NPlusOne.PREFIXOS)):
            n += 1
    return n


Regra = Callable[[NoFuncao, int], Avaliacao]


def _ok() -> Avaliacao:
    return Avaliacao(True)


def _nao(motivo: str) -> Avaliacao:
    return Avaliacao(False, motivo)


def _corpo_minimo(no: NoFuncao, dose: int) -> Avaliacao:
    n = _instrucoes(no)
    return _ok() if n >= 2 else _nao(f"corpo com apenas {n} instrucao(oes)")


REGRAS: dict[str, Regra] = {
    "nested_conditionals": _corpo_minimo,
    "blocking_io": _corpo_minimo,
    "dead_code": lambda no, dose: _ok(),

    "duplicated_code": lambda no, dose: (
        _ok() if _atribuicoes_locais(no) >= 1
        else _nao("nenhuma atribuicao local para duplicar sem efeito colateral")),

    "long_method": lambda no, dose: (
        _ok() if _chamadas_self(no) >= 1
        else _nao("nao chama nenhum metodo da propria classe para inlinar")),

    "feature_envy": lambda no, dose: (
        _ok() if _colaboradores(no) >= 1
        else _nao("nenhum colaborador fora de self no escopo")),

    "poor_naming": lambda no, dose: (
        _ok() if _renomeaveis(no) >= dose
        else _nao(f"apenas {_renomeaveis(no)} variavel(is) local(is) com nome "
                  f"ainda nao opaco para renomear, dose pede {dose}")),

    "n_plus_one_query": lambda no, dose: (
        _ok() if _chamadas_de_dados(no) >= 1
        else _nao("nenhuma chamada de consulta a dados na funcao")),

    "excessive_logging": _corpo_minimo,
    "commented_out_code": _corpo_minimo,
    "import_inside_function": _corpo_minimo,
    "excessive_dynamic_allocation": _corpo_minimo,
    "unnecessary_processing": _corpo_minimo,
}


def _logger_no_modulo(arvore: ast.Module) -> Avaliacao:
    definidos = {n.id for no in arvore.body if isinstance(no, ast.Assign)
                 for n in no.targets if isinstance(n, ast.Name)}
    loggers = loggers_do_modulo(arvore) & definidos
    return (_ok() if loggers
            else _nao("o modulo nao define um logger (LOG = ...getLogger)"))


REGRAS_MODULO: dict[str, Callable[[ast.Module], Avaliacao]] = {
    "excessive_logging": _logger_no_modulo,
}


def _parse_trecho(fonte: str) -> ast.Module:
    """Analisa o trecho de uma função, com ou sem o recuo da classe."""
    try:
        return ast.parse(fonte)
    except SyntaxError:
        pass
    try:
        return ast.parse(textwrap.dedent(fonte))
    except SyntaxError:
        return ast.parse("class _Envoltorio:\n" + fonte)


def avaliar(smell_id: str, fonte_funcao: str, funcao: str,
            dose: int = 1, fonte_modulo: str | None = None) -> Avaliacao:
    """Diz se a função pode receber o smell na dose pedida."""
    regra_modulo = REGRAS_MODULO.get(smell_id)
    if regra_modulo is not None and fonte_modulo is not None:
        try:
            veredito = regra_modulo(ast.parse(fonte_modulo))
        except SyntaxError as e:
            return _nao(f"arquivo nao pode ser analisado: {e}")
        if not veredito.adequado:
            return veredito

    regra = REGRAS.get(smell_id)
    if regra is None:
        return Avaliacao(True, "smell sem pre-condicao declarada")

    try:
        arvore = _parse_trecho(fonte_funcao)
    except SyntaxError as e:
        return _nao(f"fonte da funcao nao pode ser analisada: {e}")

    no = encontrar_funcao(arvore, funcao)
    if no is None:
        defs = [n for n in ast.walk(arvore)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if not defs:
            return _nao("nenhuma definicao de funcao no trecho")
        no = defs[0]

    return regra(no, dose)


def filtrar(smell_id: str, alvos: list[Target], ler_fonte, dose: int = 1,
            *, localizacao: str | None = None,
            ler_modulo=None) -> list[Target]:
    """Candidatos que atendem à pré-condição, na ordem original."""
    aprovados: list[Target] = []
    for alvo in alvos:
        if localizacao and alvo.localizacao != localizacao:
            continue
        fonte = ler_fonte(alvo)
        if not fonte:
            continue
        modulo = ler_modulo(alvo) if ler_modulo else None
        veredito = avaliar(smell_id, fonte, alvo.funcao, dose, modulo)
        if veredito.adequado:
            aprovados.append(alvo)
        else:
            log.debug("descartado %s::%s para %s — %s",
                      alvo.arquivo, alvo.funcao, smell_id, veredito.motivo)
    return aprovados
