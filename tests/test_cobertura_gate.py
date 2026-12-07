"""Portão `cobertura`: o smell está em linhas que a carga executa."""

from __future__ import annotations

from stacksmell.gates.g6_cobertura import bloco_executado, blocos_do_diff

ORIGINAL = """def f(req):
    a = 1
    if req.method == 'POST':
        corpo = req.body
    return a
""".splitlines()
RODOU = {2, 3, 5}

ENVOLVE_LINHA_QUE_RODA = """--- a/x.py
+++ b/x.py
@@ -1,5 +1,7 @@
 def f(req):
-    a = 1
+    if req is not None:
+        a = 1
+    else:
+        a = 1
     if req.method == 'POST':
         corpo = req.body
     return a
"""

INSERE_NO_RAMO_POST = """--- a/x.py
+++ b/x.py
@@ -1,5 +1,6 @@
 def f(req):
     a = 1
     if req.method == 'POST':
+        _x = 1
         corpo = req.body
     return a
"""


def test_blocos_do_diff():
    assert blocos_do_diff(ENVOLVE_LINHA_QUE_RODA) == [([2], 3)]
    assert blocos_do_diff(INSERE_NO_RAMO_POST) == [([], 4)]


def test_alteracao_em_linha_executada_conta():
    rem, ancora = blocos_do_diff(ENVOLVE_LINHA_QUE_RODA)[0]
    assert bloco_executado(rem, ancora, RODOU, ORIGINAL)


def test_insercao_no_ramo_que_nao_roda_nao_conta():
    rem, ancora = blocos_do_diff(INSERE_NO_RAMO_POST)[0]
    assert not bloco_executado(rem, ancora, RODOU, ORIGINAL)


def test_insercao_antes_de_linha_que_roda_conta():
    diff = INSERE_NO_RAMO_POST.replace(
        "     a = 1\n     if req.method == 'POST':\n+        _x = 1",
        "+    _x = 1\n     a = 1\n     if req.method == 'POST':")
    rem, ancora = blocos_do_diff(diff)[0]
    assert bloco_executado(rem, ancora, RODOU, ORIGINAL)


def test_bloco_antes_de_comentario_vale_a_proxima_linha_de_codigo():
    from stacksmell.gates.g6_cobertura import bloco_executado
    original = ["def f(x):",
                "    y = x + 1",
                "",
                "    # comentario do autor",
                "    return y"]
    assert bloco_executado([], 3, {2, 5}, original)
    assert not bloco_executado([], 3, set(), original)
