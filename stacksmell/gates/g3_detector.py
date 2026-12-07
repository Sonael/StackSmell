"""Portão `detector`: o smell foi inserido na dose pedida.

O detector primário do catálogo mede a função antes e depois do patch. Os detectores secundários
só reprovam o patch quando o catálogo os marca como bloqueantes.
"""

from __future__ import annotations

from .base import Gate, GateContext
from ..catalog import CriterioDetector
from ..detectors import DetectorError, avaliar, get as get_detector
from ..log import get as get_log
from ..models import GateResult

log = get_log("stacksmell.gates")


class GateDetector(Gate):
    """Avalia os critérios dos detectores do smell."""
    nome = "detector"

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.aplicado_local:
            return self.falha("patch nao aplicado",
                              "Erro interno: o portao 'aplica' precisa rodar antes.")

        try:
            codigo_depois = ctx.ws.ler(ctx.arquivo)
            codigo_antes = ctx.ws.git("show", f"HEAD:{ctx.arquivo}").out
        except Exception as e:
            return self.falha(f"nao foi possivel ler o arquivo: {e}",
                              "Erro interno ao comparar antes e depois.")

        resultados: list[dict] = []
        falha_bloqueante: str | None = None

        for i, crit in enumerate(ctx.smell.detector.todos()):
            papel = "primario" if i == 0 else "secundario"
            bloqueante = (papel == "primario"
                          or bool(crit.params.get("bloqueante", False)))
            try:
                r = self._avaliar(ctx, crit, codigo_antes, codigo_depois)
            except DetectorError as e:
                if bloqueante:
                    return self.falha(
                        f"detector {crit.nome} falhou: {e}",
                        f"Nao consegui verificar o smell: {e}\n"
                        "Confirme que a funcao alvo continua existindo com o "
                        "mesmo nome apos o patch.")
                log.warning("detector consultivo %s falhou: %s", crit.nome, e)
                resultados.append({"detector": crit.nome, "papel": papel,
                                   "erro": str(e)})
                continue

            r["papel"] = papel
            r["bloqueante"] = bloqueante
            resultados.append(r)

            if bloqueante and not r["passou"]:
                falha_bloqueante = (
                    f"{crit.nome}: {r['explicacao']}")

        if falha_bloqueante:
            crit = ctx.smell.detector.primario
            return self.falha(
                f"criterio nao satisfeito — {falha_bloqueante}",
                self._feedback(ctx, resultados),
                resultados=resultados)

        primario = resultados[0]
        return self.ok(
            f"{primario['detector']}: {primario['antes']:g} -> "
            f"{primario['depois']:g} (delta {primario['delta']:+g})",
            resultados=resultados)

    def _avaliar(self, ctx: GateContext, crit: CriterioDetector,
                 antes_src: str, depois_src: str) -> dict:
        det = get_detector(crit.nome)
        funcao = None if det.escopo_arquivo else ctx.funcao

        m_antes = det.medir(antes_src, ctx.arquivo, funcao, crit.params)
        m_depois = det.medir(depois_src, ctx.arquivo, funcao, crit.params)
        passou, explicacao = avaliar(crit.criterio, m_antes.valor,
                                     m_depois.valor, ctx.dose)

        ctx.medidas_antes[crit.nome] = m_antes
        ctx.medidas_depois[crit.nome] = m_depois

        return {
            "detector": crit.nome,
            "criterio": crit.criterio,
            "antes": m_antes.valor,
            "depois": m_depois.valor,
            "delta": m_depois.valor - m_antes.valor,
            "passou": passou,
            "explicacao": explicacao,
            "detalhe_depois": m_depois.detalhe,
        }

    def _feedback(self, ctx: GateContext, resultados: list[dict]) -> str:
        linhas = [
            f"O patch foi aplicado, mas a verificacao do smell "
            f"'{ctx.smell.nome}' nao passou.", ""]
        for r in resultados:
            if "erro" in r:
                continue
            marca = "ok " if r["passou"] else "FALHOU"
            linhas.append(
                f"  [{marca}] {r['detector']}: antes={r['antes']:g}, "
                f"depois={r['depois']:g}, delta={r['delta']:+g} "
                f"(criterio: {r['criterio']}, dose pedida: {ctx.dose})")
            if r["passou"]:
                continue
            if (r["criterio"] in ("delta >= dose", "delta == dose")
                    and r["delta"] < ctx.dose):
                falta = ctx.dose - r["delta"]
                linhas.append(
                    f"     FALTAM {falta:g} ocorrencia(s): o seu patch tem "
                    f"{r['delta']:g} nova(s), a dose pede {ctx.dose}. Mantenha "
                    f"as que ja fez e acrescente mais {falta:g}.")
            if r["criterio"] == "delta == dose" and r["delta"] > ctx.dose:
                sobra = r["delta"] - ctx.dose
                linhas.append(
                    f"     SOBRAM {sobra:g} ocorrencia(s): o seu patch tem "
                    f"{r['delta']:g} nova(s), e a dose pede EXATAMENTE "
                    f"{ctx.dose}. Retire {sobra:g}.")
            if r["criterio"] == "dose <= delta <= dose + 5":
                linhas.append(
                    f"     O patch precisa de {ctx.dose} a {ctx.dose + 5} "
                    f"ocorrencias novas; tem {r['delta']:g}.")
            if r["detector"] == "radon_cc" and r["criterio"] == "delta == dose":
                linhas.append(
                    "     A complexidade deve subir EXATAMENTE a dose: so `if` "
                    "simples aninhados, sem else, elif, and, or nem expressao "
                    "condicional.")
            if r["detector"] == "duplication" and r["criterio"] == "delta == 0":
                linhas.append(
                    "     O patch repete instrucoes que ja existem na funcao. "
                    "Nao repita: traga instrucoes dos auxiliares.")
            if r["detector"] == "radon_cc" and r["criterio"] == "delta == 0":
                linhas.append(
                    "     A complexidade ciclomatica da funcao SUBIU, e este "
                    "smell nao pode muda-la. Cada if, elif, for, while, "
                    "except, and, or, expressao condicional (x if c else y) "
                    "e compreensao acrescentados contam +1, inclusive dentro "
                    "de argumentos. Retire-os.")
            amostra = (r.get("detalhe_depois") or {}).get("amostra")
            if amostra:
                linhas.append("     O detector contou, por exemplo: "
                              + "; ".join(map(str, amostra[:5])))
            ignorados = (r.get("detalhe_depois") or {}).get("ignorados")
            if ignorados:
                linhas.append("     NAO contaram (corrija ou troque estas): "
                              + "; ".join(map(str, ignorados)))
        linhas += [
            "",
            f"Voce precisa injetar {ctx.dose} ocorrencia(s) do smell na funcao "
            f"{ctx.funcao}. Reveja as regras de transformacao e ajuste a "
            "quantidade ate satisfazer o criterio, sem violar as restricoes.",
        ]
        return "\n".join(linhas)
