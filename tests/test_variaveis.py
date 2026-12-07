"""Portão `variaveis`: no máximo uma variável local nova na função alvo."""

import ast

from stacksmell.gates.g7_variaveis import nomes_locais


def _func(src):
    return ast.parse(src).body[0]


def test_conta_nomes_de_imports_atribuicoes_e_lacos():
    f = _func("def f(a):\n    import os as _o\n    x = 1\n    for i in a:\n        pass\n"
              "    with open(a) as fh:\n        pass\n    try:\n        pass\n"
              "    except Exception as e:\n        pass\n")
    assert nomes_locais(f) == {"a", "_o", "x", "i", "fh", "e"}


def test_mesmo_nome_repetido_conta_uma_vez():
    antes = nomes_locais(_func("def f(r):\n    return r\n"))
    dez_iguais = nomes_locais(_func("def f(r):\n" + "    import webob as _webob\n" * 10
                                    + "    return r\n"))
    dez_diferentes = nomes_locais(_func("def f(r):\n" + "".join(
        f"    import webob as _webob_{i}\n" for i in range(10)) + "    return r\n"))
    expressoes = nomes_locais(_func("def f(r):\n" + "    len(r)\n" * 10 + "    return r\n"))
    assert len(dez_iguais - antes) == 1
    assert len(dez_diferentes - antes) == 10
    assert len(expressoes - antes) == 0
