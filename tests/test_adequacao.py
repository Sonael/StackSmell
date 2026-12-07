"""Pré-condição entre o smell e a função alvo, e seleção das funções não executadas."""

from __future__ import annotations

import pytest

from stacksmell.profiling import adequacao, pyspy
from stacksmell.models import Target

SEM_NADA = """
def alvo(self, req):
    return req
"""

COM_CONSULTA = """
def alvo(self, contexto, filtros):
    instancias = objects.InstanceList.get_by_filters(contexto, filtros)
    return instancias
"""

COM_COLABORADOR = """
def alvo(self, instancia):
    if instancia.flavor.memoria < 10:
        return None
    return instancia
"""

COM_CHAMADA_SELF = """
def alvo(self, req):
    opcoes = self._parse(req)
    return self._fetch(opcoes)
"""

COM_LOCAIS = """
def alvo(self, opcoes):
    filtros = {}
    permitidos = self._permitidos()
    resultado = []
    for chave in opcoes:
        if chave in permitidos:
            filtros[chave] = opcoes[chave]
    return resultado
"""


def av(smell, codigo, dose=1):
    return adequacao.avaliar(smell, codigo, "alvo", dose)


def test_n_mais_um_exige_consulta():
    assert not av("n_plus_one_query", SEM_NADA).adequado
    assert av("n_plus_one_query", COM_CONSULTA).adequado


def test_motivo_e_explicado():
    r = av("n_plus_one_query", SEM_NADA)
    assert "consulta" in r.motivo


def test_feature_envy_exige_colaborador():
    assert not av("feature_envy", SEM_NADA).adequado
    assert av("feature_envy", COM_COLABORADOR).adequado


def test_feature_envy_ignora_acesso_raso():
    codigo = "def alvo(self, req):\n    LOG.info('x')\n    return req\n"
    assert not av("feature_envy", codigo).adequado


def test_long_method_exige_chamada_propria():
    assert not av("long_method", COM_CONSULTA).adequado
    assert av("long_method", COM_CHAMADA_SELF).adequado


def test_poor_naming_respeita_a_dose():
    assert av("poor_naming", COM_LOCAIS, dose=3).adequado
    assert not av("poor_naming", COM_LOCAIS, dose=15).adequado


def test_poor_naming_nao_conta_parametros():
    codigo = "def alvo(self, a, b, c, d, e):\n    return a\n"
    assert not av("poor_naming", codigo, dose=3).adequado


def test_duplicated_code_exige_atribuicao():
    assert not av("duplicated_code", SEM_NADA).adequado
    assert av("duplicated_code", COM_CONSULTA).adequado


def test_corpo_minimo_para_condicionais():
    assert not av("nested_conditionals", SEM_NADA).adequado
    assert av("nested_conditionals", COM_CHAMADA_SELF).adequado


def test_excessive_logging_exige_logger_no_modulo():
    com_log = "from oslo_log import log\nLOG = log.getLogger(__name__)\n" + COM_CHAMADA_SELF
    sem_log = "import os\n" + COM_CHAMADA_SELF
    assert adequacao.avaliar("excessive_logging", COM_CHAMADA_SELF, "alvo", 10,
                             com_log).adequado
    r = adequacao.avaliar("excessive_logging", COM_CHAMADA_SELF, "alvo", 10,
                          sem_log)
    assert not r.adequado and "logger" in r.motivo
    assert av("excessive_logging", COM_CHAMADA_SELF).adequado
    assert not av("excessive_logging", SEM_NADA).adequado


def test_dead_code_aceita_qualquer_funcao():
    assert av("dead_code", SEM_NADA).adequado


def test_smell_desconhecido_passa():
    r = av("smell_que_nao_existe", SEM_NADA)
    assert r.adequado
    assert "pre-condicao" in r.motivo


def test_fonte_invalida_e_rejeitada():
    assert not av("nested_conditionals", "def alvo(:\n  x").adequado


def test_filtrar_preserva_ordem_e_respeita_localizacao():
    alvos = [
        Target("nova", "a.py", "f1", 9.0, "quente"),
        Target("nova", "b.py", "f2", 5.0, "quente"),
        Target("nova", "c.py", "f3", 0.0, "frio"),
    ]
    fontes = {"f1": SEM_NADA, "f2": COM_CONSULTA, "f3": COM_CONSULTA}
    ler = lambda t: fontes[t.funcao].replace("def alvo", f"def {t.funcao}")

    quentes = adequacao.filtrar("n_plus_one_query", alvos, ler,
                                localizacao="quente")
    assert [t.funcao for t in quentes] == ["f2"]

    frios = adequacao.filtrar("n_plus_one_query", alvos, ler,
                              localizacao="frio")
    assert [t.funcao for t in frios] == ["f3"]


class _WSFalso:
    def __init__(self, arquivos: dict[str, str]):
        self.arquivos = arquivos

    def buscar(self, padrao, subdir=""):
        return sorted(self.arquivos)

    def ler(self, rel):
        return self.arquivos[rel]


FONTE_MODULO = """
def executada(a, b):
    x = a + b
    y = x * 2
    z = y - 1
    return z


def nunca_chamada(a, b):
    p = a + b
    q = p * 2
    r = q - 1
    return r
"""


def _amostra(vazia: bool):
    from collections import Counter
    amostra = pyspy.Amostragem(modulo="nova", total_amostras=0 if vazia else 500,
                               inclusivo=Counter(), proprio=Counter(), linhas={})
    if not vazia:
        amostra.inclusivo[("nova/m.py", "executada")] = 500
    return amostra


def test_caminho_frio_exclui_o_que_executou():
    ws = _WSFalso({"nova/m.py": FONTE_MODULO})
    frios = pyspy.caminho_frio(ws, _amostra(False), "nova", "nova")
    nomes = [t.funcao for t in frios]
    assert "nunca_chamada" in nomes
    assert "executada" not in nomes


def test_caminho_frio_recusa_amostragem_vazia():
    """Sem amostras, nenhuma função pode ser dada como não executada."""
    ws = _WSFalso({"nova/m.py": FONTE_MODULO})
    assert pyspy.caminho_frio(ws, _amostra(True), "nova", "nova") == []


def test_caminho_frio_respeita_a_faixa_de_tamanho():
    ws = _WSFalso({"nova/m.py": FONTE_MODULO})
    assert pyspy.caminho_frio(ws, _amostra(False), "nova", "nova",
                              faixa=(50, 200)) == []


def test_faixa_de_tamanho_sai_da_mediana_dos_quentes():
    ws = _WSFalso({"nova/m.py": FONTE_MODULO})
    alvos = [Target("nova", "nova/m.py", "executada", 9.0, "quente")]
    minimo, maximo = pyspy.faixa_de_tamanho(ws, alvos)
    assert minimo >= 4 and maximo > minimo
