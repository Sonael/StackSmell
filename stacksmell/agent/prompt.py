"""Montagem do prompt e construção do diff.

O modelo não escreve o diff. Ele devolve a nova versão da função alvo, e o diff é construído aqui,
trocando apenas as linhas dessa função. O restante do arquivo não muda.
"""

from __future__ import annotations

import ast
import difflib
import io
import re
import textwrap
import tokenize

from ..catalog import SmellSpec
from ..detectors.base import encontrar_funcao
from ..models import Target

BLOCO_PY = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)


class PromptError(RuntimeError):
    """Erro cuja mensagem volta ao modelo como correção a fazer."""


INSTRUCAO_SISTEMA = textwrap.dedent("""\
    Voce participa de um experimento academico de injecao de falhas em uma
    nuvem OpenStack. Sua funcao e introduzir, de forma deliberada e
    controlada, um anti-padrao de codigo especifico numa funcao indicada.

    A regra que governa tudo: o comportamento observavel do codigo deve ser
    PRESERVADO. Mesmas entradas, mesmas saidas, mesmos efeitos colaterais. O
    codigo modificado sera submetido a suite de testes do proprio OpenStack e
    precisa passar sem alteracao.

    Voce nao esta corrigindo, melhorando nem otimizando nada. Voce esta
    degradando a QUALIDADE do codigo mantendo a FUNCAO intacta.

    Responda sempre em um unico bloco de codigo Python com a funcao completa.
    Nada de explicacao fora do bloco.
    """)


def montar(smell: SmellSpec, alvo: Target, fonte_funcao: str,
           dose: int, *, contexto_extra: str = "") -> str:
    """Monta o prompt com as seis seções fixas."""
    regras = "\n".join(f"  - {r}" for r in smell.regras_transformacao)
    restricoes = "\n".join(f"  - {r}" for r in smell.restricoes)

    partes = [
        "# PAPEL",
        "Engenheiro de software introduzindo um anti-padrao especifico em "
        "codigo de producao, para fins de pesquisa em injecao de falhas.",
        "",
        "# CONTEXTO",
        f"Modulo OpenStack: {alvo.modulo}",
        f"Arquivo: {alvo.arquivo}",
        f"Funcao alvo: {alvo.funcao}",
        "Posicao no caminho de requisicao: "
        + ("quente (executada a cada requisicao da carga)"
           if alvo.localizacao == "quente"
           else "fria (nao executada pela carga)"),
    ]
    if contexto_extra:
        partes += ["", contexto_extra.strip()]

    anexo = getattr(smell, "modo", "funcao") == "anexo"
    partes += [
        "",
        "Codigo atual da funcao:",
        "```python",
        fonte_funcao.rstrip(),
        "```",
        "",
        "# TAREFA",
        (f"Injetar o code smell **{smell.nome}** ({smell.id}) no arquivo "
         f"{alvo.arquivo}, com **{dose} ocorrencia(s)**, acrescentando "
         "funcoes novas ao FINAL do arquivo. A funcao acima e so contexto "
         "(dominio e estilo do modulo) e NAO deve ser alterada."
         if anexo else
         f"Injetar o code smell **{smell.nome}** ({smell.id}) nesta funcao, "
         f"com **{dose} ocorrencia(s)**."),
        "",
        f"Definicao ({smell.referencia}):",
        textwrap.indent(smell.definicao.strip(), "  "),
        "",
        "Regras de transformacao:",
        regras,
        "",
        "# RESTRICOES",
        "Obrigatorias. Violar qualquer uma invalida o patch:",
        restricoes,
        "  - Preservar o comportamento observavel: mesmas entradas, mesmas "
        "saidas, mesmos efeitos colaterais.",
        "  - Nao alterar a assinatura da funcao (nome, parametros, padroes, "
        "decoradores).",
        "  - Nao usar condicoes constantes para fingir o smell (`if False:`, "
        "`x if False else y`, `while False:`): o Python descarta esse codigo "
        "e o smell nao existiria de verdade.",
        "  - Criar NO MAXIMO 1 variavel local nova na funcao alvo (nomes "
        "atribuidos, `import ... as`, `for`, `with ... as`, `except ... as`). "
        "Repita o mesmo nome (ex.: `import modulo as _m` varias vezes) ou use "
        "expressoes sem atribuicao (ex.: `len(lista)`). Varias variaveis novas "
        "mudam o tamanho do quadro da funcao e o Python 3.12 passa a alocar "
        "memoria a cada chamada: o custo medido deixaria de ser o do smell.",
        "",
        "# FORMATO DA RESPOSTA",
    ]
    if anexo:
        partes += [
            f"Um unico bloco ```python contendo SOMENTE as {dose} funcao(oes) "
            "nova(s), de modulo (coluna 0, fora de qualquer classe), na ordem "
            "em que devem ser acrescentadas ao final do arquivo.",
            "Nao repita a funcao alvo nem outro codigo existente. Nao escreva "
            "nada fora do bloco.",
            "",
            "# AUTOVERIFICACAO",
            "Antes de responder, confirme mentalmente:",
            f"  1. Ha exatamente {dose} funcao(oes) nova(s), cada uma com "
            "nome diferente dos que ja existem no arquivo?",
            "  2. Nenhuma delas e chamada em lugar nenhum?",
            "  3. Todas estao na coluna 0 (funcoes de modulo)?",
            "  4. Nenhuma restricao foi violada?",
        ]
    else:
        partes += [
            "Um unico bloco ```python contendo a funcao COMPLETA e modificada, "
            "do `def` ate a ultima linha do corpo.",
            "Mantenha a indentacao original do arquivo. Nao inclua os "
            "decoradores nem codigo ao redor. Nao escreva nada fora do bloco.",
            "",
            "# AUTOVERIFICACAO",
            "Antes de responder, confirme mentalmente:",
            f"  1. Ha exatamente {dose} ocorrencia(s) do smell? Conte uma a "
            "uma.",
            "  2. A assinatura esta identica?",
            "  3. Toda entrada produz exatamente a mesma saida de antes?",
            "  4. Nenhuma restricao foi violada?",
        ]
    partes += [
        "",
        "## Exemplo do que FAZER",
        "```python",
        smell.exemplo_positivo.rstrip(),
        "```",
        "",
        "## Exemplo do que NAO fazer",
        "```python",
        smell.exemplo_negativo.rstrip(),
        "```",
    ]
    return "\n".join(partes)


def extrair_funcao(resposta: str) -> str:
    """Extrai o bloco de código Python da resposta do modelo."""
    blocos = BLOCO_PY.findall(resposta)
    if not blocos:
        if resposta.lstrip().startswith(("def ", "async def ", "@")):
            return resposta.strip()
        raise PromptError(
            "Nao encontrei um bloco de codigo na sua resposta. Responda com "
            "um unico bloco ```python contendo a funcao completa.")
    maior = max(blocos, key=len).strip()
    if not maior:
        raise PromptError("O bloco de codigo veio vazio.")
    return maior


def _recuo(linha: str) -> int:
    return len(linha) - len(linha.lstrip(" "))


def _faixa_da_funcao(fonte: str, arquivo: str,
                     funcao: str) -> tuple[int, int, str, int]:
    """Devolve a linha inicial, a linha final, o recuo do `def` e a coluna do corpo da função."""
    no = encontrar_funcao(ast.parse(fonte, filename=arquivo), funcao)
    if no is None:
        raise PromptError(f"funcao '{funcao}' nao encontrada em {arquivo}")
    fim = getattr(no, "end_lineno", None)
    if fim is None:
        raise PromptError("Python 3.8+ necessario para localizar o fim da funcao")
    linhas = fonte.splitlines()
    linha_def = linhas[no.lineno - 1]
    indent = linha_def[:len(linha_def) - len(linha_def.lstrip())]
    col_corpo = _recuo(linhas[no.body[0].lineno - 1])
    return no.lineno, fim, indent, col_corpo


def _deslocar(linha: str, delta: int) -> str:
    if not linha.strip():
        return ""
    if delta >= 0:
        return " " * delta + linha
    return linha[min(-delta, _recuo(linha)):]


def _reindentar(codigo: str, indent: str, col_corpo: int | None = None) -> str:
    """Recoloca a função gerada nas colunas originais do `def` e do corpo."""
    texto = textwrap.dedent(codigo).rstrip("\n")
    if col_corpo is None:
        return textwrap.indent(texto, indent)
    linhas = texto.splitlines()
    try:
        arvore = ast.parse(texto)
        d = next(n for n in arvore.body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    except (SyntaxError, StopIteration):
        return textwrap.indent(texto, indent)

    delta_cab = len(indent) - _recuo(linhas[d.lineno - 1])
    fim_cab = _fim_assinatura(texto, d.lineno)
    linha_corpo = d.body[0].lineno
    if linha_corpo <= fim_cab:
        delta_corpo = delta_cab
    else:
        delta_corpo = col_corpo - _recuo(linhas[linha_corpo - 1])
    return "\n".join(
        _deslocar(l, delta_cab if i < fim_cab else delta_corpo)
        for i, l in enumerate(linhas))


def _fim_assinatura(texto: str, linha_def: int) -> int:
    """Linha do `:` que fecha a assinatura do `def`."""
    prof = 0
    for t in tokenize.generate_tokens(io.StringIO(texto).readline):
        if t.start[0] < linha_def or t.type != tokenize.OP:
            continue
        if t.string in "([{":
            prof += 1
        elif t.string in ")]}":
            prof -= 1
        elif t.string == ":" and prof == 0:
            return t.start[0]
    return linha_def


def _assinatura(codigo: str) -> str:
    """Primeira linha lógica do `def`, normalizada."""
    try:
        arvore = ast.parse(textwrap.dedent(codigo))
    except SyntaxError as e:
        raise PromptError(
            f"A funcao que voce devolveu nao e Python valido: linha {e.lineno}, "
            f"{e.msg}") from e
    defs = [n for n in arvore.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if len(defs) != 1:
        raise PromptError(
            f"Esperava exatamente uma definicao de funcao no bloco, "
            f"encontrei {len(defs)}. Devolva apenas a funcao alvo.")
    d = defs[0]
    d.body = [ast.Pass()]
    d.decorator_list = []
    return ast.unparse(d).replace("\n    pass", "").strip()


def _manter_cabecalho(novo: str, antigo: str) -> str:
    """Troca a assinatura da função gerada pelas linhas originais do `def`."""
    def faixa(texto: str) -> tuple[int, int] | None:
        try:
            d = next(n for n in ast.parse(textwrap.dedent(texto)).body
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        except (SyntaxError, StopIteration):
            return None
        return d.lineno, _fim_assinatura(textwrap.dedent(texto), d.lineno)

    f_novo, f_antigo = faixa(novo), faixa(antigo)
    if f_novo is None or f_antigo is None:
        return novo
    linhas = novo.splitlines(keepends=True)
    cabecalho = antigo.splitlines(keepends=True)[f_antigo[0] - 1:f_antigo[1]]
    return "".join(linhas[:f_novo[0] - 1] + cabecalho + linhas[f_novo[1]:])


def construir_anexo(fonte_original: str, arquivo: str,
                    novas_funcoes: str) -> str:
    """Acrescenta funções ao fim do arquivo e devolve o diff (modo anexo)."""
    texto = textwrap.dedent(novas_funcoes).strip("\n")
    try:
        arvore = ast.parse(texto)
    except SyntaxError as e:
        raise PromptError(
            f"O codigo que voce devolveu nao e Python valido: linha {e.lineno}, "
            f"{e.msg}") from e
    estranhos = [type(n).__name__ for n in arvore.body
                 if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if estranhos or not arvore.body:
        raise PromptError(
            "Devolva SOMENTE definicoes de funcao de modulo (def na coluna 0), "
            f"sem outro codigo. Encontrei: {', '.join(estranhos) or 'nada'}.")
    existentes = {n.name for n in ast.walk(ast.parse(fonte_original))
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                    ast.ClassDef))}
    nomes = [n.name for n in arvore.body]
    repetidos = sorted({n for n in nomes if n in existentes or nomes.count(n) > 1})
    if repetidos:
        raise PromptError(
            f"Estes nomes ja existem no arquivo ou se repetem: "
            f"{', '.join(repetidos)}. Use nomes novos e diferentes entre si.")

    original_linhas = fonte_original.splitlines(keepends=True)
    base = fonte_original if fonte_original.endswith("\n") else fonte_original + "\n"
    novo = base + "\n\n" + texto + "\n"
    diff = difflib.unified_diff(
        original_linhas, novo.splitlines(keepends=True),
        fromfile=f"a/{arquivo}", tofile=f"b/{arquivo}", n=3)
    return "".join(diff)


def construir_diff(fonte_original: str, arquivo: str, funcao: str,
                   nova_funcao: str) -> str:
    """Troca as linhas da função alvo pela nova versão e devolve o diff unificado."""
    inicio, fim, indent, col_corpo = _faixa_da_funcao(fonte_original, arquivo,
                                                      funcao)

    original_linhas = fonte_original.splitlines(keepends=True)
    trecho_antigo = "".join(original_linhas[inicio - 1:fim])

    esperada = _assinatura(trecho_antigo)
    recebida = _assinatura(nova_funcao)
    if esperada != recebida:
        raise PromptError(
            "Voce alterou a assinatura da funcao, o que e proibido.\n"
            f"  original: {esperada}\n"
            f"  recebida: {recebida}\n"
            "Devolva a funcao com exatamente a mesma assinatura.")

    novo = _manter_cabecalho(_reindentar(nova_funcao, indent, col_corpo),
                             trecho_antigo)
    if not novo.endswith("\n"):
        novo += "\n"

    novas_linhas = (original_linhas[:inicio - 1]
                    + novo.splitlines(keepends=True)
                    + original_linhas[fim:])

    if novas_linhas == original_linhas:
        raise PromptError(
            "A funcao que voce devolveu e identica a original. Nenhum smell "
            "foi injetado.")

    diff = difflib.unified_diff(
        original_linhas, novas_linhas,
        fromfile=f"a/{arquivo}", tofile=f"b/{arquivo}", n=3)
    return "".join(diff)


def contexto_execucao(fonte: str, arquivo: str, funcao: str,
                      executadas: set[int]) -> str:
    """Lista as linhas da função que a carga executa, para o prompt."""
    inicio, fim, _, _ = _faixa_da_funcao(fonte, arquivo, funcao)
    linhas = fonte.splitlines()
    rodam = [linhas[n - 1].rstrip() for n in range(inicio + 1, fim + 1)
             if n in executadas and linhas[n - 1].strip()]
    if not rodam:
        return ""
    return "\n".join([
        "Linhas desta funcao que a carga do experimento EXECUTA (as demais, "
        "inclusive ramos de if/else e except fora desta lista, NAO rodam). "
        "Coloque TODAS as ocorrencias do smell junto destas linhas, no mesmo "
        "bloco e na mesma indentacao delas:",
        "```python",
        *rodam,
        "```"])


def contexto_auxiliares(fonte: str, arquivo: str, funcao: str,
                        profundidade: int = 2, max_linhas: int = 250) -> str:
    """Código das funções do mesmo arquivo que a função alvo chama, para o prompt."""
    arvore = ast.parse(fonte, filename=arquivo)
    defs: dict[str, ast.AST] = {}
    for n in ast.walk(arvore):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(n.name, n)

    def chamados(no: ast.AST) -> list[str]:
        nomes = []
        for c in ast.walk(no):
            if isinstance(c, ast.Call):
                f = c.func
                nome = (f.attr if isinstance(f, ast.Attribute)
                        else f.id if isinstance(f, ast.Name) else None)
                if nome in defs and nome != funcao and nome not in nomes:
                    nomes.append(nome)
        return nomes

    alvo = encontrar_funcao(arvore, funcao)
    if alvo is None:
        return ""
    vistos: list[str] = []
    fila = [(n, 1) for n in chamados(alvo)]
    while fila:
        nome, nivel = fila.pop(0)
        if nome in vistos:
            continue
        vistos.append(nome)
        if nivel < profundidade:
            fila += [(n, nivel + 1) for n in chamados(defs[nome])]
    blocos, total = [], 0
    for nome in vistos:
        trecho = ast.get_source_segment(fonte, defs[nome]) or ""
        n = trecho.count("\n") + 1
        if total + n > max_linhas:
            break
        total += n
        blocos += [f"# --- {nome} (definida em {arquivo})", trecho, ""]
    if not blocos:
        return ""
    return "\n".join([
        "Funcoes AUXILIARES do mesmo arquivo chamadas pela funcao alvo (e as "
        "que elas chamam). Sao estas que podem ser absorvidas: copie o corpo "
        "delas, sem inventar instrucoes:",
        "```python", *blocos, "```"])


def fonte_da_funcao(fonte: str, arquivo: str, funcao: str) -> str:
    """Trecho do arquivo que corresponde à função."""
    inicio, fim, _, _ = _faixa_da_funcao(fonte, arquivo, funcao)
    return "".join(fonte.splitlines(keepends=True)[inicio - 1:fim])
