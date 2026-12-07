"""Contagem de avisos e erros dos logs dos serviços em cada janela."""

from types import SimpleNamespace

from stacksmell.runner import cleanup

L = "2026-11-10T06:00:01+0000 openstack-a devstack@{u}.service[123]: {m}"


def test_resumo_separa_erros_avisos_e_tracebacks():
    texto = "\n".join([
        L.format(u="n-api", m="WARNING nova.api [-] algo"),
        L.format(u="n-api", m="ERROR nova.api [-] falhou"),
        L.format(u="n-api", m="Traceback (most recent call last):"),
        L.format(u="n-cpu", m="CRITICAL nova [-] parou"),
        "",
    ])
    r = cleanup.resumir_avisos(texto)
    assert (r["erros"], r["avisos"], r["tracebacks"]) == (2, 1, 1)
    assert r["por_servico"]["devstack@n-api.service"] == {"erros": 1, "avisos": 1}
    assert r["por_servico"]["devstack@n-cpu.service"] == {"erros": 1, "avisos": 0}
    assert r["truncado"] is False


def test_saida_vazia_e_limite():
    assert cleanup.resumir_avisos("")["erros"] == 0
    texto = "\n".join(L.format(u="n-api", m="WARNING x") for _ in range(5))
    assert cleanup.resumir_avisos(texto, limite=5)["truncado"] is True


def test_contagem_por_janela_filtra_texto_com_limite_de_tempo():
    comandos = []

    class Remote:
        def run(self, cmd, **kw):
            comandos.append(cmd)
            return SimpleNamespace(out=L.format(u="n-api", m="WARNING w"), rc=0)

    jan = [SimpleNamespace(rotulo="baseline", inicio="2026-11-10T06:06:24+00:00",
                           fim="2026-11-10T06:09:30+00:00")]
    r = cleanup.contar_avisos_log(Remote(), jan, ["devstack@n-api.service"])
    assert r["baseline"]["avisos"] == 1 and r["baseline"]["rc"] == 0
    c = comandos[0]
    assert c.startswith("timeout 30 ") and "-u devstack@n-api.service" in c
    assert "--since '2026-11-10 06:06:24 UTC'" in c and "-p warning" not in c


def test_amostragem_pelo_id():
    ids = [f"{i:012x}" for i in range(1000)]
    assert sum(cleanup.amostrar_avisos(i, 10) for i in ids) == 100
    assert not any(cleanup.amostrar_avisos(i, 0) for i in ids)
    assert all(cleanup.amostrar_avisos(i, 1) for i in ids)
