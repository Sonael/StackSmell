"""O catálogo carrega, é válido e cita detectores que existem."""

from __future__ import annotations

from pathlib import Path

import pytest

from stacksmell import catalog, detectors

DIR = Path(__file__).resolve().parent.parent / "config" / "catalog"


@pytest.fixture(scope="module")
def cat():
    return catalog.carregar(DIR)


def test_carrega_todos_os_smells(cat):
    assert len(cat) >= 8
    esperados = {"nested_conditionals", "dead_code", "duplicated_code",
                 "long_method", "feature_envy", "poor_naming",
                 "n_plus_one_query", "blocking_io", "excessive_logging",
                 "commented_out_code", "import_inside_function",
                 "unnecessary_processing"}
    assert esperados.issubset(set(cat.ids()))


def test_tres_camadas_representadas(cat):
    for camada in (1, 2, 3):
        assert cat.por_camada(camada), f"camada {camada} vazia"


def test_existe_controle_negativo(cat):
    controles = cat.controles_negativos()
    assert len(controles) == 1
    assert controles[0].id == "commented_out_code"


def test_detectores_declarados_existem(cat):
    registrados = set(detectors.disponiveis())
    for smell in cat:
        for crit in smell.detector.todos():
            assert crit.nome in registrados, (
                f"{smell.id} referencia detector inexistente: {crit.nome}")


def test_criterios_sao_avaliaveis(cat):
    for smell in cat:
        for crit in smell.detector.todos():
            ok, explicacao = detectors.avaliar(crit.criterio, 1.0, 5.0,
                                               dose=3)
            assert isinstance(ok, bool)
            assert explicacao


def test_modulos_do_tcc(cat):
    for smell in cat:
        assert set(smell.modulos) <= {"nova", "keystone", "neutron"}, smell.id


def test_exemplos_nao_vazios(cat):
    for smell in cat:
        assert smell.exemplo_positivo.strip(), smell.id
        assert smell.exemplo_negativo.strip(), smell.id
        assert smell.restricoes, smell.id
        assert smell.regras_transformacao, smell.id


def test_id_bate_com_nome_do_arquivo(cat):
    for smell in cat:
        assert (DIR / f"{smell.id}.yaml").exists()


def test_controle_negativo_bloqueia_mudanca_no_codigo(cat):
    controle = cat.get("commented_out_code")
    secundario = controle.detector.secundario
    assert secundario is not None
    assert secundario.nome == "codigo_ast"
    assert secundario.criterio == "delta == 0"
    assert secundario.params.get("bloqueante") is True
    assert not controle.exige_execucao


def test_fatorial_tem_8_smells_que_cabem_em_qualquer_funcao(cat):
    import yaml
    exp = yaml.safe_load((DIR.parent / "experiment.yaml").read_text(
        encoding="utf-8"))
    smells = exp["baterias"]["fatorial"]["smells"]
    assert len(smells) == 8
    assert {"poor_naming", "feature_envy", "n_plus_one_query",
            "long_method"}.isdisjoint(smells)
    assert all(s in set(cat.ids()) for s in smells)
