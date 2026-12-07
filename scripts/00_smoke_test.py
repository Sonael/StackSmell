#!/usr/bin/env python3
"""Verificação do ambiente antes do experimento.

Confere cada componente de que o experimento depende e diz o que falta. Com --patch-falso, executa
o ciclo de uma rodada com um patch que só acrescenta uma linha em branco.

    python scripts/00_smoke_test.py
    python scripts/00_smoke_test.py --patch-falso --modulo nova
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stacksmell import catalog, log as slog  # noqa: E402
from stacksmell.config import carregar  # noqa: E402

OK, FALHA, AVISO = "  [ok]   ", "  [FALHA]", "  [aviso]"


class Verificador:
    def __init__(self):
        self.falhas = 0
        self.avisos = 0

    def ok(self, titulo: str, detalhe: str = "") -> None:
        print(f"{OK} {titulo}" + (f" — {detalhe}" if detalhe else ""))

    def falha(self, titulo: str, detalhe: str) -> None:
        self.falhas += 1
        print(f"{FALHA} {titulo} — {detalhe}")

    def aviso(self, titulo: str, detalhe: str) -> None:
        self.avisos += 1
        print(f"{AVISO} {titulo} — {detalhe}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--patch-falso", action="store_true",
                   help="roda o ciclo completo da Etapa 3 com um patch inofensivo")
    p.add_argument("--modulo", default="nova")
    args = p.parse_args()

    v = Verificador()
    print("\n=== stacksmell — teste de fumaca ===\n")

    try:
        cfg = carregar()
        cfg.preparar_diretorios()
        v.ok("configuracao", f"{len(cfg.modulos)} modulo(s), "
                             f"{len(cfg.baterias)} bateria(s)")
    except Exception as e:
        v.falha("configuracao", str(e))
        return 1

    slog.setup("smoke", cfg.dir_logs)

    try:
        cat = catalog.carregar(cfg.raiz / "config" / "catalog")
        controles = [s.id for s in cat.controles_negativos()]
        v.ok("catalogo de smells",
             f"{len(cat)} entradas; controle negativo: "
             f"{', '.join(controles) or 'nenhum'}")
    except Exception as e:
        v.falha("catalogo de smells", str(e))

    try:
        from stacksmell import detectors
        amostra = "def f(x):\n    if x:\n        return 1\n    return 0\n"
        detectors.medir("radon_cc", amostra, "t.py", "f")
        v.ok("detectores", ", ".join(detectors.disponiveis()))
    except Exception as e:
        v.falha("detectores", str(e))

    try:
        from stacksmell.llm import criar
        cfg.llm.validar()
        llm = criar(cfg)
        r = llm.gerar_texto("Responda apenas: ok")
        v.ok("Gemini", f"{llm.modelo} respondeu em {r.duracao_s}s "
                       f"({r.tokens_saida} tokens)")
    except Exception as e:
        v.falha("Gemini", str(e))

    remote = None
    try:
        from stacksmell.remote import Remote
        cfg.ssh.validar()
        remote = Remote(cfg.ssh).conectar()
        uname = remote.run("uname -a", check=True).out.strip()
        v.ok("SSH", uname[:70])
    except Exception as e:
        v.aviso("SSH", f"{e}  (a VM ainda nao existe? tudo bem por enquanto)")

    if remote is not None:
        for nome in cfg.modulos:
            mod = cfg.modulo(nome)
            try:
                limpo, sujo = remote.git_limpo(mod.repo_remoto)
                head = remote.git_head(mod.repo_remoto)[:12]
                if limpo:
                    v.ok(f"repo {nome}", f"limpo em {head}")
                else:
                    v.falha(f"repo {nome}", f"sujo: {sujo.splitlines()[:3]}")
            except Exception as e:
                v.aviso(f"repo {nome}", str(e))

            inativos = [s for s in mod.servicos
                        if not remote.systemctl_ativo(s)]
            if inativos:
                v.aviso(f"servicos {nome}", f"inativos: {', '.join(inativos)}")
            else:
                v.ok(f"servicos {nome}", f"{len(mod.servicos)} ativo(s)")

        try:
            livre = remote.disco_livre_gb("/")
            (v.ok if livre >= cfg.disco_livre_min_gb else v.aviso)(
                "disco da VM", f"{livre:.1f} GB livres")
        except Exception as e:
            v.aviso("disco da VM", str(e))

        for porta, nome in ((9100, "node_exporter"), (9256, "process-exporter")):
            (v.ok if remote.porta_aberta(porta) else v.aviso)(
                nome, f"porta {porta}")

    try:
        from stacksmell.metrics import Prometheus
        prom = Prometheus(cfg.prometheus_url)
        disp, msg = prom.disponivel()
        (v.ok if disp else v.aviso)("Prometheus", cfg.prometheus_url
                                    if disp else f"{cfg.prometheus_url}: {msg}")
    except Exception as e:
        v.aviso("Prometheus", str(e))

    try:
        from stacksmell.workload import RallyDriver
        rally = RallyDriver(cfg)
        disp, msg = rally.disponivel()
        (v.ok if disp else v.aviso)("Rally", msg[:70] if disp else
                                    f"comando '{rally.comando}' nao respondeu")
    except Exception as e:
        v.aviso("Rally", str(e))

    try:
        from stacksmell.workspace import WorkspaceManager
        wm = WorkspaceManager(cfg.dir_trabalho, cfg.modulos)
        mod = cfg.modulo(args.modulo)
        caminho = cfg.dir_trabalho / args.modulo
        if (caminho / ".git").exists():
            ws = wm.get(args.modulo)
            v.ok(f"workspace {args.modulo}", f"{caminho} em {ws.head()[:12]}")
        else:
            v.aviso(f"workspace {args.modulo}",
                    f"ainda nao clonado (sera clonado de {mod.repo_url})")
    except Exception as e:
        v.aviso("workspace", str(e))

    if args.patch_falso:
        print("\n--- ciclo completo com patch falso ---")
        if remote is None:
            v.falha("patch falso", "precisa de conexao com a VM")
        else:
            try:
                _ciclo_falso(cfg, remote, args.modulo, v)
            except Exception as e:
                v.falha("patch falso", str(e))

    print(f"\n=== {v.falhas} falha(s), {v.avisos} aviso(s) ===")
    if v.falhas:
        print("Corrija as falhas antes de seguir para a Etapa 1.\n")
    elif v.avisos:
        print("Nenhuma falha. Os avisos sao esperados enquanto a VM e as "
              "ferramentas nao estiverem montadas.\n")
    else:
        print("Tudo pronto.\n")

    if remote is not None:
        remote.fechar()
    return 1 if v.falhas else 0


def _ciclo_falso(cfg, remote, modulo: str, v: Verificador) -> None:
    """Aplica um patch sem efeito, reinicia os serviços, confere e reverte."""
    mod = cfg.modulo(modulo)
    alvo = f"{mod.pacote}/__init__.py"
    diff = (f"--- a/{alvo}\n+++ b/{alvo}\n@@ -1,1 +1,2 @@\n"
            f" # stacksmell: teste de fumaca\n+\n")

    remote.git_restaurar(mod.repo_remoto)
    r = remote.git_aplicar(mod.repo_remoto, diff, so_verificar=True)
    if not r.ok:
        v.aviso("patch falso", "o diff sintetico nao encaixou; "
                               "o encanamento do git foi exercitado mesmo assim")
    remote.git_restaurar(mod.repo_remoto)

    remote.limpar_pycache(mod.repo_remoto)
    remote.systemctl_restart(mod.servicos)
    ativo, msg = remote.esperar_servicos(mod.servicos, cfg.timeout_servico_s)
    (v.ok if ativo else v.falha)("reinicio dos servicos",
                                 "todos ativos" if ativo else msg)

    limpo, sujo = remote.git_limpo(mod.repo_remoto)
    (v.ok if limpo else v.falha)("reversao", "repositorio limpo"
                                 if limpo else sujo[:200])


if __name__ == "__main__":
    raise SystemExit(main())
