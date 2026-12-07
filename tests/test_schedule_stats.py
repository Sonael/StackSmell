"""Lista de rodadas e testes estatísticos."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stacksmell.analysis import stats
from stacksmell.models import RunSpec
from stacksmell.runner import schedule


def test_run_id_e_estavel_e_unico():
    a = RunSpec(patch_id="p", modulo="nova", smell_id="s", dose=5,
                localizacao="quente", carga="alto", repeticao=1,
                ordem="baseline_primeiro", bateria="principal")
    b = RunSpec(patch_id="p", modulo="nova", smell_id="s", dose=5,
                localizacao="quente", carga="alto", repeticao=2,
                ordem="injetado_primeiro", bateria="principal")
    assert a.run_id == a.run_id
    assert a.run_id != b.run_id


def test_ordem_alterna_por_repeticao():
    assert schedule._ordem(1) == "baseline_primeiro"
    assert schedule._ordem(2) == "injetado_primeiro"
    assert schedule._ordem(9) == "baseline_primeiro"


def test_metade_das_repeticoes_inverte():
    ordens = [schedule._ordem(r) for r in range(1, 11)]
    assert ordens.count("baseline_primeiro") == 5
    assert ordens.count("injetado_primeiro") == 5


def test_pendentes_pula_o_que_ja_rodou(tmp_path):
    specs = [RunSpec(patch_id="p", modulo="nova", smell_id="s", dose=5,
                     localizacao="quente", carga="alto", repeticao=r,
                     ordem=schedule._ordem(r), bateria="principal")
             for r in range(1, 6)]
    (tmp_path / f"run_{specs[0].run_id}.json").write_text("{}", encoding="utf-8")
    (tmp_path / f"run_{specs[3].run_id}.json").write_text("{}", encoding="utf-8")
    restantes = schedule.pendentes(specs, tmp_path)
    assert len(restantes) == 3
    assert specs[0] not in restantes and specs[3] not in restantes


def test_pendentes_refaz_rodada_descartada(tmp_path):
    specs = [RunSpec(patch_id="p", modulo="nova", smell_id="s", dose=5,
                     localizacao="quente", carga="alto", repeticao=r,
                     ordem=schedule._ordem(r), bateria="principal")
             for r in range(1, 4)]
    (tmp_path / f"run_{specs[0].run_id}.json").write_text(
        '{"status": "ok"}', encoding="utf-8")
    (tmp_path / f"run_{specs[1].run_id}.json").write_text(
        '{"status": "descartada"}', encoding="utf-8")
    restantes = schedule.pendentes(specs, tmp_path)
    assert restantes == [specs[1], specs[2]]


def _quadro(baseline, injetado):
    return pd.DataFrame({"lat_p95_baseline": baseline,
                         "lat_p95_injetado": injetado})


def test_diferenca_real_e_detectada():
    rng = np.random.default_rng(42)
    base = rng.normal(0.100, 0.004, 20)
    inj = base + 0.020 + rng.normal(0, 0.003, 20)
    t = stats.testar(_quadro(base, inj), "lat_p95")
    assert t is not None
    assert t.teste == "t pareado"
    assert t.significativo
    assert t.delta_medio > 0
    assert t.efeito_magnitude == "grande"


def test_diferenca_constante_nao_quebra_o_teste():
    """Com variância zero, os testes não dividem por zero."""
    base = np.full(12, 0.100)
    t = stats.testar(_quadro(base, base + 0.020), "lat_p95")
    assert t is not None
    assert t.significativo
    assert t.delta_medio == pytest.approx(0.020)
    assert "constante" in t.teste


def test_ausencia_de_diferenca_nao_da_falso_positivo():
    rng = np.random.default_rng(7)
    base = rng.normal(0.100, 0.004, 20)
    inj = rng.normal(0.100, 0.004, 20)
    t = stats.testar(_quadro(base, inj), "lat_p95")
    assert t is not None
    assert not t.significativo


def test_amostra_pequena_devolve_none():
    assert stats.testar(_quadro([0.1, 0.2], [0.1, 0.2]), "lat_p95") is None


def test_diferenca_nula_e_tratada():
    v = [0.1] * 10
    t = stats.testar(_quadro(v, v), "lat_p95")
    assert t is not None
    assert t.delta_medio == 0
    assert not t.significativo


def test_cliff_delta_extremos():
    a = np.array([5.0, 6, 7])
    b = np.array([1.0, 2, 3])
    assert stats.cliff_delta(a, b) == pytest.approx(1.0)
    assert stats.cliff_delta(b, a) == pytest.approx(-1.0)
    assert stats.cliff_delta(a, a) == pytest.approx(0.0)


def test_dose_resposta_recupera_a_inclinacao():
    rng = np.random.default_rng(3)
    dose = np.repeat([1, 5, 30], 8).astype(float)
    dcpu = 0.5 * dose + rng.normal(0, 0.5, len(dose))
    df = pd.DataFrame({"dose_efetiva": dose,
                       "cpu_proc_pct_media_delta": dcpu})
    r = stats.dose_resposta(df)
    assert "erro" not in r
    assert r["coeficiente"] == pytest.approx(0.5, abs=0.1)
    assert r["r2"] > 0.9


def test_dose_resposta_por_grupo_separa_smells_e_ignora_dose_unica():
    rng = np.random.default_rng(4)
    linhas = []
    for smell, inclinacao in (("long_method", 0.2), ("n_plus_one_query", 2.0)):
        for dose in (1.0, 5.0, 30.0):
            for _ in range(5):
                linhas.append({"modulo": "nova", "smell_id": smell,
                               "dose_efetiva": dose,
                               "cpu_proc_pct_media_delta":
                                   inclinacao * dose + rng.normal(0, 0.3)})
    for _ in range(5):
        linhas.append({"modulo": "nova", "smell_id": "dead_code",
                       "dose_efetiva": 5.0, "cpu_proc_pct_media_delta": 0.0})
    r = stats.dose_resposta_por_grupo(pd.DataFrame(linhas))
    por_smell = {g["smell_id"]: g for g in r["grupos"]}
    assert set(por_smell) == {"long_method", "n_plus_one_query"}
    assert por_smell["long_method"]["coeficiente"] == pytest.approx(0.2, abs=0.05)
    assert por_smell["n_plus_one_query"]["coeficiente"] == pytest.approx(2.0, abs=0.1)


def test_dose_resposta_por_grupo_sem_curva_da_erro():
    df = pd.DataFrame({"modulo": ["nova"] * 3, "smell_id": ["long_method"] * 3,
                       "dose_efetiva": [2.5] * 3,
                       "cpu_proc_pct_media_delta": [17.0, 18.0, 16.0]})
    r = stats.dose_resposta_por_grupo(df)
    assert "erro" in r and r["grupos"] == []


def test_deriva_compara_verificacao_com_baseline_e_nao_vira_delta():
    from stacksmell.analysis.consolidate import _calcular_deltas, _calcular_deriva
    df = pd.DataFrame({"cpu_proc_pct_media_baseline": [60.0, 80.0],
                       "cpu_proc_pct_media_injetado": [75.0, 90.0],
                       "cpu_proc_pct_media_verificacao": [63.0, 76.0],
                       "lat_p50_baseline": [0.28, 0.28],
                       "lat_p50_verificacao": [0.28, 0.29]})
    df = _calcular_deriva(_calcular_deltas(df))
    assert list(df["cpu_proc_pct_media_deriva_pct"]) == pytest.approx([5.0, -5.0])
    assert "lat_p50_deriva_pct" in df.columns
    assert not any(c.startswith("cpu_proc_pct_media_verificacao_delta")
                   for c in df.columns)

    e = stats.estabilidade(df).set_index("metrica")
    assert e.loc["cpu_proc_pct_media", "n"] == 2
    assert e.loc["cpu_proc_pct_media", "deriva_media_pct"] == pytest.approx(0.0)
    assert e.loc["cpu_proc_pct_media", "desvio_abs_max_pct"] == pytest.approx(5.0)


def test_propagacao_mede_o_outro_modulo(tmp_path):
    import dataclasses
    import json
    from stacksmell.analysis import consolidate
    from stacksmell.config import carregar

    from types import SimpleNamespace
    base = carregar()
    cfg = dataclasses.replace(base, dir_dados=tmp_path, baterias={
        **base.baterias, "propagacao": SimpleNamespace(medir_tambem=["nova"])})
    cfg.preparar_diretorios()

    class Prom:
        def disponivel(self):
            return True, "ok"

        def coletar_janela(self, grupos, inicio, fim):
            base = 40.0 if "nova-api" in grupos else 20.0
            fator = {"injetado": 1.1 if "nova-api" in grupos else 1.5}.get(inicio, 1.0)
            return {"cpu_proc_pct_media": base * fator,
                    "mem_proc_mb_media": 100.0}

    for rep in range(1, 4):
        reg = {"run_id": f"r{rep}", "status": "ok",
               "spec": {"bateria": "propagacao", "modulo": "keystone",
                        "smell_id": "nested_conditionals", "dose": 5,
                        "localizacao": "quente", "carga": "alto",
                        "repeticao": rep, "patch_id": "nao_existe"},
               "janelas": [{"rotulo": r, "inicio": r, "fim": r}
                           for r in ("baseline", "injetado", "verificacao")]}
        (cfg.dir_runs / f"run_r{rep}.json").write_text(json.dumps(reg))
    df = consolidate.consolidar(cfg, prom=Prom())

    assert "nova_cpu_proc_pct_media_delta_pct" in df.columns
    assert df["nova_cpu_proc_pct_media_delta_pct"].round(0).tolist() == [10.0] * 3
    assert df["cpu_proc_pct_media_delta_pct"].round(0).tolist() == [50.0] * 3

    testes = stats.por_configuracao(df)
    assert "nova_cpu_proc_pct_media" in set(testes["metrica"])


def test_mysql_e_journald_medidos_em_toda_rodada(tmp_path):
    import dataclasses
    import json
    from stacksmell.analysis import consolidate
    from stacksmell.config import carregar

    base = carregar()
    assert set(base.grupos_compartilhados) == {"mysql", "journald"}
    cfg = dataclasses.replace(base, dir_dados=tmp_path)
    cfg.preparar_diretorios()

    class Prom:
        def disponivel(self):
            return True, "ok"

        def coletar_janela(self, grupos, inicio, fim):
            escrita = {"journald": 1000.0, "mysql": 500.0}.get(grupos[0], 0.0)
            if inicio == "injetado" and grupos == ["journald"]:
                escrita *= 3
            return {"cpu_proc_pct_media": 10.0, "io_escrita_bps_media": escrita}

    for rep in range(1, 4):
        reg = {"run_id": f"r{rep}", "status": "ok",
               "spec": {"bateria": "fatorial", "modulo": "nova",
                        "smell_id": "excessive_logging", "dose": 10,
                        "localizacao": "quente", "carga": "alto",
                        "repeticao": rep, "patch_id": "nao_existe"},
               "janelas": [{"rotulo": r, "inicio": r, "fim": r}
                           for r in ("baseline", "injetado", "verificacao")]}
        (cfg.dir_runs / f"run_r{rep}.json").write_text(json.dumps(reg))
    df = consolidate.consolidar(cfg, prom=Prom())

    assert df["journald_io_escrita_bps_media_delta_pct"].tolist() == [200.0] * 3
    assert df["mysql_io_escrita_bps_media_delta_pct"].tolist() == [0.0] * 3
    testes = stats.por_configuracao(df)
    assert {"journald_io_escrita_bps_media",
            "mysql_io_escrita_bps_media"} <= set(testes["metrica"])


def test_estabilidade_sem_verificacao_fica_vazia():
    df = pd.DataFrame({"cpu_proc_pct_media_baseline": [60.0]})
    assert stats.estabilidade(df).empty


def _ruido(metrica, delta_pct, significativo=True, magnitude="grande"):
    return {"smell_id": "__sem_patch__", "metrica": metrica, "n": 10,
            "delta_pct": delta_pct, "p_valor": 0.01,
            "significativo": significativo, "efeito_magnitude": magnitude}


def test_controle_ruido_ignora_diferenca_minuscula_mesmo_significativa():
    testes = pd.DataFrame([_ruido("mem_proc_mb_media", -0.06),
                           _ruido("cpu_proc_pct_media", 0.3, False, "pequeno")])
    r = stats.checar_controle_ruido(testes)
    assert r["status"] == "ok"
    assert len(r["tabela"]) == 2


def test_controle_ruido_alerta_com_diferenca_real():
    testes = pd.DataFrame([_ruido("cpu_proc_pct_media", 4.0)])
    r = stats.checar_controle_ruido(testes)
    assert r["status"] == "ALERTA" and r["metricas"] == ["cpu_proc_pct_media"]


def test_controle_ruido_p99_e_so_informacao():
    testes = pd.DataFrame([_ruido("lat_p99", 9.7),
                           _ruido("cpu_proc_pct_media", 0.3, False, "pequeno")])
    assert stats.checar_controle_ruido(testes)["status"] == "ok"


def test_controle_ruido_sem_rodadas():
    testes = pd.DataFrame([_ruido("cpu_proc_pct_media", 4.0) | {"smell_id": "x"}])
    assert stats.checar_controle_ruido(testes)["status"] == "controle nao executado"


def test_controle_negativo_alerta_quando_da_significativo():
    testes = pd.DataFrame([
        {"smell_id": "commented_out_code", "metrica": "lat_p95",
         "significativo": True, "efeito_magnitude": "grande"},
    ])
    r = stats.checar_controle_negativo(testes)
    assert r["status"] == "ALERTA"
    assert "lat_p95" in r["metricas"]


def test_controle_negativo_ok_quando_limpo():
    testes = pd.DataFrame([
        {"smell_id": "commented_out_code", "metrica": "lat_p95",
         "significativo": False, "efeito_magnitude": "desprezivel"},
    ])
    assert stats.checar_controle_negativo(testes)["status"] == "ok"


def _fatorial(efeito_smell, efeito_carga, interacao, *, n=30, ruido=1.0,
              cauda=False, semente=1):
    """Dados de oito smells e duas cargas, com n rodadas por cenário."""
    rng = np.random.default_rng(semente)
    linhas = []
    for i, s in enumerate(f"s{k}" for k in range(8)):
        for carga in ("baixo", "alto"):
            base = efeito_smell * i + efeito_carga * (carga == "alto") \
                + interacao * i * (carga == "alto")
            e = (rng.standard_t(2, n) if cauda else rng.normal(0, 1, n)) * ruido
            for v in base + e:
                linhas.append({"smell_id": s, "carga": carga,
                               "cpu_proc_pct_media_delta_pct": v})
    return pd.DataFrame(linhas)


def test_anova_acha_efeitos_que_existem_e_nao_inventa_interacao():
    r = stats.anova_fatorial(_fatorial(1.0, 3.0, 0.0),
                             metrica="cpu_proc_pct_media")
    assert r["metodo"] == "ANOVA"
    assert r["efeitos"]["smell"]["significativo"]
    assert r["efeitos"]["carga"]["significativo"]
    assert not r["efeitos"]["smell:carga"]["significativo"]
    assert r["efeitos"]["smell"]["gl"] == 7 and r["efeitos"]["carga"]["gl"] == 1


def test_anova_acha_interacao():
    r = stats.anova_fatorial(_fatorial(0.0, 0.0, 1.0),
                             metrica="cpu_proc_pct_media")
    assert r["efeitos"]["smell:carga"]["significativo"]


def test_anova_usa_art_com_cauda_pesada():
    r = stats.anova_fatorial(_fatorial(0.0, 3.0, 0.0, cauda=True),
                             metrica="cpu_proc_pct_media")
    assert r["metodo"].startswith("ART")
    assert r["efeitos"]["carga"]["significativo"]
    assert not r["efeitos"]["smell"]["significativo"]


def test_anova_recusa_fatorial_incompleto():
    df = _fatorial(1.0, 3.0, 0.0)
    df = df[df["carga"] == "alto"]
    r = stats.anova_fatorial(df, metrica="cpu_proc_pct_media")
    assert "erro" in r


def test_anova_bate_com_soma_de_quadrados_classica():
    df = _fatorial(1.0, 3.0, 0.5, n=5)
    y = df["cpu_proc_pct_media_delta_pct"]
    gm = y.mean()
    sq_carga = sum(len(g) * (g.mean() - gm) ** 2
                  for _, g in df.groupby("carga")["cpu_proc_pct_media_delta_pct"])
    r = stats.anova_fatorial(df, metrica="cpu_proc_pct_media")
    if r["metodo"] == "ANOVA":
        assert r["efeitos"]["carga"]["sq"] == pytest.approx(sq_carga, rel=1e-9)


def test_anova_por_grupo_um_por_modulo():
    a = _fatorial(1.0, 3.0, 0.0).assign(modulo="nova")
    b = _fatorial(0.0, 0.0, 0.0, semente=2).assign(modulo="keystone")
    r = stats.anova_por_grupo(pd.concat([a, b]), metricas=["cpu_proc_pct_media"])
    assert set(r["modulo"]) == {"nova", "keystone"}
    assert set(r["efeito"]) == {"smell", "carga", "smell:carga"}
