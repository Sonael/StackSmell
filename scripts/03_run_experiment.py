#!/usr/bin/env python3
"""Etapa 3: execução das rodadas, sem o modelo de linguagem.

Monta a lista de rodadas, embaralha e executa. A execução pode ser interrompida e retomada.

    python scripts/03_run_experiment.py --simular            # só planeja e estima o tempo
    python scripts/03_run_experiment.py
    python scripts/03_run_experiment.py --bateria fatorial
    python scripts/03_run_experiment.py --retomar
    python scripts/03_run_experiment.py --agenda data/agenda.json --retomar --modulo nova
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stacksmell import log as slog  # noqa: E402
from stacksmell.agent import PatchStore  # noqa: E402
from stacksmell.config import carregar  # noqa: E402
from stacksmell.remote import Remote  # noqa: E402
from stacksmell.runner import (EtapaInterrompida, Runner,  # noqa: E402
                               reiniciar_vm, schedule)
from stacksmell.workload import criar_driver  # noqa: E402

ALERTA = "ALERTA_ETAPA3.txt"
CODIGO_INTERROMPIDA = 3


def _alertar(cfg, motivo: str, rodada: str, log) -> None:
    destino = cfg.dir_dados / ALERTA
    destino.write_text(
        f"Etapa 3 PARADA em {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}\n"
        f"Motivo: {motivo}\n"
        f"Rodada em que parou (continua pendente): {rodada}\n"
        "Depois de resolver, retome com --retomar (este aviso vai para "
        "data/logs/ na retomada).\n",
        encoding="utf-8")
    log.error("=" * 70)
    log.error("ETAPA 3 PARADA: %s", motivo)
    log.error("aviso gravado em %s; retome com --retomar depois de resolver",
              destino)
    log.error("=" * 70)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bateria", action="append", dest="baterias",
                   help="repetivel; padrao: todas")
    p.add_argument("--semente", type=int,
                   help="fixa a ordem do sorteio (reprodutibilidade)")
    p.add_argument("--simular", action="store_true",
                   help="monta a agenda e mostra a estimativa, sem executar")
    p.add_argument("--retomar", action="store_true",
                   help="pula rodadas que ja tem registro em data/runs")
    p.add_argument("--agenda", type=Path,
                   help="reutiliza uma agenda salva em vez de montar outra")
    p.add_argument("--reiniciar-vm-a-cada", type=int, default=0,
                   help="reinicia a VM a cada N rodadas, espera o DevStack "
                        "assentar e aquece 5 min (padrao 0 = nunca)")
    p.add_argument("--reiniciar-antes", action="store_true",
                   help="reinicia a VM antes da 1a rodada quando o modulo ainda "
                        "nao tem nenhuma rodada feita")
    p.add_argument("--modulo", action="append", dest="modulos",
                   help="so rodadas deste modulo; repetivel")
    p.add_argument("--carga", action="append", dest="cargas",
                   help="so rodadas desta carga; repetivel")
    p.add_argument("--patch", action="append", dest="patches",
                   help="so rodadas deste patch_id (ex.: rodada de validacao); "
                        "repetivel")
    p.add_argument("--limite", type=int, default=0)
    p.add_argument("--max-descartes-seguidos", type=int, default=5,
                   help="para a Etapa 3 (e avisa) depois de N rodadas "
                        "descartadas em sequencia; 0 = nunca para")
    args = p.parse_args()

    cfg = carregar()
    cfg.preparar_diretorios()
    log = slog.setup("experimento", cfg.dir_logs)

    store = PatchStore(cfg.dir_patches)

    if args.agenda:
        rodadas = schedule.carregar(args.agenda)
        log.info("agenda carregada de %s (%d rodadas)", args.agenda, len(rodadas))
        agenda = None
    else:
        agenda = schedule.montar(cfg, store, baterias=args.baterias,
                                 semente=args.semente)
        rodadas = agenda.rodadas
        destino = cfg.dir_dados / "agenda.json"
        agenda.salvar(destino)
        log.info("semente do sorteio: %d (guarde para reproduzir a ordem)",
                 agenda.semente)

    antes = len(rodadas)
    if args.agenda and args.baterias:
        rodadas = [r for r in rodadas if r.bateria in args.baterias]
    if args.modulos:
        rodadas = [r for r in rodadas if r.modulo in args.modulos]
    if args.cargas:
        rodadas = [r for r in rodadas if r.carga in args.cargas]
    if args.patches:
        rodadas = [r for r in rodadas if r.patch_id in args.patches]
    if len(rodadas) != antes:
        log.info("recorte: %d de %d rodadas", len(rodadas), antes)

    ja_feitas = 0
    if args.retomar:
        antes = len(rodadas)
        rodadas = schedule.pendentes(rodadas, cfg.dir_runs)
        ja_feitas = antes - len(rodadas)
        log.info("retomando: %d de %d rodadas pendentes", len(rodadas), antes)

    if args.limite:
        rodadas = rodadas[:args.limite]

    por_rodada_s = (2 * cfg.janela_s + 2 * cfg.aquecimento_s
                    + cfg.verificacao_s + 200)
    horas = len(rodadas) * por_rodada_s / 3600
    log.info("=" * 70)
    log.info("%d rodadas x ~%.1f min = ~%.0f h de maquina",
             len(rodadas), por_rodada_s / 60, horas)
    if agenda and agenda.ignoradas:
        log.warning("%d combinacao(oes) sem patch no catalogo — rode a "
                    "Etapa 2 antes", len(agenda.ignoradas))
    log.info("=" * 70)

    if args.simular:
        for r in rodadas[:15]:
            log.info("  %s | %-42s | %-6s | rep %2d | %s",
                     r.run_id, r.patch_id, r.carga, r.repeticao, r.ordem)
        if len(rodadas) > 15:
            log.info("  ... e mais %d", len(rodadas) - 15)
        return 0

    if not rodadas:
        log.info("nada a executar")
        return 0

    rally = criar_driver(cfg)
    log.info("driver de carga: %s", type(rally).__name__)
    alerta = cfg.dir_dados / ALERTA
    if alerta.exists():
        antigo = cfg.dir_logs / f"alerta_{time.strftime('%Y-%m-%d_%H-%M-%S')}.txt"
        antigo.parent.mkdir(parents=True, exist_ok=True)
        alerta.replace(antigo)
        log.warning("aviso anterior movido para %s", antigo)

    inicio = time.time()
    placar = {"ok": 0, "descartada": 0}
    seguidos = 0

    with Remote(cfg.ssh) as remote:
        if not rally.local:
            rally.remote = remote
        runner = Runner(cfg, remote, rally, store)

        try:
            if args.reiniciar_antes and ja_feitas == 0:
                log.info("modulo sem rodadas feitas: reiniciando a maquina alvo antes de comecar")
                runner.reiniciar_maquina(rodadas[0].modulo)
            else:
                runner.preparar_retomada(rodadas[0].modulo)
        except EtapaInterrompida as e:
            _alertar(cfg, e.motivo, rodadas[0].run_id, log)
            return CODIGO_INTERROMPIDA

        for i, spec in enumerate(rodadas, 1):
            decorrido = time.time() - inicio
            restante = (decorrido / (i - 1) * (len(rodadas) - i + 1)) / 3600 if i > 1 else horas
            log.info("[%d/%d] restam ~%.1f h", i, len(rodadas), restante)

            try:
                registro = runner.executar(spec)
                placar[registro.status] = placar.get(registro.status, 0) + 1
                seguidos = seguidos + 1 if registro.status == "descartada" else 0
                if args.max_descartes_seguidos and seguidos >= args.max_descartes_seguidos:
                    raise EtapaInterrompida(
                        f"{seguidos} rodadas descartadas em sequencia "
                        f"(ultima: {registro.motivo_descarte})")
            except EtapaInterrompida as e:
                _alertar(cfg, e.motivo, spec.run_id, log)
                log.info("ate aqui: %d validas, %d descartadas",
                         placar.get("ok", 0), placar.get("descartada", 0))
                return CODIGO_INTERROMPIDA

            if schedule.deve_reiniciar(ja_feitas, i, args.reiniciar_vm_a_cada,
                                       len(rodadas) - i):
                try:
                    runner.reiniciar_maquina(spec.modulo)
                except EtapaInterrompida as e:
                    _alertar(cfg, e.motivo, spec.run_id, log)
                    return CODIGO_INTERROMPIDA

    total = sum(placar.values())
    log.info("=" * 70)
    log.info("fim: %d validas, %d descartadas (%.1f%% de descarte)",
             placar.get("ok", 0), placar.get("descartada", 0),
             100 * placar.get("descartada", 0) / total if total else 0)
    log.info("tempo total: %.1f h", (time.time() - inicio) / 3600)
    log.info("Proximo passo: python scripts/04_analyze.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
