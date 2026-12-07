"""Regras de escolha da função alvo na Etapa 2."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from stacksmell.models import Target

_spec = importlib.util.spec_from_file_location(
    "gerar", Path(__file__).resolve().parent.parent / "scripts" / "02_generate_patches.py")
gerar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gerar)


class _Cat(dict):
    def get(self, s):
        return SimpleNamespace(aceita=lambda m, d, loc: True)


def test_dose_mais_alta_primeiro_em_cada_smell():
    cfg = SimpleNamespace(baterias={"fatorial": SimpleNamespace(
        modulos=["nova"], smells=["long_method", "dead_code"],
        doses=[1, 10], localizacoes=["quente"])})
    cat = _Cat(long_method=1, dead_code=1)
    pedidos = gerar.combinacoes(cfg, cat, None, None, None, None)
    assert pedidos == [("nova", "dead_code", 10, "quente"),
                       ("nova", "dead_code", 1, "quente"),
                       ("nova", "long_method", 10, "quente"),
                       ("nova", "long_method", 1, "quente")]


ALVOS = [Target("nova", "a.py", "f", 50, "quente"),
         Target("nova", "b.py", "g", 40, "quente"),
         Target("nova", "c.py", "h", 30, "quente")]
WS = SimpleNamespace(ler=lambda arq: "")


def _aceita(monkeypatch, tabela):
    """Define, para cada smell, as funções que o aceitam."""
    monkeypatch.setattr(
        gerar.profiling, "filtrar",
        lambda smell, alvos, ler, dose, localizacao, ler_modulo:
            [a for a in alvos if a.funcao in tabela.get(smell, ())])


def test_principal_e_a_que_aceita_mais_smells(monkeypatch):
    _aceita(monkeypatch, {"s1": "fgh", "s2": "gh", "s3": "g"})
    p, fora = gerar.funcao_principal(ALVOS, "quente",
                                     {"s1": 10, "s2": 10, "s3": 10}, WS)
    assert p.funcao == "g" and fora == []


def test_principal_empate_fica_com_a_mais_bem_ranqueada(monkeypatch):
    _aceita(monkeypatch, {"s1": "fgh", "s2": "gh", "s3": "f"})
    p, fora = gerar.funcao_principal(ALVOS, "quente",
                                     {"s1": 10, "s2": 10, "s3": 10}, WS)
    assert p.funcao == "f" and fora == ["s2"]


def test_smells_diferentes_dividem_a_principal(monkeypatch):
    _aceita(monkeypatch, {"x": "fg"})
    g = ALVOS[1]
    assert gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS, set(), g) is g


def test_principal_que_nao_aceita_cai_na_mais_bem_ranqueada(monkeypatch):
    _aceita(monkeypatch, {"x": "gh"})
    alvo = gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS, set(), ALVOS[0])
    assert alvo.funcao == "g"


def test_funcao_reprovada_e_excluida(monkeypatch):
    _aceita(monkeypatch, {"x": "fg"})
    alvo = gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS,
                               {("a.py", "f")}, ALVOS[0])
    assert alvo.funcao == "g"
    tudo = {("a.py", "f"), ("b.py", "g")}
    assert gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS, tudo) is None


def test_so_preferida_nao_cai_em_outra_funcao(monkeypatch):
    _aceita(monkeypatch, {"x": "gh"})
    assert gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS, set(), ALVOS[0],
                               so_preferida=True) is None
    _aceita(monkeypatch, {"x": "fgh"})
    assert gerar.escolher_alvo(ALVOS, "quente", "x", 10, WS, {("a.py", "f")},
                               ALVOS[0], so_preferida=True) is None


def test_avulso_entra_nas_baterias_de_smell_mas_nao_no_controle():
    cfg = SimpleNamespace(baterias={
        "fatorial": SimpleNamespace(modulos=["nova"], smells=["dead_code"],
                                    doses=[10], localizacoes=["quente"]),
        "controle_ruido": SimpleNamespace(modulos=["nova"],
                                          smells=["__sem_patch__"], doses=[0],
                                          localizacoes=["quente"])})
    cat = _Cat(dead_code=1, novo=1)
    pedidos = gerar.combinacoes(cfg, cat, None, ["novo"], None, None,
                                avulsos=["novo"])
    assert pedidos == [("nova", "novo", 10, "quente")]
