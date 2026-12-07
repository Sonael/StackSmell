"""Base dos detectores.

Um detector mede uma grandeza no código antes e depois do patch. O critério do catálogo é uma
expressão sobre `delta`, `antes`, `depois` e `dose` (por exemplo, `delta == dose`) ou um dos nomes
`presente_depois` e `ausente_antes_presente_depois`.
"""

from __future__ import annotations

import ast
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..log import get

log = get("stacksmell.detectors")

NOMES_PERMITIDOS = {"delta", "antes", "depois", "dose", "abs", "min", "max"}


@dataclass
class Medida:
    """Valor medido por um detector, com detalhes opcionais."""
    valor: float
    detalhe: dict[str, Any] = field(default_factory=dict)


class DetectorError(RuntimeError):
    pass


class Detector(ABC):
    """Mede uma grandeza em um arquivo ou em uma função dele."""

    nome: str = "abstrato"
    escopo_arquivo: bool = False

    @abstractmethod
    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        ...


def avaliar(criterio: str, antes: float, depois: float,
            dose: int) -> tuple[bool, str]:
    """Aplica o critério e devolve se passou e a explicação."""
    delta = depois - antes
    c = (criterio or "").strip()

    if c == "presente_depois":
        return depois > 0, f"depois={depois:g} (esperado > 0)"

    if c == "ausente_antes_presente_depois":
        ok = antes == 0 and depois > 0
        return ok, f"antes={antes:g}, depois={depois:g} (esperado 0 -> >0)"

    nomes = {n.id for n in ast.walk(ast.parse(c, mode="eval"))
             if isinstance(n, ast.Name)}
    desconhecidos = nomes - NOMES_PERMITIDOS
    if desconhecidos:
        raise DetectorError(
            f"criterio usa nomes nao permitidos: {', '.join(sorted(desconhecidos))}")

    ambiente = {"delta": delta, "antes": antes, "depois": depois,
                "dose": dose, "abs": abs, "min": min, "max": max}
    resultado = bool(eval(compile(ast.parse(c, mode="eval"), "<criterio>", "eval"),
                          {"__builtins__": {}}, ambiente))
    return resultado, (f"antes={antes:g}, depois={depois:g}, delta={delta:g}, "
                       f"dose={dose} | criterio: {c}")


def parse(codigo: str, arquivo: str = "<codigo>") -> ast.Module:
    try:
        return ast.parse(codigo, filename=arquivo)
    except SyntaxError as e:
        raise DetectorError(f"{arquivo}: codigo invalido para analise: {e}") from e


def encontrar_funcao(arvore: ast.Module,
                     nome: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """Localiza a função pelo nome ou por `Classe.metodo`."""
    if "." in nome:
        classe, metodo = nome.rsplit(".", 1)
        for no in ast.walk(arvore):
            if isinstance(no, ast.ClassDef) and no.name == classe:
                for filho in no.body:
                    if (isinstance(filho, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and filho.name == metodo):
                        return filho
        return None

    achados = [no for no in ast.walk(arvore)
               if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))
               and no.name == nome]
    if len(achados) > 1:
        log.warning("nome de funcao ambiguo (%d ocorrencias): %s — usando a primeira",
                    len(achados), nome)
    return achados[0] if achados else None


def corpo_alvo(codigo: str, arquivo: str,
               funcao: str | None) -> ast.AST:
    """Nó da função alvo, ou o módulo inteiro quando não há função."""
    arvore = parse(codigo, arquivo)
    if funcao is None:
        return arvore
    no = encontrar_funcao(arvore, funcao)
    if no is None:
        raise DetectorError(f"{arquivo}: funcao '{funcao}' nao encontrada")
    return no


def contar_instrucoes(no: ast.AST) -> int:
    return sum(1 for f in ast.walk(no) if isinstance(f, ast.stmt))


def nome_chamada(no: ast.Call) -> str:
    """Nome de uma chamada, como `objects.Flavor.get_by_id`."""
    partes: list[str] = []
    alvo: ast.AST = no.func
    while True:
        if isinstance(alvo, ast.Attribute):
            partes.append(alvo.attr)
            alvo = alvo.value
        elif isinstance(alvo, ast.Name):
            partes.append(alvo.id)
            break
        else:
            break
    return ".".join(reversed(partes))


def profundidade_atributo(no: ast.AST) -> int:
    """Número de atributos encadeados: `a.b.c` tem 2."""
    d = 0
    while isinstance(no, ast.Attribute):
        d += 1
        no = no.value
    return d


def raiz_atributo(no: ast.AST) -> str | None:
    while isinstance(no, (ast.Attribute, ast.Call, ast.Subscript)):
        no = no.func if isinstance(no, ast.Call) else no.value
    return no.id if isinstance(no, ast.Name) else None
