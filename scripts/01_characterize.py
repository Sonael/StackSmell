#!/usr/bin/env python3
"""Etapa 1: escolha das funções que podem receber os smells.

    --estatico         ordena as funções pela complexidade ciclomática
    --cobertura        mede antes quais linhas a carga executa
    --frequencia       mede antes quantas vezes cada função roda por operação
    sem opção          usa a amostragem do py-spy
    --controle-ruido   executa rodadas sem patch, em que as duas janelas medem o mesmo código

Saída: data/profiles/hot_path_<modulo>.json.

    python scripts/01_characterize.py --estatico --cobertura --frequencia
    python scripts/01_characterize.py --modulo nova --estatico
    python scripts/01_characterize.py --controle-ruido --repeticoes 10
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stacksmell import log as slog, profiling  # noqa: E402
from stacksmell.agent.store import PatchStore  # noqa: E402
from stacksmell.config import carregar  # noqa: E402
from stacksmell.models import RunSpec  # noqa: E402
from stacksmell.remote import Remote  # noqa: E402
from stacksmell.runner import Runner  # noqa: E402
from stacksmell.workload import RallyDriver, criar_driver  # noqa: E402
from stacksmell.workspace import WorkspaceManager  # noqa: E402


def _relatar_adequacao(quentes, ws, log) -> None:
    """Mostra quantas funções candidatas servem para cada smell do catálogo."""
    from stacksmell import catalog
    from stacksmell.agent import prompt as P
    from stacksmell.config import RAIZ

    def ler(alvo):
        try:
            return P.fonte_da_funcao(ws.ler(alvo.arquivo), alvo.arquivo,
                                     alvo.funcao)
        except Exception:
            return None

    cat = catalog.carregar(RAIZ / "config" / "catalog")
    log.info("alvos adequados por smell (de %d quentes):", len(quentes))
    for smell in sorted(cat, key=lambda s: s.id):
        dose = min(smell.doses)
        aptos = profiling.filtrar(smell.id, quentes, ler, dose)
        nivel = log.info if aptos else log.warning
        nivel("  %-22s %3d alvo(s)  (dose minima %d)",
              smell.id, len(aptos), dose)


def caracterizar(cfg, remote, modulos: list[str], duracao: int,
                 rally: RallyDriver, log) -> None:
    wm = WorkspaceManager(cfg.dir_trabalho, cfg.modulos)

    import threading

    for modulo in modulos:
        mod = cfg.modulo(modulo)
        log.info("--- caracterizando %s ---", modulo)

        ws = None
        try:
            ws = wm.get(modulo, remote.git_head(mod.repo_remoto))
        except Exception as e:
            log.warning("workspace de %s indisponivel (%s): o caminho frio "
                        "nao sera montado", modulo, e)

        log.info("disparando carga por %ds enquanto o py-spy observa", duracao)

        def _carga():
            try:
                rally.executar(mod, cfg.carga(modulo, "alto"), duracao,
                               rotulo=f"profile_{modulo}")
            except Exception as e:
                log.warning("carga do profiling falhou: %s", e)

        thread = threading.Thread(target=_carga, daemon=True)
        thread.start()
        try:
            alvos, destino = profiling.caracterizar(cfg, remote, modulo,
                                                    duracao, ws=ws)
        except Exception as e:
            log.error("caracterizacao de %s falhou: %s", modulo, e)
            continue
        finally:
            thread.join(timeout=60)

        quentes = [a for a in alvos if a.localizacao == "quente"]
        frios = [a for a in alvos if a.localizacao == "frio"]

        log.info("top 10 do caminho quente de %s:", modulo)
        for a in quentes[:10]:
            log.info("  %5.2f%%  %s :: %s", a.pct_tempo, a.arquivo, a.funcao)
        log.info("%d alvo(s) de caminho frio para o grupo de controle",
                 len(frios))

        if ws is not None:
            _relatar_adequacao(quentes, ws, log)


def controle_ruido(cfg, remote, rally, modulo: str, repeticoes: int,
                   carga: str, log) -> None:
    """Executa rodadas sem patch, em que as duas janelas medem o mesmo código."""
    store = PatchStore(cfg.dir_patches)
    runner = Runner(cfg, remote, rally, store)

    log.info("controle de ruido: %d rodadas sem patch em %s (carga %s)",
             repeticoes, modulo, carga)
    ok = descartadas = 0
    for rep in range(1, repeticoes + 1):
        spec = RunSpec(patch_id="__sem_patch__", modulo=modulo,
                       smell_id="__sem_patch__", dose=0,
                       localizacao="quente", carga=carga, repeticao=rep,
                       ordem="baseline_primeiro" if rep % 2 else "injetado_primeiro",
                       bateria="controle_ruido")
        registro = runner.executar(spec)
        if registro.status == "ok":
            ok += 1
        else:
            descartadas += 1

    log.info("controle de ruido: %d validas, %d descartadas", ok, descartadas)
    log.info("Agora rode scripts/04_analyze.py --baterias controle_ruido "
             "e confirme que NENHUMA metrica deu diferenca significativa.")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--modulo", action="append", dest="modulos",
                   help="repetivel; padrao: todos do experiment.yaml")
    p.add_argument("--duracao", type=int, default=300,
                   help="segundos de amostragem do py-spy (padrao 300)")
    p.add_argument("--controle-ruido", action="store_true",
                   help="roda baseline contra baseline em vez do profiling")
    p.add_argument("--repeticoes", type=int, default=10)
    p.add_argument("--carga", default="alto")
    p.add_argument("--estatico", action="store_true",
                   help="seleciona alvos por complexidade estatica (recomendado "
                        "para os servicos eventlet do OpenStack, que o py-spy "
                        "nao enxerga)")
    p.add_argument("--cobertura", action="store_true",
                   help="com --estatico: antes mede com coverage.py quais "
                        "funcoes a carga executa (liga/desliga na VM)")
    p.add_argument("--duracao-cobertura", type=int, default=120,
                   help="segundos de carga sob cobertura por modulo (padrao 120)")
    p.add_argument("--cargas-cobertura",
                   help="cargas separadas por virgula (ex.: so_leitura,so_escrita): "
                        "a cobertura fica com as linhas executadas em TODAS "
                        "(carga mista: leitura e criacao)")
    p.add_argument("--chamadas-min", type=float, default=1.0,
                   help="com frequencia medida: minimo de chamadas por "
                        "operacao do Rally de um alvo quente (padrao 1)")
    p.add_argument("--chamadas-max", type=float, default=10.0,
                   help="maximo de chamadas por operacao (padrao 10): a "
                        "mesma faixa para todos os smells")
    p.add_argument("--tamanho-min", type=int, default=10,
                   help="minimo de instrucoes no corpo para caber a dose "
                        "maxima (padrao 10)")
    p.add_argument("--frequencia", action="store_true",
                   help="com --estatico: mede com o cProfile quantas vezes cada "
                        "funcao roda por operacao e prefere as MAIS USADAS "
                        "(liga/desliga na VM)")
    args = p.parse_args()

    cfg = carregar()
    cfg.preparar_diretorios()
    log = slog.setup("caracterizacao", cfg.dir_logs)

    modulos = args.modulos or list(cfg.modulos)

    if args.estatico:
        wm = WorkspaceManager(cfg.dir_trabalho, cfg.modulos)
        commits: dict[str, str] = {}
        try:
            with Remote(cfg.ssh) as remote:
                for m in modulos:
                    commits[m] = remote.git_head(cfg.modulo(m).repo_remoto)
                if args.cobertura or args.frequencia:
                    driver = criar_driver(cfg)
                    if getattr(driver, "local", True) is False:
                        driver.remote = remote
                    for m in modulos:
                        if args.cobertura:
                            profiling.medir_cobertura(
                                cfg, remote, driver, m, args.duracao_cobertura,
                                cargas=(args.cargas_cobertura.split(",")
                                        if args.cargas_cobertura else None))
                        if args.frequencia:
                            profiling.medir_frequencia(cfg, remote, driver, m,
                                                       args.duracao_cobertura)
        except Exception as e:
            if args.cobertura or args.frequencia:
                log.error("medicao na VM falhou (%s); abortando", e)
                return 1
            log.warning("VM indisponivel (%s): usando o clone local como esta", e)
        for m in modulos:
            ws = wm.get(m, commits.get(m))
            profiling.caracterizar_estatico(
                cfg, m, ws, chamadas_min=args.chamadas_min,
                chamadas_max=args.chamadas_max, tamanho_min=args.tamanho_min)
        return 0

    rally = RallyDriver(cfg)

    with Remote(cfg.ssh) as remote:
        if not rally.local:
            rally.remote = remote
        if args.controle_ruido:
            controle_ruido(cfg, remote, rally, modulos[0], args.repeticoes,
                           args.carga, log)
        else:
            caracterizar(cfg, remote, modulos, args.duracao, rally, log)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
