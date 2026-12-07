"""Execução de uma rodada.

    volta ao código original, reinicia os serviços e aquece
    janela A: carga e coleta
    troca o estado do código, reinicia e aquece
    janela B: mesma carga
    volta ao código original, reinicia e roda a janela de verificação

Em metade das repetições, a janela com o smell vem primeiro. São gravados só os horários das
janelas. As métricas ficam no Prometheus e nos relatórios do Rally.
"""

from __future__ import annotations

import shlex
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import cleanup
from ..agent.store import PatchStore
from ..config import Config
from ..log import get
from ..models import Janela, RunRecord, RunSpec, agora_iso
from ..remote import Remote
from ..workload import RallyDriver, RallyError, ResultadoCarga

log = get("stacksmell.runner")

SEM_PATCH = "__sem_patch__"

ASSENTAMENTO_S = 12


class RodadaDescartada(RuntimeError):
    """A rodada não atendeu a um critério do ambiente e será refeita."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


class EtapaInterrompida(RuntimeError):
    """Problema do ambiente que exige parar a execução, como disco cheio."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


@dataclass
class _Fase:
    rotulo: str
    aplicar_patch: bool


class Runner:
    """Executa as rodadas na máquina alvo."""

    def __init__(self, cfg: Config, remote: Remote, rally: RallyDriver,
                 store: PatchStore):
        self.cfg = cfg
        self.remote = remote
        self.rally = rally
        self.store = store

    def executar(self, spec: RunSpec) -> RunRecord:
        """Executa uma rodada e devolve o registro dela."""
        mod = self.cfg.modulo(spec.modulo)
        registro = RunRecord(run_id=spec.run_id, spec=spec.to_dict())
        controle = spec.patch_id == SEM_PATCH
        diff = "" if controle else self.store.carregar_diff(spec.patch_id)

        log.info("=" * 78)
        log.info("rodada %s | %s | carga=%s | rep=%d | %s",
                 spec.run_id, spec.patch_id, spec.carga, spec.repeticao,
                 spec.ordem)

        try:
            self._pre_voo(spec, mod, registro)
            registro.commit_base = self.remote.git_head(mod.repo_remoto)

            primeiro_injetado = spec.ordem == "injetado_primeiro"
            fases = [
                _Fase("injetado" if primeiro_injetado else "baseline",
                      primeiro_injetado and not controle),
                _Fase("baseline" if primeiro_injetado else "injetado",
                      (not primeiro_injetado) and not controle),
            ]

            cargas: dict[str, ResultadoCarga] = {}
            for fase in fases:
                self._preparar(spec, mod, diff, aplicar=fase.aplicar_patch)
                janela, resultado = self._medir(spec, mod, fase.rotulo,
                                                self.cfg.janela_s)
                registro.janelas.append(janela)
                cargas[fase.rotulo] = resultado
                self._checar_sla(resultado, fase.rotulo)

            self._preparar(spec, mod, diff, aplicar=False)
            janela_v, carga_v = self._medir(spec, mod, "verificacao",
                                            self.cfg.verificacao_s)
            registro.janelas.append(janela_v)
            self._checar_retorno(cargas["baseline"], carga_v, registro)

            if cleanup.amostrar_avisos(spec.run_id, self.cfg.avisos_log_a_cada):
                try:
                    registro.avisos_log = cleanup.contar_avisos_log(
                        self.remote, registro.janelas, mod.servicos)
                    log.info("avisos/erros nos logs por janela: %s",
                             {k: (v["avisos"], v["erros"])
                              for k, v in registro.avisos_log.items()})
                except Exception as e:  # noqa: BLE001
                    log.warning("nao foi possivel contar os avisos dos logs: %s", e)

            registro.status = "ok"
            log.info("rodada %s concluida", spec.run_id)

        except RodadaDescartada as e:
            registro.status = "descartada"
            registro.motivo_descarte = e.motivo
            log.warning("rodada %s DESCARTADA: %s", spec.run_id, e.motivo)
            self._guardar_log(mod, registro)
            self._restaurar(mod)

        except EtapaInterrompida:
            self._restaurar(mod)
            raise

        except Exception as e:
            registro.status = "descartada"
            registro.motivo_descarte = f"{type(e).__name__}: {e}"
            log.exception("rodada %s falhou", spec.run_id)
            self._guardar_log(mod, registro)
            self._restaurar(mod)

        registro.terminada_em = agora_iso()
        self._gravar(registro)
        return registro

    def _pre_voo(self, spec: RunSpec, mod, registro: RunRecord) -> None:
        ok, msg = cleanup.verificar_disco(self.cfg, self.remote)
        if not ok:
            raise EtapaInterrompida(msg)

        rel = cleanup.limpar(self.cfg, modulos=[spec.modulo])
        if rel.erros:
            log.warning("limpeza com erros: %s", rel.erros[:3])

        try:
            log.info("banco do nova: %s", cleanup.limpar_banco_nova(self.remote))
        except Exception as e:
            raise RodadaDescartada(f"limpeza do banco do nova falhou: {e}") from e

        registro.estado = cleanup.estado_ambiente(self.remote)
        log.info("estado da maquina alvo: %s", registro.estado)
        ok, msg = cleanup.verificar_memoria(self.cfg, registro.estado)
        if not ok:
            raise EtapaInterrompida(msg)

        self.remote.git_restaurar(mod.repo_remoto)
        limpo, sujo = self.remote.git_limpo(mod.repo_remoto)
        if not limpo:
            raise RodadaDescartada(
                f"repositorio de {spec.modulo} nao ficou limpo: {sujo[:300]}")

    def _preparar(self, spec: RunSpec, mod, diff: str, *,
                  aplicar: bool) -> None:
        """Deixa o repositório no estado pedido, reinicia os serviços e aquece."""
        self.remote.git_restaurar(mod.repo_remoto)

        if aplicar:
            r = self.remote.git_aplicar(mod.repo_remoto, diff)
            if not r.ok:
                raise RodadaDescartada(
                    f"git apply falhou na VM: {r.err.strip()[:300]}")

        self.remote.limpar_pycache(mod.repo_remoto)
        self.remote.systemctl_restart(mod.servicos)

        ativo, msg = self.remote.esperar_servicos(
            mod.servicos, timeout=self.cfg.timeout_servico_s)
        if not ativo:
            raise RodadaDescartada(msg)

        if not self._smoke(mod):
            raise RodadaDescartada(f"smoke test falhou apos restart ({mod.smoke})")

        time.sleep(ASSENTAMENTO_S)

        log.info("aquecimento de %ds (descartado)", self.cfg.aquecimento_s)
        self._aquecer(mod, spec)

    def reiniciar_maquina(self, modulo: str, aquecimento_s: int = 300) -> None:
        """Reinicia a máquina alvo, espera o DevStack voltar e aquece com a carga alta."""
        if not reiniciar_vm(self.remote, espera_s=900):
            raise EtapaInterrompida("a maquina alvo nao voltou do reinicio programado")
        cmd = ("systemctl list-units 'devstack@*' --all --no-legend --plain "
               "| grep -vc running; cut -d' ' -f1 /proc/loadavg")
        limite = time.time() + 900
        while True:
            try:
                parado, carga = self.remote.run(cmd, timeout=30).out.split()[:2]
                if int(parado) == 0 and float(carga) < 3:
                    break
            except Exception:  # noqa: BLE001
                pass
            if time.time() > limite:
                raise EtapaInterrompida("o DevStack nao assentou em 15 min apos o reinicio")
            time.sleep(10)
        mod = self.cfg.modulo(modulo)
        if not self._smoke(mod):
            raise EtapaInterrompida(f"a API de {modulo} nao respondeu apos o reinicio")
        log.info("maquina alvo de volta; aquecimento pos-reinicio de %ds (descartado)",
                 aquecimento_s)
        try:
            self.rally.executar(mod, self.cfg.carga(modulo, "alto"), aquecimento_s,
                                rotulo=f"pos_reinicio_{int(time.time())}")
        except Exception as e:  # noqa: BLE001
            log.warning("aquecimento pos-reinicio falhou (seguindo): %s: %s",
                        type(e).__name__, str(e)[:150])

    def preparar_retomada(self, modulo: str) -> bool:
        """Reinicia a máquina alvo antes da primeira rodada se a memória livre estiver baixa."""
        estado = cleanup.estado_ambiente(self.remote)
        livre = estado.get("MemAvailable_mb")
        if livre is None:
            log.warning("memoria da maquina alvo nao medida no inicio; sem reinicio")
            return False
        if livre / 1024 >= self.cfg.memoria_retomada_min_gb:
            log.info("memoria livre no inicio: %.1f GB (minimo para comecar sem "
                     "reiniciar: %.1f GB)", livre / 1024, self.cfg.memoria_retomada_min_gb)
            return False
        log.warning("memoria livre no inicio: %.1f GB, abaixo de %.1f GB (kernel "
                    "com %s MB presos): reiniciando a maquina alvo antes da 1a rodada",
                    livre / 1024, self.cfg.memoria_retomada_min_gb,
                    estado.get("SUnreclaim_mb", "?"))
        self.reiniciar_maquina(modulo)
        return True

    def _aquecer(self, mod, spec: RunSpec) -> None:
        carga = self.cfg.carga(mod.nome, spec.carga)
        try:
            self.rally.executar(mod, carga, self.cfg.aquecimento_s,
                                rotulo=f"warmup_{spec.run_id}")
        except Exception as e:
            log.warning("aquecimento falhou (seguindo mesmo assim): %s: %s",
                        type(e).__name__, str(e)[:150])

    def _medir(self, spec: RunSpec, mod, rotulo: str,
               duracao: int) -> tuple[Janela, ResultadoCarga]:
        inicio = _agora()
        log.info("JANELA %s — %ds", rotulo.upper(), duracao)
        try:
            resultado = self.rally.executar(
                mod, self.cfg.carga(mod.nome, spec.carga), duracao,
                rotulo=f"{spec.run_id}_{rotulo}")
        except RallyError as e:
            raise RodadaDescartada(f"carga falhou na janela {rotulo}: {e}")
        fim = _agora()

        janela = Janela(rotulo=rotulo, inicio=inicio, fim=fim,
                        rally_report=resultado.relatorio)
        return janela, resultado

    def _checar_sla(self, resultado: ResultadoCarga, rotulo: str) -> None:
        minimo = self.cfg.sla.get("taxa_sucesso_min", 0.95)
        if resultado.iteracoes == 0:
            raise RodadaDescartada(f"janela {rotulo}: nenhuma requisicao completou")
        if resultado.taxa_sucesso < minimo:
            raise RodadaDescartada(
                f"janela {rotulo}: taxa de sucesso {resultado.taxa_sucesso:.3f} "
                f"abaixo do minimo {minimo}")

    def _checar_retorno(self, baseline: ResultadoCarga,
                        verificacao: ResultadoCarga,
                        registro: RunRecord) -> None:
        """Registra a diferença entre a janela de verificação e a janela sem o smell."""
        p_base = baseline.percentis().get("lat_p50")
        p_ver = verificacao.percentis().get("lat_p50")
        if not p_base or not p_ver:
            return
        desvio = abs(p_ver - p_base) / p_base
        registro.desvio_verificacao = round(desvio, 4)
        log.info("retorno ao baseline: p50 %.4f -> %.4f (desvio %.1f%%, "
                 "registrado como diagnostico; nao descarta)",
                 p_base, p_ver, desvio * 100)

    def _smoke(self, mod, tentativas: int = 8, espera_s: int = 5) -> bool:
        """Repete uma requisição até a API do módulo responder."""
        import openstack
        env = self.cfg.openstack.as_env()
        servico, recurso = mod.smoke.split(".", 1)
        ultimo = ""
        for i in range(1, tentativas + 1):
            try:
                conn = openstack.connect(
                    auth_url=env["OS_AUTH_URL"], username=env["OS_USERNAME"],
                    password=env["OS_PASSWORD"],
                    project_name=env["OS_PROJECT_NAME"],
                    user_domain_id=env["OS_USER_DOMAIN_ID"],
                    project_domain_id=env["OS_PROJECT_DOMAIN_ID"],
                    region_name=env["OS_REGION_NAME"])
                list(getattr(getattr(conn, servico), recurso)())
                if i > 1:
                    log.info("smoke ok na tentativa %d (API levou a assentar)", i)
                return True
            except Exception as e:
                ultimo = f"{type(e).__name__}: {e}"
                if i < tentativas:
                    time.sleep(espera_s)
        log.warning("smoke test falhou apos %d tentativas: %s",
                    tentativas, ultimo[:200])
        return False

    def _restaurar(self, mod) -> None:
        try:
            self.remote.git_restaurar(mod.repo_remoto)
            self.remote.limpar_pycache(mod.repo_remoto)
            self.remote.systemctl_restart(mod.servicos)
        except Exception as e:
            log.error("falha ao restaurar o ambiente: %s", e)

    def _guardar_log(self, mod, registro: RunRecord) -> None:
        """Copia o log dos serviços do módulo de uma rodada descartada."""
        inicio = datetime.fromisoformat(registro.iniciada_em).astimezone(timezone.utc)
        desde = inicio.strftime("%Y-%m-%d %H:%M:%S UTC")
        unidades = " ".join(f"-u {shlex.quote(s)}" for s in mod.servicos)
        remoto = f"/tmp/sb_log_{registro.run_id}.gz"
        destino = (self.cfg.dir_logs / "descartadas"
                   / f"{registro.run_id}_{inicio:%Y-%m-%d_%H-%M}.log.gz")
        try:
            self.remote.run(
                f"sudo -n journalctl {unidades} --since {shlex.quote(desde)} "
                f"-o short-iso --no-pager | gzip -c > {remoto}",
                timeout=300, check=True)
            destino.parent.mkdir(parents=True, exist_ok=True)
            self.remote.baixar(remoto, destino)
            log.info("log da rodada guardado em %s", destino)
        except Exception as e:
            log.warning("nao foi possivel guardar o log da rodada: %s", e)
        finally:
            try:
                self.remote.run(f"rm -f {remoto}")
            except Exception:
                pass

    def _gravar(self, registro: RunRecord) -> Path:
        destino = self.cfg.dir_runs / f"run_{registro.run_id}.json"
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists():
            hist = self.cfg.dir_runs / "descartadas"
            hist.mkdir(exist_ok=True)
            n = len(list(hist.glob(f"run_{registro.run_id}_*.json"))) + 1
            destino.rename(hist / f"run_{registro.run_id}_{n}.json")
        destino.write_text(registro.to_json(), encoding="utf-8")
        return destino


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def reiniciar_vm(remote: Remote, espera_s: int = 180) -> bool:
    """Reinicia a máquina alvo e espera ela voltar."""
    log.info("reiniciando a VM")
    try:
        remote.sudo("shutdown -r now", timeout=15)
    except Exception:
        pass
    remote.fechar()
    time.sleep(30)

    limite = time.time() + espera_s
    while time.time() < limite:
        try:
            remote.conectar()
            remote.run("true", timeout=10, check=True)
            log.info("VM de volta")
            time.sleep(45)
            return True
        except Exception:
            time.sleep(10)
    log.error("VM nao voltou em %ds", espera_s)
    return False
