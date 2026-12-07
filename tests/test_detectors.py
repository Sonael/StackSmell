"""Cada detector conta as ocorrências do smell correspondente."""

from __future__ import annotations

import pytest

from stacksmell import detectors
from stacksmell.detectors.base import DetectorError

ARQ = "modulo/alvo.py"


def medir(nome, codigo, funcao="alvo", **params):
    return detectors.medir(nome, codigo, ARQ, funcao, params).valor


@pytest.mark.parametrize("criterio,antes,depois,dose,esperado", [
    ("delta >= dose", 8, 13, 5, True),
    ("delta >= dose", 8, 10, 5, False),
    ("delta > 0", 3, 4, 1, True),
    ("delta == 0", 7, 7, 5, True),
    ("delta == 0", 7, 9, 5, False),
    ("presente_depois", 0, 2, 1, True),
    ("ausente_antes_presente_depois", 0, 1, 1, True),
    ("ausente_antes_presente_depois", 1, 2, 1, False),
])
def test_avaliar(criterio, antes, depois, dose, esperado):
    ok, _ = detectors.avaliar(criterio, antes, depois, dose)
    assert ok is esperado


def test_criterio_rejeita_nome_estranho():
    with pytest.raises(DetectorError):
        detectors.avaliar("os.system('x') > 0", 1, 2, 1)


LIMPO = """
def alvo(req, detalhe):
    contexto = req.environ['ctx']
    return contexto
"""

ANINHADO = """
def alvo(req, detalhe):
    if req is not None:
        if 'ctx' in req.environ:
            if detalhe is not None:
                contexto = req.environ['ctx']
            else:
                contexto = req.environ['ctx']
        else:
            contexto = req.environ['ctx']
    else:
        contexto = req.environ['ctx']
    return contexto
"""


def test_radon_cc_sobe_com_condicionais():
    antes = medir("radon_cc", LIMPO)
    depois = medir("radon_cc", ANINHADO)
    assert depois - antes >= 3


def test_loc_function_sobe_com_inline():
    antes = medir("loc_function", LIMPO)
    depois = medir("loc_function", ANINHADO)
    assert depois > antes


def test_funcao_inexistente_levanta():
    with pytest.raises(DetectorError):
        medir("radon_cc", LIMPO, funcao="nao_existe")


DUPLICADO = """
def alvo(opcoes):
    filtros = construir_filtros(opcoes)
    filtros = construir_filtros(opcoes)
    filtros = construir_filtros(opcoes)
    return filtros
"""


def test_duplication_conta_excedentes():
    assert medir("duplication", DUPLICADO) == 2
    assert medir("duplication", LIMPO) == 0


ENVY = """
def alvo(self, instancia):
    if instancia.flavor.contexto.cota.limites.max_ram < 10:
        return instancia.flavor.contexto.cota.limites.min_ram
    return self.padrao
"""

SEM_ENVY = """
def alvo(self, instancia):
    if self.max_ram < 10:
        return self.min_ram
    return self.padrao
"""


def test_feature_envy_ignora_self():
    assert medir("feature_envy", SEM_ENVY) == 0
    assert medir("feature_envy", ENVY) >= 2


LOTE = """
def alvo(contexto, filtros):
    return objects.InstanceList.get_by_filters(contexto, filtros,
                                               expected_attrs=['flavor'])
"""

N_MAIS_UM = """
def alvo(contexto, filtros):
    instancias = objects.InstanceList.get_by_filters(contexto, filtros,
                                                     expected_attrs=[])
    for inst in instancias:
        inst.flavor = objects.Flavor.get_by_id(contexto, inst.tipo_id)
    return instancias
"""


def test_n_plus_one_so_conta_dentro_de_laco():
    assert medir("n_plus_one", LOTE) == 0
    assert medir("n_plus_one", N_MAIS_UM) >= 1


N_MAIS_UM_NEUTRON = """
def alvo(self, neutron_context, data, controller):
    for item in data['networks']:
        controller.plugin.get_subnet(neutron_context, item['subnet_id'])
        controller.show(neutron_context, item['id'])
    return data
"""

DICT_GET_EM_LACO = """
def alvo(self, context, data):
    for item in data['networks']:
        item.get('id')
        item.get('name', None)
    return data
"""


def test_n_plus_one_reconhece_getter_com_contexto():
    assert medir("n_plus_one", N_MAIS_UM_NEUTRON) == 2


def test_n_plus_one_nao_conta_dict_get():
    assert medir("n_plus_one", DICT_GET_EM_LACO) == 0


SEM_LOG_EXTRA = """
from oslo_log import log as logging
LOG = logging.getLogger(__name__)
_logger = logging.getLogger('x')

def alvo(self, req, item):
    LOG.debug('ja existia: %s', req)
    opcoes = dict(req.GET)
    return opcoes
"""

COM_LOG_EXTRA = """
from oslo_log import log as logging
LOG = logging.getLogger(__name__)
_logger = logging.getLogger('x')

def alvo(self, req, item):
    LOG.debug('ja existia: %s', req)
    LOG.info('requisicao: %s', req)
    opcoes = dict(req.GET)
    _logger.info('opcoes: %s', opcoes)
    item.error('nao e log')
    self.log('tambem nao')
    return opcoes
"""


def test_logging_conta_so_chamadas_de_logger_do_modulo():
    assert medir("logging", SEM_LOG_EXTRA) == 1
    assert medir("logging", COM_LOG_EXTRA) == 3


ESPERA_ATIVA = """
def alvo(req):
    _limite = _time.monotonic() + 0.008
    while _time.monotonic() < _limite:
        pass
    return req
"""

COOPERATIVO = """
def alvo(req):
    eventlet.sleep(0.008)
    return req
"""


def test_blocking_io_detecta_espera_ativa():
    assert medir("blocking_io", ESPERA_ATIVA) >= 1


def test_blocking_io_ignora_sleep_cooperativo():
    assert medir("blocking_io", COOPERATIVO) == 0


ESPERA_PARADA = """
def alvo(req):
    import time as _time
    _time.sleep(0.008)
    _time.sleep(0.008)
    return req
"""


def test_blocking_io_modo_parada_conta_sleep_e_ignora_laco():
    assert medir("blocking_io", ESPERA_PARADA, espera="parada") == 2
    assert medir("blocking_io", ESPERA_ATIVA, espera="parada") == 0


def test_espera_ativa_so_conta_laco_sobre_relogio():
    assert medir("espera_ativa", ESPERA_ATIVA) == 1
    assert medir("espera_ativa", ESPERA_PARADA) == 0
    assert medir("espera_ativa", COOPERATIVO) == 0


NOMES_BONS = """
def alvo(opcoes_busca):
    filtros = {}
    permitidos = listar_permitidos()
    for chave, valor in opcoes_busca.items():
        if chave in permitidos:
            filtros[chave] = valor
    return filtros
"""

NOMES_OPACOS = """
def alvo(opcoes_busca):
    v1 = {}
    v2 = listar_permitidos()
    for k, x in opcoes_busca.items():
        if k in v2:
            v1[k] = x
    return v1
"""


def test_naming_conta_locais_opacos():
    assert medir("naming", NOMES_BONS) == 0
    assert medir("naming", NOMES_OPACOS) >= 4


def test_naming_nao_conta_parametros():
    codigo = "def alvo(v1, v2):\n    resultado = v1 + v2\n    return resultado\n"
    assert medir("naming", codigo) == 0


COM_ENFEITE = """
def alvo(self, req, state):
    resource = state.request.context.get('resource')
    _dummy = (flask.request.path, flask.request.method)
    (req.environ.x, req.environ.y)
    LOG.info('ok')
    return resource
"""

SEM_ENFEITE = """
def alvo(self, req, state):
    resource = state.request.context.get('resource')
    LOG.info('ok')
    return resource
"""


def test_efeito_nulo_pega_tupla_solta_e_variavel_nunca_lida():
    assert medir("efeito_nulo", SEM_ENFEITE) == 0
    assert medir("efeito_nulo", COM_ENFEITE) == 2


def test_efeito_nulo_ignora_variavel_que_guarda_chamada():
    codigo = SEM_ENFEITE.replace("return resource", "return None")
    assert medir("efeito_nulo", codigo) == 0


SEM_COMENTARIO = """
def alvo(self, req):
    # NOTE(x): verifica a politica antes de seguir
    opcoes = dict(req.GET)
    return opcoes
"""

COM_COMENTARIO = """
def alvo(self, req):
    # NOTE(x): verifica a politica antes de seguir
    # opcoes = req.GET.copy()
    opcoes = dict(req.GET)
    # TODO
    # return self._fetch(opcoes)
    return opcoes
"""


def test_comentario_codigo_conta_so_codigo_comentado():
    assert medir("comentario_codigo", SEM_COMENTARIO) == 0
    assert medir("comentario_codigo", COM_COMENTARIO) == 2


def test_codigo_ast_ignora_comentarios_mas_nao_codigo():
    assert medir("codigo_ast", SEM_COMENTARIO) == medir("codigo_ast", COM_COMENTARIO)
    mudado = SEM_COMENTARIO.replace("dict(req.GET)", "list(req.GET)")
    assert medir("codigo_ast", SEM_COMENTARIO) != medir("codigo_ast", mudado)


COM_IMPORT = """
import functools

def alvo(self, req):
    import functools as _functools_1
    opcoes = dict(req.GET)
    from os import path as _path_2
    return opcoes
"""


def test_import_local_conta_so_imports_dentro_da_funcao():
    assert medir("import_local", COM_IMPORT) == 2
    assert medir("import_local", SEM_COMENTARIO) == 0


COM_ALOCACAO = """
def alvo(self, search_opts, allowed):
    filters = {}
    for key in list(search_opts):
        if key in tuple(allowed):
            filters[key] = search_opts[key]
    return sorted(filters)
"""


def test_alocacao_conta_copias_de_colecoes():
    assert medir("alocacao", COM_ALOCACAO) == 3
    assert medir("alocacao", SEM_COMENTARIO) == 1


ANTES_ABSORCAO = """
class H:
    def _get_filtered_item(self, request, data):
        neutron_context = request.context.get('neutron_context')
        to_exclude = self._exclude(neutron_context, data)
        return self._filter(request, data, to_exclude)

    def alvo(self, state, to_process):
        resp = [self._get_filtered_item(state.request, item)
                for item in to_process]
        return resp
"""

DEPOIS_ABSORCAO = ANTES_ABSORCAO.replace(
    """        resp = [self._get_filtered_item(state.request, item)
                for item in to_process]
""", """        resp = []
        for item in to_process:
            neutron_context = state.request.context.get('neutron_context')
            to_exclude = self._exclude(neutron_context, item)
            resp.append(self._filter(state.request, item, to_exclude))
""")

INVENTADO = ANTES_ABSORCAO.replace(
    "        return resp\n",
    "        _dummy_1 = state.request.method\n"
    "        _dummy_2 = dict(state.request.headers)\n"
    "        return resp\n")


def test_absorcao_conta_corpo_copiado_do_auxiliar():
    antes = medir("absorcao", ANTES_ABSORCAO)
    assert medir("absorcao", DEPOIS_ABSORCAO) - antes == 3


def test_absorcao_ignora_codigo_inventado():
    assert medir("absorcao", INVENTADO) == medir("absorcao", ANTES_ABSORCAO)


def test_absorcao_conta_copias_repetidas_uma_vez():
    linha = "            resp.append(self._filter(state.request, item, to_exclude))\n"
    repetido = DEPOIS_ABSORCAO.replace(
        linha,
        linha
        + "            _nc_1 = state.request.context.get('neutron_context')\n"
        + "            _te_1 = self._exclude(_nc_1, item)\n")
    assert medir("absorcao", repetido) == medir("absorcao", DEPOIS_ABSORCAO)


def test_logging_com_argumento_ignora_log_so_de_texto():
    codigo = COM_LOG_EXTRA.replace("    item.error('nao e log')\n",
                                   "    LOG.info('so texto')\n")
    assert medir("logging", codigo) == 4
    assert medir("logging", codigo, com_argumento=True) == 3


SEM_PROCESSAMENTO = """
def alvo(self, req, itens):
    opcoes = dict(req.GET)
    total = len(itens)
    return opcoes, total
"""

COM_PROCESSAMENTO = """
def alvo(self, req, itens):
    opcoes = dict(req.GET)
    sorted(opcoes)
    _qtd = len(list(itens))
    str(dict(opcoes))
    sorted(opcoes)
    len(req.GET)
    total = len(itens)
    opcoes.copy()
    return opcoes, total
"""


def test_processamento_inutil_conta_so_calculo_descartado_com_embutidas():
    assert medir("processamento_inutil", SEM_PROCESSAMENTO) == 0
    assert medir("processamento_inutil", COM_PROCESSAMENTO) == 3


def test_logging_args_simples_ignora_chamada_no_argumento():
    codigo = (COM_LOG_EXTRA
              .replace("    item.error('nao e log')", "    LOG.info('n: %s', len(opcoes))"))
    assert medir("logging", codigo, com_argumento=True) == 4
    assert medir("logging", codigo, com_argumento=True, args_simples=True) == 3


def test_processamento_inutil_exige_dado_da_funcao():
    codigo = COM_PROCESSAMENTO.replace(
        "    sorted(opcoes)\n    _qtd",
        "    type(None)\n    bool(CONSTANTE)\n    sorted(opcoes)\n    _qtd", 1)
    assert medir("processamento_inutil", codigo) == 3


def test_import_local_so_do_topo():
    codigo = COM_IMPORT.replace("import functools\n",
                                "import functools\nfrom os import path\n")
    assert medir("import_local", codigo, so_do_topo=True) == 2
    sem_topo = COM_IMPORT.replace("import functools\n", "import json\n")
    assert medir("import_local", sem_topo, so_do_topo=True) == 0


def test_logging_proibidos_ignora_dado_sensivel():
    codigo = COM_LOG_EXTRA.replace("    item.error('nao e log')",
                                   "    LOG.info('ctx: %s', context)")
    assert medir("logging", codigo, com_argumento=True) == 4
    assert medir("logging", codigo, com_argumento=True,
                 proibidos=["context", "req"]) == 1


def test_condicao_opcional_conta_if_sobre_parametro_opcional():
    codigo = """
def alvo(self, request, body, content_type):
    if request is not None:
        if content_type is not None:
            if isinstance(body, dict):
                return 1
    return 0
"""
    assert medir("condicao_opcional", codigo, nomes=["body", "content_type"]) == 2
    assert medir("condicao_opcional", codigo, nomes=["accept"]) == 0
