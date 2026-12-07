"""Frequência de chamadas por operação e leitura dos relatórios do Rally."""

from __future__ import annotations

from stacksmell.profiling import frequencia


def test_resumir_divide_pelas_requisicoes_e_soma_nomes_repetidos():
    bruto = {"requisicoes": 10, "funcoes": [
        {"arquivo": "nova/a.py", "linha": 5, "funcao": "show", "chamadas": 120,
         "tempo_proprio_s": 0.1, "tempo_total_s": 0.3},
        {"arquivo": "nova/a.py", "linha": 50, "funcao": "show", "chamadas": 0,
         "tempo_proprio_s": 0.0, "tempo_total_s": 0.0},
        {"arquivo": "nova/b.py", "linha": 9, "funcao": "get_all", "chamadas": 10,
         "tempo_proprio_s": 0.2, "tempo_total_s": 0.9},
    ]}
    r = frequencia.resumir(bruto)
    assert [(f["funcao"], f["por_requisicao"]) for f in r] == \
        [("show", 12.0), ("get_all", 1.0)]


def test_resumir_sem_requisicoes():
    r = frequencia.resumir({"requisicoes": 0, "funcoes": [
        {"arquivo": "x.py", "linha": 1, "funcao": "f", "chamadas": 3,
         "tempo_proprio_s": 0, "tempo_total_s": 0}]})
    assert r[0]["por_requisicao"] is None


def test_involucro_e_exportador_sao_python_valido():
    compile(frequencia._INVOLUCRO.format(alvo="nova.wsgi.x", dados="/tmp/d",
                                         pacote="nova"), "involucro", "exec")
    compile(frequencia._EXPORTAR.format(dados="/tmp/d"), "exportar", "exec")


def _funcao(nome: str, ifs: int, extras: int) -> str:
    """Código de uma função com `ifs` desvios e `ifs + extras` instruções."""
    corpo = [f"    if x == {i}:\n        x += {i}" for i in range(ifs)]
    corpo += [f"    y{i} = x" for i in range(extras)]
    return f"def {nome}(x):\n" + "\n".join(corpo) + "\n    return x\n"


def test_ranking_faixa_de_chamadas_tamanho_e_complexidade(tmp_path):
    import json
    from types import SimpleNamespace
    from stacksmell.profiling.estatico import caracterizar_estatico

    fonte = "\n\n".join([
        _funcao("apoio_pequena", 4, 0),
        _funcao("rara_complexa", 8, 6),
        _funcao("usada_simples", 3, 8),
        _funcao("usada_complexa", 8, 3),
    ])
    ws = SimpleNamespace(buscar=lambda padrao, subdir: ["pkg/m.py"],
                         ler=lambda rel: fonte)
    perfis = tmp_path / "profiles"
    perfis.mkdir()
    (perfis / "chamadas_mod.json").write_text(json.dumps({"funcoes": [
        {"arquivo": "pkg/m.py", "funcao": f, "por_requisicao": n}
        for f, n in (("apoio_pequena", 42), ("rara_complexa", 0.5),
                     ("usada_simples", 5), ("usada_complexa", 2))]}))
    mod = SimpleNamespace(pacote="pkg", areas_quentes=["pkg"], areas_frias=[])
    cfg = SimpleNamespace(dir_profiles=perfis, modulo=lambda nome: mod)

    alvos, _ = caracterizar_estatico(cfg, "mod", ws)
    assert [a.funcao for a in alvos] == ["usada_complexa", "usada_simples"]
    assert alvos[0].chamadas_req == 2


def test_resumir_por_operacao_do_rally():
    bruto = {"requisicoes": 140, "funcoes": [
        {"arquivo": "k/a.py", "linha": 1, "funcao": "issue_token", "chamadas": 50,
         "tempo_proprio_s": 0, "tempo_total_s": 0}]}
    f = frequencia.resumir(bruto, operacoes=10)[0]
    assert f["por_operacao"] == 5.0
    assert f["por_requisicao"] == round(50 / 140, 4)


def test_carga_mista_le_taxa_de_escrita():
    from stacksmell.config import _cargas
    c = _cargas({"baixo": {"rps": 2, "concorrencia": 4, "rps_escrita": 0.05,
                           "concorrencia_escrita": 4},
                 "so_escrita": {"rps": 0, "rps_escrita": 0.1},
                 "alto": {"rps": 5, "concorrencia": 8}})
    assert c["baixo"].rps_escrita == 0.05 and c["baixo"].concorrencia_escrita == 4
    assert c["so_escrita"].rps == 0 and c["so_escrita"].rps_escrita == 0.1
    assert c["alto"].rps_escrita is None


def test_resultado_misto_conta_sucesso_das_duas_tarefas(tmp_path):
    import json
    from stacksmell.analysis.consolidate import _ler_rally
    from stacksmell.workload.rally import ResultadoCarga
    r = ResultadoCarga(cenario="l", iteracoes=90, erros=0, duracoes=[0.2] * 90)
    r.escrita = ResultadoCarga(cenario="e", iteracoes=10, erros=5,
                               duracoes=[20.0] * 10)
    assert r.taxa_sucesso == 0.95
    assert r.resumo()["escrita"]["erros"] == 5

    def rel(n, dur, err):
        return {"tasks": [{"subtasks": [{"workloads": [{"data": [
            {"duration": dur, "error": ["x"] if i < err else [],
             "atomic_actions": []} for i in range(n)]}]}]}]}
    (tmp_path / "j.json").write_text(json.dumps(rel(90, 0.2, 0)))
    (tmp_path / "j_escrita.json").write_text(json.dumps(rel(10, 20.0, 5)))
    m = _ler_rally(str(tmp_path / "j.json"))
    assert m["iteracoes"] == 90 and m["iteracoes_escrita"] == 10
    assert m["lat_p50"] == 0.2 and m["lat_escrita_p50"] == 20.0
    assert m["taxa_sucesso"] == 0.95


def test_uuid_da_tarefa_e_nao_do_ambiente():
    from stacksmell.workload.rally import RallyDriver
    saida = ("Check health of the environment 'a7390e20-165d-47cb-9c86-0933f78d83ca'.\n"
             "Task b606d30e-9960-421d-ba1b-544e857a08d7 | Starting: Task validation.")
    assert RallyDriver._uuid(saida) == "b606d30e-9960-421d-ba1b-544e857a08d7"
