"""Etapa 3: disco cheio interrompe a execução, e a rodada descartada guarda o log."""

from types import SimpleNamespace

import pytest

from stacksmell.models import RunSpec
from stacksmell.runner import run as runmod


class _RemoteFalso:
    def __init__(self):
        self.restaurado = False
        self.comandos = []

    def run(self, cmd, **kw):
        self.comandos.append(cmd)

    def baixar(self, remoto, local):
        open(local, "wb").write(b"log")

    def git_restaurar(self, repo):
        self.restaurado = True

    def limpar_pycache(self, repo):
        pass

    def systemctl_restart(self, servicos):
        pass


def _spec():
    return RunSpec(patch_id=runmod.SEM_PATCH, modulo="nova", smell_id="-",
                   dose=0, localizacao="quente", carga="baixo", repeticao=1,
                   ordem="baseline_primeiro", bateria="controle_ruido")


def test_disco_cheio_interrompe_sem_gravar(tmp_path, monkeypatch):
    monkeypatch.setattr(runmod.cleanup, "verificar_disco",
                        lambda cfg, remote: (False, "disco livre 4.0 GB abaixo do minimo 8 GB"))
    mod = SimpleNamespace(repo_remoto="/opt/stack/nova", servicos=[])
    cfg = SimpleNamespace(modulo=lambda nome: mod, dir_runs=tmp_path)
    remote = _RemoteFalso()
    runner = runmod.Runner(cfg, remote, rally=None, store=None)

    with pytest.raises(runmod.EtapaInterrompida, match="disco livre"):
        runner.executar(_spec())

    assert not list(tmp_path.glob("run_*.json"))
    assert remote.restaurado


def test_rodada_descartada_guarda_o_log(tmp_path, monkeypatch):
    mod = SimpleNamespace(repo_remoto="/opt/stack/nova",
                          servicos=["devstack@n-api.service", "devstack@n-cpu.service"])
    cfg = SimpleNamespace(modulo=lambda nome: mod, dir_runs=tmp_path / "runs",
                          dir_logs=tmp_path / "logs")
    remote = _RemoteFalso()
    runner = runmod.Runner(cfg, remote, rally=None, store=None)

    def pre_voo(spec, mod, registro):
        raise runmod.RodadaDescartada("taxa de sucesso 0.80 abaixo de 0.95")
    monkeypatch.setattr(runner, "_pre_voo", pre_voo)

    registro = runner.executar(_spec())

    assert registro.status == "descartada"
    logs = list((tmp_path / "logs" / "descartadas").glob(f"{registro.run_id}_*.log.gz"))
    assert len(logs) == 1
    journal = next(c for c in remote.comandos if "journalctl" in c)
    assert "-u devstack@n-api.service -u devstack@n-cpu.service" in journal
    assert "--since" in journal
    assert any(c.startswith("rm -f /tmp/sb_log_") for c in remote.comandos)
    assert (tmp_path / "runs" / f"run_{registro.run_id}.json").exists()


class _Saida:
    def __init__(self, out, rc=0):
        self.out, self.err, self.rc = out, "", rc


def test_estado_ambiente_e_memoria():
    from stacksmell.runner import cleanup

    saida = ("nova_instancias\t12\nnova_instancias_apagadas\t0\nneutron_portas\t37\n"
             "MemAvailable: 2097152\nSUnreclaim: 9351356\ndisco_livre_kb 27000000\n")
    remote = SimpleNamespace(run=lambda cmd, **kw: _Saida(saida))
    estado = cleanup.estado_ambiente(remote)
    assert estado["nova_instancias"] == 12 and estado["neutron_portas"] == 37
    assert estado["MemAvailable_mb"] == 2048 and estado["SUnreclaim_mb"] == 9132
    assert estado["disco_livre_mb"] == 26367

    cfg = SimpleNamespace(memoria_livre_min_gb=3)
    ok, msg = cleanup.verificar_memoria(cfg, estado)
    assert not ok and "memoria livre 2.0 GB" in msg
    ok, _ = cleanup.verificar_memoria(cfg, {"MemAvailable_mb": 8000})
    assert ok


def test_limpeza_do_banco_aceita_os_codigos_do_nova_manage():
    from stacksmell.runner import cleanup

    codigos = iter([1, 0])
    remote = SimpleNamespace(run=lambda cmd, **kw: _Saida("", next(codigos)))
    assert "archive rc=1" in cleanup.limpar_banco_nova(remote)

    codigos = iter([255, 0])
    remote = SimpleNamespace(run=lambda cmd, **kw: _Saida("", next(codigos)))
    with pytest.raises(RuntimeError, match="nova-manage falhou"):
        cleanup.limpar_banco_nova(remote)
