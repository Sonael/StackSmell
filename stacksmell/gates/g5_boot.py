"""Portão `boot`: o serviço reinicia e responde com o código alterado."""

from __future__ import annotations

import time

from .base import Gate, GateContext
from ..log import get as get_log
from ..models import GateResult

log = get_log("stacksmell.gates")


class GateBoot(Gate):
    """Reinicia os serviços do módulo na máquina alvo e faz uma requisição."""
    nome = "boot"
    remoto = True

    def run(self, ctx: GateContext) -> GateResult:
        if ctx.remote is None:
            return self.ok("sem conexao com a VM; portao pulado", pulado=True)
        if not ctx.cfg.agente.boot_habilitado:
            return self.ok("portao desabilitado na configuracao", pulado=True)

        mod = ctx.cfg.modulo(ctx.patch.modulo)
        remote = ctx.remote

        try:
            remote.limpar_pycache(mod.repo_remoto)
            remote.systemctl_restart(mod.servicos)
        except Exception as e:
            return self.falha(
                f"falha ao reiniciar os servicos: {e}",
                "Os servicos do modulo nao puderam ser reiniciados com o "
                f"patch aplicado. Erro: {e}")

        ativo, msg = remote.esperar_servicos(mod.servicos,
                                             timeout=ctx.cfg.timeout_servico_s)
        if not ativo:
            diag = self._diagnostico(ctx, mod.servicos)
            return self.falha(
                f"servico nao subiu: {msg}",
                "Com o patch aplicado, o servico nao volta a ficar ativo. "
                "Isso costuma indicar erro em tempo de import.\n\n"
                f"{msg}\n\nUltimas linhas do journal:\n{diag}\n\n"
                "Refaca o patch sem introduzir imports novos nem dependencias "
                "circulares.",
                journal=diag)

        ok_smoke, detalhe = self._smoke(ctx, mod.smoke)
        if not ok_smoke:
            diag = self._diagnostico(ctx, mod.servicos)
            return self.falha(
                f"smoke test falhou: {detalhe}",
                "O servico esta ativo mas nao responde a uma requisicao "
                f"simples ({mod.smoke}). Detalhe: {detalhe}\n\n"
                f"Journal:\n{diag}")

        return self.ok(f"servicos ativos e {mod.smoke} respondeu",
                       smoke=mod.smoke)

    def _smoke(self, ctx: GateContext, alvo: str) -> tuple[bool, str]:
        """Faz uma requisição simples à API do módulo."""
        try:
            import openstack
        except ImportError:
            return True, "openstacksdk ausente; smoke pulado"

        env = ctx.cfg.openstack.as_env()
        try:
            conn = openstack.connect(
                auth_url=env["OS_AUTH_URL"],
                username=env["OS_USERNAME"],
                password=env["OS_PASSWORD"],
                project_name=env["OS_PROJECT_NAME"],
                user_domain_id=env["OS_USER_DOMAIN_ID"],
                project_domain_id=env["OS_PROJECT_DOMAIN_ID"],
                region_name=env["OS_REGION_NAME"],
            )
            servico, recurso = alvo.split(".", 1)
            proxy = getattr(conn, servico)
            inicio = time.time()
            list(getattr(proxy, recurso)())
            return True, f"{time.time() - inicio:.2f}s"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def _diagnostico(ctx: GateContext, servicos: list[str], n: int = 25) -> str:
        partes = []
        for s in servicos[:3]:
            r = ctx.remote.run(
                f"journalctl -u {s} -n {n} --no-pager 2>/dev/null | tail -{n}")
            if r.out.strip():
                partes.append(f"--- {s} ---\n{r.out.strip()[-1500:]}")
        return "\n".join(partes) or "(journal indisponivel)"
