#!/usr/bin/env python3
"""Etapa 2: geração dos patches, a única etapa que usa o modelo de linguagem.

Em cada módulo, a função principal (`funcao_principal` no experiment.yaml) recebe todos os smells,
um patch por smell. Com --permitir-fora, um smell que não cabe nela pode ir para outra função.

    python scripts/02_generate_patches.py
    python scripts/02_generate_patches.py --modulo nova --smell nested_conditionals
    python scripts/02_generate_patches.py --offline     # sem a máquina alvo: sem testes e sem boot
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stacksmell import catalog, log as slog, profiling  # noqa: E402
from stacksmell.agent import Generator, Judge, PatchStore  # noqa: E402
from stacksmell.agent import prompt as P  # noqa: E402
from stacksmell.config import carregar  # noqa: E402
from stacksmell.llm import CotaEsgotada, criar  # noqa: E402
from stacksmell.models import Target  # noqa: E402
from stacksmell.remote import Remote  # noqa: E402
from stacksmell.workspace import WorkspaceManager  # noqa: E402


def combinacoes(cfg, cat, modulos, smells, doses, locs, avulsos=()):
    """Combinações de módulo, smell, dose e localização pedidas pelas baterias e pelos argumentos."""
    pedidos: set[tuple] = set()
    for bateria in cfg.baterias.values():
        for m in bateria.modulos:
            for s in list(bateria.smells) + [a for a in avulsos
                                             if "__sem_patch__" not in bateria.smells]:
                if s == "__sem_patch__":
                    continue
                for d in bateria.doses:
                    for loc in bateria.localizacoes:
                        pedidos.add((m, s, d, loc))

    def passa(m, s, d, loc):
        return ((not modulos or m in modulos)
                and (not smells or s in smells)
                and (not doses or d in doses)
                and (not locs or loc in locs)
                and s in cat
                and cat.get(s).aceita(m, d, loc))

    return sorted((c for c in pedidos if passa(*c)),
                  key=lambda c: (c[0], c[1], c[3], -c[2]))


def _aptos(alvos: list[Target], localizacao: str, smell_id: str, dose: int,
           ws) -> list[Target]:
    """Funções da localização pedida que atendem à pré-condição do smell, na ordem da lista."""
    def ler(alvo: Target) -> str | None:
        try:
            return P.fonte_da_funcao(ws.ler(alvo.arquivo), alvo.arquivo,
                                     alvo.funcao)
        except Exception:
            return None

    def ler_modulo(alvo: Target) -> str | None:
        try:
            return ws.ler(alvo.arquivo)
        except Exception:
            return None

    return profiling.filtrar(smell_id, alvos, ler, dose,
                             localizacao=localizacao, ler_modulo=ler_modulo)


def funcao_principal(alvos: list[Target], localizacao: str,
                     smells: dict[str, int], ws
                     ) -> tuple[Target | None, list[str]]:
    """Função que aceita mais smells e os smells que ela não aceita."""
    aceita: dict[tuple[str, str], set[str]] = {}
    for smell_id, dose in smells.items():
        for a in _aptos(alvos, localizacao, smell_id, dose, ws):
            aceita.setdefault((a.arquivo, a.funcao), set()).add(smell_id)
    melhor, n_melhor = None, 0
    for a in alvos:
        n = len(aceita.get((a.arquivo, a.funcao), ()))
        if n > n_melhor:
            melhor, n_melhor = a, n
    if melhor is None:
        return None, sorted(smells)
    fora = aceita[(melhor.arquivo, melhor.funcao)]
    return melhor, sorted(s for s in smells if s not in fora)


def escolher_alvo(alvos: list[Target], localizacao: str, smell_id: str,
                  dose: int, ws, excluidas: set[tuple[str, str]],
                  preferida: Target | None = None,
                  so_preferida: bool = False) -> Target | None:
    """Devolve a função preferida, se ela comporta o smell, ou a próxima função apta."""
    livres = [a for a in _aptos(alvos, localizacao, smell_id, dose, ws)
              if (a.arquivo, a.funcao) not in excluidas]
    if preferida is not None:
        for a in livres:
            if (a.arquivo, a.funcao) == (preferida.arquivo, preferida.funcao):
                return a
        if so_preferida:
            return None
    return livres[0] if livres else None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--modulo", action="append", dest="modulos")
    p.add_argument("--smell", action="append", dest="smells")
    p.add_argument("--dose", action="append", dest="doses", type=int)
    p.add_argument("--localizacao", action="append", dest="locs")
    p.add_argument("--offline", action="store_true",
                   help="nao conecta na VM; portoes 2 e 5 sao pulados")
    p.add_argument("--forcar", action="store_true",
                   help="regenera patches que ja existem no catalogo")
    p.add_argument("--limite", type=int, default=0,
                   help="para depois de N patches (0 = sem limite)")
    p.add_argument("--alternativas", type=int, default=2,
                   help="com --permitir-fora: se a funcao for reprovada, "
                        "tenta ate N outras funcoes aptas")
    p.add_argument("--avulso", action="append", dest="avulsos", default=[],
                   help="gera tambem um smell que NAO esta nas baterias (teste "
                        "de candidato), nos modulos/doses/localizacoes delas")
    p.add_argument("--permitir-fora", action="store_true",
                   help="aceita outra funcao quando a principal nao comporta "
                        "o smell (padrao: TODOS os smells na funcao principal "
                        "do modulo)")
    args = p.parse_args()

    cfg = carregar()
    cfg.preparar_diretorios()
    log = slog.setup("geracao", cfg.dir_logs)

    cat = catalog.carregar(cfg.raiz / "config" / "catalog")
    store = PatchStore(cfg.dir_patches)
    llm = criar(cfg)
    juiz = Judge(criar(cfg, juiz=True)) if cfg.agente.juiz_habilitado else None
    wm = WorkspaceManager(cfg.dir_trabalho, cfg.modulos)

    pedidos = combinacoes(cfg, cat, args.modulos, args.smells,
                          args.doses, args.locs, args.avulsos)
    log.info("%d combinacao(oes) a gerar", len(pedidos))
    if not pedidos:
        log.warning("nada a fazer com esses filtros")
        return 0

    remote = None
    if not args.offline:
        try:
            remote = Remote(cfg.ssh).conectar()
            log.info("conectado a VM: portoes 2 e 5 ativos")
        except Exception as e:
            log.warning("sem VM (%s): portoes 2 e 5 serao pulados", e)

    gerador = Generator(cfg, llm, store, juiz=juiz, remote=remote)
    placar: Counter = Counter()
    ancora: dict[tuple[str, str, str], tuple[str, str]] = {}
    for pid in store.ids():
        meta = store.carregar_meta(pid)
        ancora[(meta.get("modulo"), meta.get("smell_id"),
                meta.get("localizacao"))] = (meta.get("arquivo"),
                                             meta.get("funcao"))
    todos_smells: dict[tuple[str, str], dict[str, int]] = {}
    for m, s, d, loc in combinacoes(cfg, cat, None, None, None, None):
        doses_s = todos_smells.setdefault((m, loc), {})
        doses_s[s] = max(d, doses_s.get(s, 0))
    principal: dict[tuple[str, str], Target | None] = {}
    sem_ancora: set[tuple[str, str, str]] = set()

    try:
        for i, (modulo, smell_id, dose, loc) in enumerate(pedidos, 1):
            if args.limite and placar["total"] >= args.limite:
                log.info("limite de %d patches atingido", args.limite)
                break

            smell = cat.get(smell_id)
            log.info("[%d/%d] %s / %s / dose %d / %s",
                     i, len(pedidos), modulo, smell_id, dose, loc)

            pid = f"{modulo}__{smell_id}__d{dose}__{loc}"
            if store.existe(pid) and not args.forcar:
                log.info("ja existe, pulando: %s", pid)
                placar["ja_existiam"] += 1
                continue

            try:
                alvos = profiling.carregar_alvos(cfg, modulo)
            except FileNotFoundError as e:
                log.error("%s", e)
                placar["sem_alvos"] += 1
                continue

            commit = (remote.git_head(cfg.modulo(modulo).repo_remoto)
                      if remote else None)
            ws = wm.get(modulo, commit)

            grupo = (modulo, smell_id, loc)
            if grupo in sem_ancora:
                log.error("dose mais alta de %s / %s reprovada: dose %d "
                          "pulada (as doses precisam da mesma funcao)",
                          modulo, smell_id, dose)
                placar["sem_ancora"] += 1
                continue

            if (modulo, loc) not in principal:
                fixa = cfg.modulo(modulo).funcao_principal
                if fixa and loc == "quente":
                    arq_f, fn_f = fixa.split("::")
                    alvo_p = next((a for a in alvos if (a.arquivo, a.funcao)
                                   == (arq_f, fn_f)), None)
                    if alvo_p is None:
                        log.error("funcao principal FIXA %s nao esta no ranking "
                                  "de %s: rode a Etapa 1 de novo", fixa, modulo)
                    fora = sorted(
                        s for s, d in todos_smells.get((modulo, loc), {}).items()
                        if alvo_p is None
                        or not _aptos([alvo_p], loc, s, d, ws))
                else:
                    alvo_p, fora = funcao_principal(
                        alvos, loc, todos_smells.get((modulo, loc), {}), ws)
                principal[(modulo, loc)] = alvo_p
                if alvo_p is None:
                    log.warning("%s: nenhuma funcao principal (%s)", modulo, loc)
                else:
                    log.info("FUNCAO PRINCIPAL de %s (%s): %s :: %s "
                             "(complexidade %.0f, %s chamadas/operacao)%s",
                             modulo, loc, alvo_p.arquivo, alvo_p.funcao,
                             alvo_p.pct_tempo, alvo_p.chamadas_req,
                             f" | NAO aceita: {', '.join(fora)}" if fora else
                             " | aceita todos os smells")
            preferida = principal[(modulo, loc)]

            fixo = None
            if grupo in ancora:
                fixo = next((a for a in alvos
                             if (a.arquivo, a.funcao) == ancora[grupo]), None)
                if fixo is None:
                    log.error("funcao ancora %s :: %s nao esta no ranking de "
                              "%s", *ancora[grupo], modulo)
                    placar["sem_alvos"] += 1
                    continue

            descartadas: set[tuple[str, str]] = set()
            resultado = None
            cota = False
            for opcao in range(0 if fixo else args.alternativas + 1):
                alvo = escolher_alvo(alvos, loc, smell_id, dose, ws,
                                     descartadas, preferida,
                                     so_preferida=not args.permitir_fora)
                if alvo is None or (alvo.arquivo, alvo.funcao) in descartadas:
                    break
                log.info("alvo%s: %s :: %s (complexidade %.0f)",
                         f" (alternativa {opcao})" if opcao else "",
                         alvo.arquivo, alvo.funcao, alvo.pct_tempo)
                try:
                    resultado = gerador.gerar(smell, alvo, dose, ws,
                                              forcar=args.forcar)
                except CotaEsgotada as e:
                    log.error("PARANDO: %s. Rode de novo quando a cota "
                              "liberar.", e)
                    placar["interrompido_por_cota"] += 1
                    cota = True
                    break
                if resultado.aprovado:
                    fn = (alvo.arquivo, alvo.funcao)
                    ancora[grupo] = fn
                    if opcao:
                        placar["aprovados_em_alternativa"] += 1
                    if (preferida is not None and fn
                            != (preferida.arquivo, preferida.funcao)):
                        placar["fora_da_principal"] += 1
                        log.warning("%s / %s ficou FORA da funcao principal: "
                                    "%s :: %s", modulo, smell_id, *fn)
                    break
                log.warning("reprovado em %s :: %s: %s", alvo.arquivo,
                            alvo.funcao, resultado.motivo)
                descartadas.add((alvo.arquivo, alvo.funcao))
            if fixo is not None and not cota:
                log.info("alvo (ancora das outras doses): %s :: %s",
                         fixo.arquivo, fixo.funcao)
                try:
                    resultado = gerador.gerar(smell, fixo, dose, ws,
                                              forcar=args.forcar)
                except CotaEsgotada as e:
                    log.error("PARANDO: %s. Rode de novo quando a cota "
                              "liberar.", e)
                    placar["interrompido_por_cota"] += 1
                    cota = True
            if cota:
                break
            if grupo not in ancora:
                sem_ancora.add(grupo)
            if resultado is None:
                log.error("nenhum alvo '%s' em %s satisfaz a pre-condicao de "
                          "%s (dose %d)%s", loc, modulo, smell_id, dose,
                          "" if args.permitir_fora else
                          " NA FUNCAO PRINCIPAL: o smell nao cabe nela")
                placar["sem_alvos"] += 1
                continue
            placar["total"] += 1
            if resultado.aprovado:
                placar["aprovados"] += 1
                placar[f"tentativas_{len(resultado.tentativas) or 1}"] += 1
            else:
                placar["reprovados"] += 1
                log.warning("reprovado: %s", resultado.motivo)
    finally:
        if remote is not None:
            remote.fechar()

    log.info("=" * 70)
    log.info("gerados: %d aprovados (%d numa funcao alternativa, %d fora da "
             "funcao principal), %d reprovados, %d sem alvo, %d sem ancora, "
             "%d ja existiam",
             placar["aprovados"], placar["aprovados_em_alternativa"],
             placar["fora_da_principal"], placar["reprovados"],
             placar["sem_alvos"], placar["sem_ancora"], placar["ja_existiam"])
    for k in sorted(k for k in placar if k.startswith("tentativas_")):
        log.info("  aprovados com %s tentativa(s): %d", k.split("_")[1], placar[k])
    if placar["reprovados"]:
        log.info("As reprovacoes estao em %s/_falhas — tambem sao resultado: "
                 "informam quais smells a LLM nao consegue injetar preservando "
                 "comportamento.", cfg.dir_patches)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
