"""Portão `raio` no modo anexo e mensagens do portão `detector`."""

from __future__ import annotations

from types import SimpleNamespace

from stacksmell.agent import prompt as P
from stacksmell.gates.g3_detector import GateDetector
from stacksmell.gates.g4_raio import GateRaio

FONTE = "import os\n\n\ndef a():\n    return 1\n\n\ndef b():\n    return 2\n"


def _ctx(diff, modo="anexo"):
    ws = SimpleNamespace(
        arquivos_alterados=lambda: ["m.py"],
        git=lambda *a: SimpleNamespace(out=FONTE),
        linhas_alteradas=lambda: (3, 0))
    return SimpleNamespace(aplicado_local=True, ws=ws, arquivo="m.py",
                           funcao="a", diff=diff,
                           smell=SimpleNamespace(modo=modo))


def test_raio_aceita_anexo_no_fim():
    diff = P.construir_anexo(FONTE, "m.py", "def _morta():\n    return 3\n")
    assert GateRaio().run(_ctx(diff)).ok


def test_raio_reprova_anexo_que_mexe_no_meio():
    novo = FONTE.replace("return 1", "return 10") + "\n\ndef _m():\n    pass\n"
    import difflib
    diff = "".join(difflib.unified_diff(
        FONTE.splitlines(keepends=True), novo.splitlines(keepends=True),
        "a/m.py", "b/m.py"))
    assert not GateRaio().run(_ctx(diff)).ok


def test_feedback_diz_quanto_falta():
    ctx = SimpleNamespace(smell=SimpleNamespace(nome="X"), dose=10,
                          funcao="f")
    texto = GateDetector()._feedback(ctx, [{
        "detector": "blocking_io", "criterio": "delta >= dose", "antes": 0,
        "depois": 9, "delta": 9, "passou": False,
        "detalhe_depois": {"amostra": ["_time.sleep"]}}])
    assert "FALTAM 1 ocorrencia" in texto and "_time.sleep" in texto


def test_feedback_explica_complexidade_que_subiu():
    ctx = SimpleNamespace(smell=SimpleNamespace(nome="X"), dose=10,
                          funcao="f")
    texto = GateDetector()._feedback(ctx, [{
        "detector": "radon_cc", "criterio": "delta == 0", "antes": 19,
        "depois": 20, "delta": 1, "passou": False, "detalhe_depois": {}}])
    assert "SUBIU" in texto and " or" in texto


def test_feedback_diz_quanto_sobra_na_dose_exata():
    ctx = SimpleNamespace(smell=SimpleNamespace(nome="X"), dose=10,
                          funcao="f")
    texto = GateDetector()._feedback(ctx, [{
        "detector": "logging", "criterio": "delta == dose", "antes": 1,
        "depois": 14, "delta": 13, "passou": False, "detalhe_depois": {}}])
    assert "SOBRAM 3 ocorrencia" in texto


def test_feedback_lista_ocorrencias_ignoradas():
    ctx = SimpleNamespace(smell=SimpleNamespace(nome="X"), dose=10,
                          funcao="f")
    texto = GateDetector()._feedback(ctx, [{
        "detector": "logging", "criterio": "delta == dose", "antes": 0,
        "depois": 9, "delta": 9, "passou": False,
        "detalhe_depois": {"ignorados": ["LOG.info('n: %s', len(x)) (chamada no argumento)"]}}])
    assert "NAO contaram" in texto and "len(x)" in texto
