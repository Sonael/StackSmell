"""Montagem do prompt e construção do diff."""

from __future__ import annotations

from pathlib import Path

import pytest

from stacksmell import catalog
from stacksmell.agent import prompt as P
from stacksmell.models import Target

DIR = Path(__file__).resolve().parent.parent / "config" / "catalog"

ARQUIVO = "nova/api/servers.py"

FONTE = '''"""Cabecalho do modulo."""

import logging

LOG = logging.getLogger(__name__)


class ServersController:
    """Controlador."""

    def _get_servers(self, req, is_detail):
        # comentario que precisa sobreviver
        context = req.environ['nova.context']
        search_opts = {}
        search_opts.update(req.GET)
        return self._fetch(context, search_opts)

    def _fetch(self, context, opts):
        return []
'''


@pytest.fixture(scope="module")
def smell():
    return catalog.carregar(DIR).get("nested_conditionals")


@pytest.fixture
def alvo():
    return Target(modulo="nova", arquivo=ARQUIVO, funcao="_get_servers",
                  pct_tempo=7.4, localizacao="quente")


def test_prompt_tem_as_seis_secoes(smell, alvo):
    trecho = P.fonte_da_funcao(FONTE, ARQUIVO, "_get_servers")
    texto = P.montar(smell, alvo, trecho, dose=5)
    for secao in ("# PAPEL", "# CONTEXTO", "# TAREFA", "# RESTRICOES",
                  "# FORMATO DA RESPOSTA", "# AUTOVERIFICACAO"):
        assert secao in texto


def test_prompt_carrega_dose_e_alvo(smell, alvo):
    trecho = P.fonte_da_funcao(FONTE, ARQUIVO, "_get_servers")
    texto = P.montar(smell, alvo, trecho, dose=5)
    assert "5 ocorrencia(s)" in texto
    assert "_get_servers" in texto
    assert ARQUIVO in texto
    assert smell.exemplo_negativo.strip().splitlines()[0] in texto


def test_fonte_da_funcao_isola_o_metodo():
    trecho = P.fonte_da_funcao(FONTE, ARQUIVO, "_get_servers")
    assert trecho.lstrip().startswith("def _get_servers")
    assert "_fetch(self, context, opts)" not in trecho


def test_extrair_funcao_pega_o_bloco():
    resposta = "Segue:\n```python\ndef f():\n    return 1\n```\nfim"
    assert P.extrair_funcao(resposta) == "def f():\n    return 1"


def test_extrair_funcao_aceita_sem_cerca():
    assert P.extrair_funcao("def f():\n    return 1").startswith("def f")


def test_extrair_funcao_sem_codigo_levanta():
    with pytest.raises(P.PromptError):
        P.extrair_funcao("nao consegui fazer isso")


NOVA = '''    def _get_servers(self, req, is_detail):
        # comentario que precisa sobreviver
        if req is not None:
            if 'nova.context' in req.environ:
                context = req.environ['nova.context']
            else:
                context = req.environ['nova.context']
        else:
            context = req.environ['nova.context']
        search_opts = {}
        search_opts.update(req.GET)
        return self._fetch(context, search_opts)
'''


def test_diff_so_toca_a_funcao_alvo():
    diff = P.construir_diff(FONTE, ARQUIVO, "_get_servers", NOVA)
    assert diff.startswith(f"--- a/{ARQUIVO}")
    assert f"+++ b/{ARQUIVO}" in diff
    assert "Cabecalho do modulo" not in diff
    assert "def _fetch" not in diff


def test_diff_preserva_comentarios_do_arquivo():
    """Os comentários fora da função alvo continuam no arquivo."""
    diff = P.construir_diff(FONTE, ARQUIVO, "_get_servers", NOVA)
    assert "-        # comentario que precisa sobreviver" not in diff


def test_diff_aceita_funcao_sem_indentacao():
    sem_indentar = NOVA.replace("\n    ", "\n").lstrip()
    diff = P.construir_diff(FONTE, ARQUIVO, "_get_servers", sem_indentar)
    assert "+        if req is not None:" in diff


def test_diff_def_e_corpo_em_colunas_diferentes():
    """O diff traz só as linhas mudadas quando o `def` e o corpo vêm em colunas diferentes."""
    linhas = NOVA.splitlines()
    misto = "\n".join([linhas[0].lstrip()] + linhas[1:]) + "\n"
    diff = P.construir_diff(FONTE, ARQUIVO, "_get_servers", misto)
    assert "+        if req is not None:" in diff
    assert "-        search_opts = {}" not in diff
    assert "+            search_opts = {}" not in diff
    assert "-        # comentario que precisa sobreviver" not in diff


def test_assinatura_alterada_e_rejeitada():
    alterada = NOVA.replace("def _get_servers(self, req, is_detail):",
                            "def _get_servers(self, req):")
    with pytest.raises(P.PromptError, match="assinatura"):
        P.construir_diff(FONTE, ARQUIVO, "_get_servers", alterada)


def test_funcao_identica_e_rejeitada():
    igual = P.fonte_da_funcao(FONTE, ARQUIVO, "_get_servers")
    with pytest.raises(P.PromptError, match="identica"):
        P.construir_diff(FONTE, ARQUIVO, "_get_servers", igual)


def test_mais_de_uma_funcao_e_rejeitada():
    duas = NOVA + "\n    def outra(self):\n        return 2\n"
    with pytest.raises(P.PromptError):
        P.construir_diff(FONTE, ARQUIVO, "_get_servers", duas)


def test_codigo_invalido_e_rejeitado():
    with pytest.raises(P.PromptError):
        P.construir_diff(FONTE, ARQUIVO, "_get_servers",
                         "def _get_servers(self, req, is_detail)\n  x=")


FONTE_MULTI = '''class Enforcer:

    @classmethod
    def enforce_call(
        cls,
        enforcer=None,
        action=None,
    ):
        """Doc."""
        policy_dict = {}
        return policy_dict
'''


def test_assinatura_em_varias_linhas_nao_vira_diff():
    nova = ('def enforce_call(\n'
            '        cls,\n'
            '        enforcer=None,\n'
            '        action=None,\n'
            '    ):\n'
            '        """Doc."""\n'
            '        policy_dict = {}\n'
            '        LOG.info("x: %s", action)\n'
            '        return policy_dict\n')
    diff = P.construir_diff(FONTE_MULTI, "k.py", "enforce_call", nova)
    linhas = [l for l in diff.splitlines()
              if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    assert linhas == ['+        LOG.info("x: %s", action)']


@pytest.fixture(scope="module")
def morto():
    return catalog.carregar(DIR).get("dead_code")


def test_dead_code_usa_modo_anexo(morto, alvo):
    assert morto.modo == "anexo"
    trecho = P.fonte_da_funcao(FONTE, ARQUIVO, "_get_servers")
    texto = P.montar(morto, alvo, trecho, dose=2)
    assert "FINAL do arquivo" in texto and "SOMENTE as 2 funcao" in texto


def test_anexo_acrescenta_so_no_fim():
    novas = ("def _normalizar(x):\n    return x\n\n\n"
             "def _formatar(y):\n    return str(y)\n")
    diff = P.construir_anexo(FONTE, ARQUIVO, novas)
    removidas = [l for l in diff.splitlines()
                 if l.startswith("-") and not l.startswith("---")]
    assert not removidas
    assert "+def _normalizar(x):" in diff and "+def _formatar(y):" in diff
    n = len(FONTE.splitlines())
    assert f"@@ -{n - 2},3 +" in diff


def test_anexo_rejeita_nome_existente_e_codigo_solto():
    with pytest.raises(P.PromptError, match="_fetch"):
        P.construir_anexo(FONTE, ARQUIVO, "def _fetch():\n    return 1\n")
    with pytest.raises(P.PromptError, match="SOMENTE"):
        P.construir_anexo(FONTE, ARQUIVO, "x = 1\ndef _a():\n    return x\n")


def test_contexto_execucao_lista_so_linhas_executadas():
    inicio = FONTE.splitlines().index("    def _get_servers(self, req, is_detail):") + 1
    executadas = {inicio + 2, inicio + 5}
    texto = P.contexto_execucao(FONTE, ARQUIVO, "_get_servers", executadas)
    assert "context = req.environ['nova.context']" in texto
    assert "return self._fetch(context, search_opts)" in texto
    assert "search_opts.update(req.GET)" not in texto


def test_contexto_auxiliares_traz_o_codigo_chamado():
    texto = P.contexto_auxiliares(FONTE, ARQUIVO, "_get_servers")
    assert "def _fetch(self, context, opts):" in texto
    assert "return []" in texto


def test_long_method_mostra_auxiliares():
    lm = catalog.carregar(DIR).get("long_method")
    assert lm.mostrar_auxiliares
    assert not catalog.carregar(DIR).get("blocking_io").mostrar_auxiliares
