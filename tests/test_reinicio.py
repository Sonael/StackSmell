"""Reinício programado da máquina alvo."""

from types import SimpleNamespace

import pytest

from stacksmell.runner import run as runmod


class _Remote:
    def __init__(self, respostas):
        self.respostas = list(respostas)

    def run(self, cmd, **kw):
        return SimpleNamespace(out=self.respostas.pop(0) if self.respostas else "0\n0.5\n")


def _runner(remote, rally):
    cfg = SimpleNamespace(modulo=lambda n: SimpleNamespace(nome=n),
                          carga=lambda m, c: f"carga-{c}")
    r = runmod.Runner(cfg, remote, rally=rally, store=None)
    r._smoke = lambda mod: True
    return r


def test_espera_o_devstack_e_aquece(monkeypatch):
    monkeypatch.setattr(runmod, "reiniciar_vm", lambda remote, espera_s: True)
    monkeypatch.setattr(runmod.time, "sleep", lambda s: None)
    chamadas = []
    rally = SimpleNamespace(executar=lambda mod, carga, dur, rotulo: chamadas.append((carga, dur)))
    remote = _Remote(["3\n9.0\n", "0\n5.2\n", "0\n1.1\n"])
    _runner(remote, rally).reiniciar_maquina("nova")
    assert chamadas == [("carga-alto", 300)]
    assert remote.respostas == []


def _runner_retomada(monkeypatch, livre_mb):
    monkeypatch.setattr(runmod.cleanup, "estado_ambiente",
                        lambda remote: {"MemAvailable_mb": livre_mb, "SUnreclaim_mb": 9000})
    r = _runner(_Remote([]), rally=None)
    r.cfg.memoria_retomada_min_gb = 7
    reinicios = []
    r.reiniciar_maquina = lambda modulo: reinicios.append(modulo)
    return r, reinicios


def test_retomada_com_memoria_boa_nao_reinicia(monkeypatch):
    r, reinicios = _runner_retomada(monkeypatch, livre_mb=11 * 1024)
    assert r.preparar_retomada("nova") is False
    assert reinicios == []


def test_retomada_com_memoria_gasta_reinicia_antes(monkeypatch):
    r, reinicios = _runner_retomada(monkeypatch, livre_mb=int(2.5 * 1024))
    assert r.preparar_retomada("nova") is True
    assert reinicios == ["nova"]


def test_reinicio_conta_as_rodadas_ja_feitas_do_modulo():
    from stacksmell.runner.schedule import deve_reiniciar
    assert [i for i in range(1, 541) if deve_reiniciar(0, i, 100, 540 - i)] == [100, 200, 300, 400, 500]
    assert [i + 7 for i in range(1, 534) if deve_reiniciar(7, i, 100, 533 - i)] == [100, 200, 300, 400, 500]
    assert not deve_reiniciar(0, 100, 0, 5)
    assert not deve_reiniciar(0, 100, 100, 0)


def test_maquina_que_nao_volta_para_a_etapa(monkeypatch):
    monkeypatch.setattr(runmod, "reiniciar_vm", lambda remote, espera_s: False)
    with pytest.raises(runmod.EtapaInterrompida, match="nao voltou"):
        _runner(_Remote([]), rally=None).reiniciar_maquina("nova")
