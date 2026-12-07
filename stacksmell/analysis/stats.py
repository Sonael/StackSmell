"""Testes estatísticos da análise.

As duas janelas de uma rodada são comparadas com um teste pareado: t pareado quando as diferenças
são normais (Shapiro-Wilk) e Wilcoxon quando não são. Cada teste traz o tamanho de efeito. A ANOVA
de dois fatores avalia o smell, a carga e a interação entre os dois.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sps

from ..config import Config
from ..log import get

log = get("stacksmell.stats")

ALFA = 0.05

METRICAS_PADRAO = [
    "cpu_proc_pct_media", "mem_proc_mb_media",
    "io_escrita_bps_media", "io_leitura_bps_media",
    "lat_p50", "lat_p95", "lat_p99", "lat_media",
    "taxa_sucesso",
]


@dataclass
class Teste:
    """Resultado de um teste pareado para uma configuração e uma métrica."""
    metrica: str
    n: int
    media_baseline: float
    media_injetado: float
    delta_medio: float
    delta_pct: float
    normal: bool
    p_normalidade: float
    teste: str
    estatistica: float
    p_valor: float
    significativo: bool
    efeito_nome: str
    efeito: float
    efeito_magnitude: str
    ic95_inf: float
    ic95_sup: float


def cohen_d_pareado(dif: np.ndarray) -> float:
    """d de Cohen para amostras pareadas."""
    dp = dif.std(ddof=1)
    return float(dif.mean() / dp) if dp else 0.0


def cliff_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Delta de Cliff, tamanho de efeito não paramétrico entre -1 e 1."""
    maior = sum(int(x > y) for x in a for y in b)
    menor = sum(int(x < y) for x in a for y in b)
    n = len(a) * len(b)
    return (maior - menor) / n if n else 0.0


def magnitude_d(d: float) -> str:
    d = abs(d)
    if d < 0.2:
        return "desprezivel"
    if d < 0.5:
        return "pequeno"
    if d < 0.8:
        return "medio"
    return "grande"


def magnitude_cliff(delta: float) -> str:
    d = abs(delta)
    if d < 0.147:
        return "desprezivel"
    if d < 0.33:
        return "pequeno"
    if d < 0.474:
        return "medio"
    return "grande"


def ic95_media(dif: np.ndarray) -> tuple[float, float]:
    n = len(dif)
    if n < 2:
        return (float("nan"), float("nan"))
    erro = sps.sem(dif)
    if erro == 0:
        return (float(dif.mean()), float(dif.mean()))
    margem = erro * sps.t.ppf(0.975, n - 1)
    return float(dif.mean() - margem), float(dif.mean() + margem)


def testar(df: pd.DataFrame, metrica: str, *, alfa: float = ALFA) -> Teste | None:
    """Compara as duas janelas de um conjunto de rodadas em uma métrica."""
    col_b, col_i = f"{metrica}_baseline", f"{metrica}_injetado"
    if col_b not in df.columns or col_i not in df.columns:
        return None

    par = df[[col_b, col_i]].apply(pd.to_numeric, errors="coerce").dropna()
    if len(par) < 3:
        return None

    b = par[col_b].to_numpy(float)
    i = par[col_i].to_numpy(float)
    dif = i - b

    if np.allclose(dif, 0):
        return Teste(
            metrica=metrica, n=len(dif), media_baseline=float(b.mean()),
            media_injetado=float(i.mean()), delta_medio=0.0, delta_pct=0.0,
            normal=True, p_normalidade=1.0, teste="nenhum (diferenca nula)",
            estatistica=0.0, p_valor=1.0, significativo=False,
            efeito_nome="cohen_d", efeito=0.0, efeito_magnitude="desprezivel",
            ic95_inf=0.0, ic95_sup=0.0)

    escala = max(abs(float(dif.mean())), 1e-30)
    if float(dif.std(ddof=1)) / escala < 1e-9:
        media_b0 = float(b.mean())
        return Teste(
            metrica=metrica, n=len(dif), media_baseline=media_b0,
            media_injetado=float(i.mean()), delta_medio=float(dif.mean()),
            delta_pct=(float(dif.mean() / media_b0 * 100) if media_b0
                       else float("nan")),
            normal=True, p_normalidade=1.0,
            teste="nenhum (diferenca constante)",
            estatistica=float("inf"), p_valor=0.0, significativo=True,
            efeito_nome="cohen_d", efeito=float("inf"),
            efeito_magnitude="grande",
            ic95_inf=float(dif.mean()), ic95_sup=float(dif.mean()))

    if 3 <= len(dif) <= 5000:
        _, p_norm = sps.shapiro(dif)
    else:
        p_norm = 1.0
    normal = p_norm > alfa

    if normal:
        est, p = sps.ttest_rel(i, b)
        nome_teste = "t pareado"
        efeito_nome, efeito = "cohen_d", cohen_d_pareado(dif)
        magnitude = magnitude_d(efeito)
    else:
        try:
            est, p = sps.wilcoxon(i, b)
        except ValueError:
            est, p = float("nan"), 1.0
        nome_teste = "Wilcoxon pareado"
        efeito_nome, efeito = "cliff_delta", cliff_delta(i, b)
        magnitude = magnitude_cliff(efeito)

    inf, sup = ic95_media(dif)
    media_b = float(b.mean())

    return Teste(
        metrica=metrica, n=len(dif),
        media_baseline=media_b, media_injetado=float(i.mean()),
        delta_medio=float(dif.mean()),
        delta_pct=float(dif.mean() / media_b * 100) if media_b else float("nan"),
        normal=bool(normal), p_normalidade=float(p_norm),
        teste=nome_teste, estatistica=float(est), p_valor=float(p),
        significativo=bool(p < alfa),
        efeito_nome=efeito_nome, efeito=float(efeito),
        efeito_magnitude=magnitude, ic95_inf=inf, ic95_sup=sup)


METRICAS_COMPARTILHADAS = ["mysql_cpu_proc_pct_media",
                           "mysql_io_escrita_bps_media",
                           "mysql_io_leitura_bps_media",
                           "journald_cpu_proc_pct_media",
                           "journald_io_escrita_bps_media"]


def metricas_compartilhadas(df: pd.DataFrame) -> list[str]:
    """Métricas do MySQL e do journald presentes nos dados."""
    return [m for m in METRICAS_COMPARTILHADAS if f"{m}_baseline" in df.columns]


def metricas_propagacao(df: pd.DataFrame) -> list[str]:
    """Métricas de CPU e memória de outro módulo presentes nos dados."""
    achadas = set()
    for c in df.columns:
        for m in ("cpu_proc_pct_media", "mem_proc_mb_media"):
            sufixo = f"_{m}_baseline"
            if c.endswith(sufixo) and c != f"{m}_baseline":
                achadas.add(c[:-len("_baseline")])
    return sorted(achadas)


def por_configuracao(df: pd.DataFrame, *,
                     metricas: list[str] | None = None,
                     chaves: list[str] | None = None,
                     alfa: float = ALFA) -> pd.DataFrame:
    """Um teste por bateria, módulo, smell, dose, localização, carga e métrica."""
    metricas = metricas or (METRICAS_PADRAO + metricas_propagacao(df)
                            + metricas_compartilhadas(df))
    chaves = chaves or ["bateria", "modulo", "smell_id", "dose",
                        "localizacao", "carga"]
    chaves = [c for c in chaves if c in df.columns]

    linhas = []
    for valores, grupo in df.groupby(chaves, dropna=False):
        if not isinstance(valores, tuple):
            valores = (valores,)
        contexto = dict(zip(chaves, valores))
        for metrica in metricas:
            t = testar(grupo, metrica, alfa=alfa)
            if t is None:
                continue
            linhas.append({**contexto, **asdict(t)})

    resultado = pd.DataFrame(linhas)
    if not resultado.empty:
        resultado = resultado.sort_values(
            ["metrica", "efeito"], key=lambda s: s.abs()
            if s.name == "efeito" else s, ascending=[True, False])
    return resultado


def dose_resposta(df: pd.DataFrame, *,
                  x: str = "dose_efetiva",
                  y: str = "cpu_proc_pct_media_delta") -> dict:
    """Regressão linear entre a dose e a diferença medida."""
    if x not in df.columns or y not in df.columns:
        return {"erro": f"colunas ausentes: {x} ou {y}"}

    dados = df[[x, y]].apply(pd.to_numeric, errors="coerce").dropna()
    if len(dados) < 4:
        return {"erro": f"amostra insuficiente ({len(dados)} pontos)"}

    reg = sps.linregress(dados[x], dados[y])
    return {
        "x": x, "y": y, "n": len(dados),
        "coeficiente": float(reg.slope),
        "intercepto": float(reg.intercept),
        "r": float(reg.rvalue),
        "r2": float(reg.rvalue ** 2),
        "p_valor": float(reg.pvalue),
        "erro_padrao": float(reg.stderr),
        "interpretacao": (
            f"cada unidade de {x} corresponde a {reg.slope:+.4f} em {y} "
            f"(R2={reg.rvalue ** 2:.3f}, p={reg.pvalue:.2e})"),
    }


def dose_resposta_por_grupo(df: pd.DataFrame, *,
                            chaves: tuple[str, ...] = ("modulo", "smell_id"),
                            x: str = "dose_efetiva",
                            y: str = "cpu_proc_pct_media_delta") -> dict:
    """Uma regressão por módulo e smell, para os grupos com duas ou mais doses."""
    if x not in df.columns or y not in df.columns:
        return {"erro": f"colunas ausentes: {x} ou {y}", "grupos": []}
    chaves = tuple(c for c in chaves if c in df.columns)

    grupos = []
    for valores, g in df.groupby(list(chaves), dropna=False):
        if not isinstance(valores, tuple):
            valores = (valores,)
        if pd.to_numeric(g[x], errors="coerce").nunique() < 2:
            continue
        r = dose_resposta(g, x=x, y=y)
        grupos.append({**dict(zip(chaves, valores)), **r})

    if not grupos:
        return {"erro": "nenhum grupo com duas ou mais doses", "x": x, "y": y,
                "grupos": []}
    return {"x": x, "y": y, "grupos": grupos}


METRICAS_ANOVA = ["cpu_proc_pct_media", "mem_proc_mb_media",
                  "mysql_io_escrita_bps_media", "journald_io_escrita_bps_media",
                  "lat_p50", "lat_p95"]


def _dummies(v: np.ndarray) -> np.ndarray:
    """Codificação de tratamento: uma coluna por nível, menos o primeiro."""
    niveis = list(dict.fromkeys(v))
    return np.column_stack([(v == n).astype(float) for n in niveis[1:]]) \
        if len(niveis) > 1 else np.empty((len(v), 0))


def _rss(y: np.ndarray, *blocos: np.ndarray) -> tuple[float, int]:
    """Soma dos quadrados dos resíduos e posto do modelo com intercepto."""
    X = np.column_stack([np.ones(len(y)), *blocos])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ beta
    return float(r @ r), int(np.linalg.matrix_rank(X))


def _anova2(y: np.ndarray, a: np.ndarray, b: np.ndarray,
            nomes: tuple[str, str] = ("smell", "dose")) -> dict[str, dict]:
    """ANOVA de dois fatores com somas de quadrados do Tipo II."""
    A, B = _dummies(a), _dummies(b)
    AB = (np.column_stack([A[:, i] * B[:, j] for i in range(A.shape[1])
                           for j in range(B.shape[1])])
          if A.shape[1] and B.shape[1] else np.empty((len(y), 0)))
    rss_a, k_a = _rss(y, A)
    rss_b, k_b = _rss(y, B)
    rss_ab, k_ab = _rss(y, A, B)
    rss_c, k_c = _rss(y, A, B, AB)
    gl_res = len(y) - k_c
    qm_res = rss_c / gl_res if gl_res > 0 else float("nan")
    saida = {}
    na, nb = nomes
    for nome, sq, gl in ((na, rss_b - rss_ab, k_ab - k_b),
                         (nb, rss_a - rss_ab, k_ab - k_a),
                         (f"{na}:{nb}", rss_ab - rss_c, k_c - k_ab)):
        f = (sq / gl) / qm_res if gl > 0 and qm_res > 0 else float("nan")
        saida[nome] = {"gl": gl, "sq": sq, "F": f,
                       "p_valor": float(sps.f.sf(f, gl, gl_res))
                       if f == f else float("nan"),
                       "eta2_parcial": sq / (sq + rss_c) if sq + rss_c > 0
                       else float("nan")}
    saida["_residuo"] = {"gl": gl_res, "sq": rss_c}
    return saida


def _art(y: np.ndarray, a: np.ndarray, b: np.ndarray,
         nomes: tuple[str, str] = ("smell", "dose")) -> dict[str, dict]:
    """ANOVA sobre postos alinhados (ART), que não supõe normalidade."""
    d = pd.DataFrame({"y": y, "a": a, "b": b})
    cel = d.groupby(["a", "b"])["y"].transform("mean")
    ma = d.groupby("a")["y"].transform("mean")
    mb = d.groupby("b")["y"].transform("mean")
    mg = d["y"].mean()
    resid = d["y"] - cel
    na, nb = nomes
    alinhados = {na: resid + (ma - mg), nb: resid + (mb - mg),
                 f"{na}:{nb}": resid + (cel - ma - mb + mg)}
    saida = {}
    for efeito, al in alinhados.items():
        postos = sps.rankdata(al.to_numpy())
        saida[efeito] = _anova2(postos, a, b, nomes)[efeito]
    return saida


def anova_fatorial(df: pd.DataFrame, *, metrica: str,
                   fatores: tuple[str, str] = ("smell_id", "carga"),
                   alfa: float = ALFA) -> dict:
    """ANOVA de smell e carga sobre a diferença percentual de cada rodada.

    Usa a ANOVA clássica se os resíduos forem normais e a ART se não forem.
    """
    y_col = f"{metrica}_delta_pct"
    if y_col not in df.columns or not all(f in df.columns for f in fatores):
        return {"metrica": metrica, "erro": f"colunas ausentes ({y_col})"}
    d = df[[*fatores, y_col]].dropna()
    d = d[d[fatores[0]] != "__sem_patch__"]
    na, nb = d[fatores[0]].nunique(), d[fatores[1]].nunique()
    if na < 2 or nb < 2:
        return {"metrica": metrica,
                "erro": f"precisa de 2+ niveis em cada fator "
                        f"({fatores[0]}: {na}, {fatores[1]}: {nb})"}
    celulas = d.groupby(list(fatores)).size()
    if len(celulas) < na * nb or celulas.min() < 2:
        return {"metrica": metrica,
                "erro": "fatorial incompleto (falta combinacao ou ha "
                        "combinacao com menos de 2 rodadas)"}

    y = d[y_col].to_numpy(float)
    a = d[fatores[0]].astype(str).to_numpy()
    b = d[fatores[1]].astype(str).to_numpy()
    resid = y - d.groupby(list(fatores))[y_col].transform("mean").to_numpy()
    p_norm = float(sps.shapiro(resid)[1]) if 3 <= len(resid) <= 5000 else 1.0
    normal = p_norm > alfa
    nomes = tuple(f.replace("_id", "") for f in fatores)
    efeitos = _anova2(y, a, b, nomes) if normal else _art(y, a, b, nomes)
    efeitos.pop("_residuo", None)
    return {"metrica": metrica, "n": len(y), "metodo":
            "ANOVA" if normal else "ART (postos alinhados)",
            "p_normalidade_residuos": p_norm,
            "efeitos": {k: {**v, "significativo": bool(v["p_valor"] < alfa)}
                        for k, v in efeitos.items()}}


def anova_por_grupo(df: pd.DataFrame, *,
                    chaves: tuple[str, ...] = ("modulo",),
                    fatores: tuple[str, str] = ("smell_id", "carga"),
                    metricas: list[str] | None = None) -> pd.DataFrame:
    """Uma ANOVA por módulo e métrica, com uma linha por efeito."""
    metricas = metricas or METRICAS_ANOVA
    chaves = tuple(c for c in chaves if c in df.columns)
    linhas = []
    grupos = df.groupby(list(chaves), dropna=False) if chaves else [((), df)]
    for valores, g in grupos:
        if not isinstance(valores, tuple):
            valores = (valores,)
        ctx = dict(zip(chaves, valores))
        for m in metricas:
            r = anova_fatorial(g, metrica=m, fatores=fatores)
            if "erro" in r:
                linhas.append({**ctx, "metrica": m, "erro": r["erro"]})
                continue
            for efeito, v in r["efeitos"].items():
                linhas.append({**ctx, "metrica": m, "metodo": r["metodo"],
                               "n": r["n"], "efeito": efeito, **v})
    return pd.DataFrame(linhas)


def checar_controle_negativo(testes: pd.DataFrame,
                             smell: str = "commented_out_code") -> dict:
    """Verifica se o controle negativo ficou sem diferença significativa."""
    if testes.empty or "smell_id" not in testes.columns:
        return {"status": "sem dados",
                "mensagem": "nenhum teste estatistico calculado ainda "
                            "(cada configuracao precisa de 3 ou mais rodadas)"}
    sub = testes[testes["smell_id"] == smell]
    if sub.empty:
        return {"status": "controle nao executado",
                "mensagem": f"nenhuma rodada do controle ({smell}) consolidada"}
    suspeitos = sub[sub["significativo"] &
                    (sub["efeito_magnitude"] != "desprezivel")]
    return {
        "status": "ok" if suspeitos.empty else "ALERTA",
        "testes": len(sub),
        "significativos": len(suspeitos),
        "metricas": sorted(suspeitos["metrica"].unique().tolist()),
        "mensagem": (
            "controle negativo limpo: a montagem distingue sinal de ruido"
            if suspeitos.empty else
            "o controle negativo acusou diferenca — investigar a montagem "
            "antes de interpretar qualquer outro resultado"),
    }


METRICAS_RUIDO = ["cpu_proc_pct_media", "mem_proc_mb_media",
                  "io_escrita_bps_media", "io_leitura_bps_media",
                  "lat_p50", "lat_p95"]


def checar_controle_ruido(testes: pd.DataFrame, *, limite_pct: float = 1.0,
                          sem_patch: str = "__sem_patch__",
                          metricas: list[str] | None = None) -> dict:
    """Verifica se as rodadas sem patch ficaram sem diferença relevante entre as janelas."""
    metricas = metricas or METRICAS_RUIDO
    if testes.empty or "smell_id" not in testes.columns:
        return {"status": "sem dados",
                "mensagem": "nenhum teste estatistico calculado ainda "
                            "(cada configuracao precisa de 3 ou mais rodadas)"}
    sub = testes[testes["smell_id"] == sem_patch]
    if sub.empty:
        return {"status": "controle nao executado",
                "mensagem": "nenhuma rodada do controle de ruido consolidada"}
    suspeitos = sub[sub["metrica"].isin(metricas) &
                    sub["significativo"] &
                    (sub["efeito_magnitude"] != "desprezivel") &
                    (sub["delta_pct"].abs() >= limite_pct)]
    cols = [c for c in ("modulo", "carga", "metrica", "n", "delta_pct",
                        "p_valor", "significativo") if c in sub.columns]
    return {
        "status": "ok" if suspeitos.empty else "ALERTA",
        "limite_pct": limite_pct,
        "testes": len(sub),
        "metricas": sorted(suspeitos["metrica"].unique().tolist()),
        "tabela": sub[sub["metrica"].isin(METRICAS_PADRAO[:2] + ["lat_p50", "lat_p95"])][cols],
        "mensagem": (
            f"ruido baixo: sem o smell, nenhuma metrica difere mais que "
            f"{limite_pct:g}% de forma significativa"
            if suspeitos.empty else
            "ruido alto: a montagem mostra diferenca sem smell nenhum — "
            "corrigir o ambiente (voltar a preparacao) antes de interpretar "
            "os resultados"),
    }


def estabilidade(df: pd.DataFrame) -> pd.DataFrame:
    """Resumo da deriva do ambiente por métrica."""
    linhas = []
    for col in sorted(c for c in df.columns if c.endswith("_deriva_pct")):
        v = pd.to_numeric(df[col], errors="coerce").dropna()
        if v.empty:
            continue
        a = v.abs()
        linhas.append({
            "metrica": col[:-len("_deriva_pct")],
            "n": len(v),
            "deriva_media_pct": float(v.mean()),
            "desvio_abs_mediana_pct": float(a.median()),
            "desvio_abs_p90_pct": float(a.quantile(0.9)),
            "desvio_abs_max_pct": float(a.max()),
        })
    return pd.DataFrame(linhas)


def salvar(testes: pd.DataFrame, cfg: Config,
           nome: str = "testes.csv") -> Path:
    cfg.dir_saida.mkdir(parents=True, exist_ok=True)
    destino = cfg.dir_saida / nome
    testes.to_csv(destino, index=False, encoding="utf-8")
    log.info("testes salvos em %s", destino)
    return destino
