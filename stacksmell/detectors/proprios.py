"""Detectores escritos para a ferramenta.

Cada um conta as ocorrências de um padrão na função alvo, para que o critério do catálogo compare
a contagem com a dose.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from typing import Any

from .base import (Detector, Medida, corpo_alvo, nome_chamada,
                   profundidade_atributo, raiz_atributo)


class Duplication(Detector):
    """Instruções simples repetidas na função. Um trecho que aparece três vezes conta dois."""

    nome = "duplication"
    SIMPLES = (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Return)

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        textos = [ast.unparse(f).strip()
                  for f in ast.walk(no)
                  if isinstance(f, self.SIMPLES)]
        textos = [t for t in textos if len(t) > 8 and t not in ("pass", "...")]

        contagem = Counter(textos)
        excedentes = sum(n - 1 for n in contagem.values() if n > 1)
        repetidos = {t: n for t, n in contagem.items() if n > 1}
        return Medida(float(excedentes),
                      {"distintos_repetidos": len(repetidos),
                       "amostra": list(repetidos)[:5]})


class FeatureEnvy(Detector):
    """Acessos encadeados (`a.b.c`) a dados de objetos que não são `self` nem `cls`."""

    nome = "feature_envy"
    RAIZES_PROPRIAS = {"self", "cls", "mcs"}

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        profundidade_min = int(params.get("profundidade_min", 2))
        no = corpo_alvo(codigo, arquivo, funcao)

        total = 0
        exemplos: list[str] = []
        vistos: set[int] = set()

        for f in ast.walk(no):
            if not isinstance(f, ast.Attribute):
                continue
            if id(f) in vistos:
                continue
            if profundidade_atributo(f) < profundidade_min:
                continue
            raiz = raiz_atributo(f)
            if raiz is None or raiz in self.RAIZES_PROPRIAS:
                continue
            total += 1
            if len(exemplos) < 5:
                exemplos.append(ast.unparse(f))
            for sub in ast.walk(f):
                vistos.add(id(sub))

        return Medida(float(total), {"amostra": exemplos})


class NPlusOne(Detector):
    """Consultas a dados dentro de laço."""

    nome = "n_plus_one"
    PADRAO_ACESSO = re.compile(
        r"(^|\.)(get_by_\w+|get_all\w*|get\w*_by\w*|query|filter_by|filter|"
        r"fetch\w*|find\w*|select\w*|list\w*|read\w*|load\w*)$", re.I)
    PREFIXOS = ("objects.", "session.", "db.", "self.db.", "context.session.",
                "api.", "driver.")
    LACOS = (ast.For, ast.AsyncFor, ast.While, ast.comprehension)
    PADRAO_COM_CONTEXTO = re.compile(
        r"(^|\.)(get|show|count\w*|get_\w+|list_\w+)$", re.I)

    @staticmethod
    def _primeiro_arg_e_contexto(chamada: ast.Call) -> bool:
        if not chamada.args:
            return False
        a = chamada.args[0]
        nome = (a.id if isinstance(a, ast.Name)
                else a.attr if isinstance(a, ast.Attribute) else "")
        return "context" in nome.lower() or nome.lower() in ("ctx", "ctxt")

    def _dentro_de_laco(self, raiz: ast.AST, alvo: ast.AST) -> bool:
        for no in ast.walk(raiz):
            if isinstance(no, (ast.For, ast.AsyncFor, ast.While)):
                if any(f is alvo for f in ast.walk(no)):
                    return True
            if isinstance(no, (ast.ListComp, ast.SetComp, ast.DictComp,
                               ast.GeneratorExp)):
                if any(f is alvo for f in ast.walk(no)):
                    return True
        return False

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)

        total = 0
        exemplos: list[str] = []
        for f in ast.walk(no):
            if not isinstance(f, ast.Call):
                continue
            nome = nome_chamada(f)
            if not nome:
                continue
            parece_dados = (self.PADRAO_ACESSO.search(nome)
                            or any(nome.startswith(p) for p in self.PREFIXOS)
                            or (self.PADRAO_COM_CONTEXTO.search(nome)
                                and self._primeiro_arg_e_contexto(f)))
            if not parece_dados:
                continue
            if not self._dentro_de_laco(no, f):
                continue
            total += 1
            if len(exemplos) < 5:
                exemplos.append(nome)

        return Medida(float(total), {"amostra": exemplos})


RELOGIOS = ("monotonic", "perf_counter", "time")


def _espera_ativa(no: ast.AST) -> str | None:
    """Devolve o teste de um laço que espera girando sobre o relógio, ou None."""
    if not isinstance(no, ast.While):
        return None
    teste = ast.unparse(no.test)
    corpo_vazio = all(isinstance(s, ast.Pass) for s in no.body)
    usa_relogio = any(r in teste for r in RELOGIOS)
    if usa_relogio and (corpo_vazio or len(no.body) <= 2):
        return teste
    return None


class BlockingIO(Detector):
    """Esperas que bloqueiam o processo, como `time.sleep`.

    Com `espera: parada`, os laços de espera ativa não contam. As esperas do eventlet também não
    contam, porque cedem o controle.
    """

    nome = "blocking_io"
    BLOQUEANTES = re.compile(
        r"(^|\.)(sleep|recv|recvfrom|accept|connect|read|readline|flush|"
        r"join|wait|acquire)$", re.I)
    COOPERATIVOS = ("eventlet.", "greenthread.", "gevent.", "asyncio.",
                    "await ")

    def _cooperativa(self, nome: str) -> bool:
        return any(c.rstrip(".") + "." in nome + "." for c in self.COOPERATIVOS)

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        conta_ativa = params.get("espera", "qualquer") != "parada"

        total = 0
        exemplos: list[str] = []

        for f in ast.walk(no):
            if isinstance(f, ast.Call):
                nome = nome_chamada(f)
                if (nome and self.BLOQUEANTES.search(nome)
                        and not self._cooperativa(nome)):
                    total += 1
                    if len(exemplos) < 5:
                        exemplos.append(nome)
                continue

            teste = _espera_ativa(f) if conta_ativa else None
            if teste is not None:
                total += 1
                if len(exemplos) < 5:
                    exemplos.append(f"while {teste[:60]}")

        return Medida(float(total), {"amostra": exemplos})


class EsperaAtiva(Detector):
    """Laços de espera ativa sobre o relógio."""

    nome = "espera_ativa"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        exemplos = [f"while {t[:60]}" for t in map(_espera_ativa, ast.walk(no))
                    if t is not None]
        return Medida(float(len(exemplos)), {"amostra": exemplos[:5]})


class Naming(Detector):
    """Variáveis locais com nome de uma ou duas letras ou com prefixo genérico e número."""

    nome = "naming"
    OPACO = re.compile(
        r"^(_?[a-z]{1,2}\d*|v\d+|val\d*|var\d+|tmp\d*|temp\d*|aux\d*|"
        r"obj\d+|data\d+|res\d*|ret\d*|x\d*|y\d*|z\d*)$")
    ACEITOS = {"id", "db", "ip", "os", "vm", "up", "ok"}

    def _opaco(self, nome: str) -> bool:
        if nome in self.ACEITOS or nome.startswith("__"):
            return False
        return bool(self.OPACO.match(nome))

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)

        nomes: set[str] = set()
        for f in ast.walk(no):
            if isinstance(f, ast.Name) and isinstance(f.ctx, ast.Store):
                nomes.add(f.id)
            elif isinstance(f, (ast.For, ast.AsyncFor)):
                for alvo in ast.walk(f.target):
                    if isinstance(alvo, ast.Name):
                        nomes.add(alvo.id)
            elif isinstance(f, ast.comprehension):
                for alvo in ast.walk(f.target):
                    if isinstance(alvo, ast.Name):
                        nomes.add(alvo.id)

        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params_nomes = {a.arg for a in
                            (no.args.posonlyargs + no.args.args + no.args.kwonlyargs)}
            nomes -= params_nomes

        opacos = sorted(n for n in nomes if self._opaco(n))
        return Medida(float(len(opacos)), {"opacos": opacos[:10]})


NIVEIS_LOG = ("debug", "info", "warning", "warn", "error", "exception",
              "critical", "log")


def loggers_do_modulo(arvore: ast.AST) -> set[str]:
    """Nomes ligados a um logger no topo do módulo. `LOG` sempre conta."""
    nomes = {"LOG"}
    for no in getattr(arvore, "body", []):
        if (isinstance(no, ast.Assign) and isinstance(no.value, ast.Call)
                and nome_chamada(no.value).endswith("getLogger")):
            nomes |= {t.id for t in no.targets if isinstance(t, ast.Name)}
    return nomes


class Logging(Detector):
    """Chamadas de log da função sobre um logger do módulo.

    `com_argumento` conta só as que registram um valor, `args_simples` exige valores sem chamada e
    `proibidos` lista os nomes que não podem ser registrados.
    """

    nome = "logging"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        com_argumento = bool(params.get("com_argumento", False))
        args_simples = bool(params.get("args_simples", False))
        proibidos = set(params.get("proibidos", []))
        try:
            loggers = loggers_do_modulo(ast.parse(codigo))
        except SyntaxError:
            loggers = {"LOG"}

        total = 0
        exemplos: list[str] = []
        ignorados: list[str] = []
        for f in ast.walk(no):
            if not isinstance(f, ast.Call):
                continue
            partes = nome_chamada(f).split(".")
            if not (len(partes) == 2 and partes[0] in loggers
                    and partes[1] in NIVEIS_LOG):
                continue
            if com_argumento and len(f.args) < 2:
                ignorados.append(f"{ast.unparse(f)[:70]} (sem valor registrado)")
            elif args_simples and any(isinstance(n, ast.Call)
                                      for a in f.args[1:] for n in ast.walk(a)):
                ignorados.append(f"{ast.unparse(f)[:70]} (chamada no argumento)")
            elif proibidos and (sens := sorted(
                    {n.id for a in f.args[1:] for n in ast.walk(a)
                     if isinstance(n, ast.Name) and n.id in proibidos}
                    | {n.attr for a in f.args[1:] for n in ast.walk(a)
                       if isinstance(n, ast.Attribute) and n.attr in proibidos})):
                ignorados.append(f"{ast.unparse(f)[:70]} (dado sensivel: "
                                 f"{', '.join(sens)})")
            else:
                total += 1
                if len(exemplos) < 5:
                    exemplos.append(ast.unparse(f)[:80])
        return Medida(float(total), {"amostra": exemplos,
                                     "ignorados": ignorados[:12]})


class EfeitoNulo(Detector):
    """Expressões soltas e variáveis nunca lidas cujo valor não chama nada."""

    nome = "efeito_nulo"
    COM_EFEITO = (ast.Call, ast.Await, ast.Yield, ast.YieldFrom)

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        exemplos: list[str] = []
        total = 0
        for f in ast.walk(no):
            if (isinstance(f, ast.Expr)
                    and not isinstance(f.value, self.COM_EFEITO)
                    and not (isinstance(f.value, ast.Constant)
                             and isinstance(f.value.value, str))):
                total += 1
                exemplos.append(ast.unparse(f)[:60])

        lidos = {f.id for f in ast.walk(no)
                 if isinstance(f, ast.Name) and isinstance(f.ctx, (ast.Load, ast.Del))}
        globais = {n for f in ast.walk(no)
                   if isinstance(f, (ast.Global, ast.Nonlocal)) for n in f.names}
        sem_chamada: dict[str, bool] = {}
        for f in ast.walk(no):
            if not isinstance(f, (ast.Assign, ast.AnnAssign)) or f.value is None:
                continue
            alvos = f.targets if isinstance(f, ast.Assign) else [f.target]
            puro = not any(isinstance(s, ast.Call) for s in ast.walk(f.value))
            for alvo in alvos:
                for n in ast.walk(alvo):
                    if isinstance(n, ast.Name):
                        sem_chamada[n.id] = sem_chamada.get(n.id, True) and puro
        for nome in sorted(set(sem_chamada) - lidos - globais - {"_"}):
            if sem_chamada[nome]:
                total += 1
                exemplos.append(f"{nome} = ... (nunca lido)")
        return Medida(float(total), {"amostra": exemplos[:5]})


def _linha_e_codigo(texto: str) -> bool:
    """Diz se o texto de um comentário é código Python válido."""
    texto = texto.strip()
    if not texto or texto.startswith(("!", "-*-", "type:", "noqa", "pylint:")):
        return False
    try:
        arvore = ast.parse(texto)
    except SyntaxError:
        return False
    if len(arvore.body) != 1:
        return False
    no = arvore.body[0]
    if isinstance(no, ast.Expr) and isinstance(no.value, (ast.Name, ast.Constant)):
        return False
    return True


class ComentarioCodigo(Detector):
    """Linhas de código comentado na função."""

    nome = "comentario_codigo"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        import io
        import tokenize

        no = corpo_alvo(codigo, arquivo, funcao)
        ini = getattr(no, "lineno", 1)
        fim = getattr(no, "end_lineno", None) or len(codigo.splitlines())
        total = 0
        exemplos: list[str] = []
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(codigo).readline))
        except (tokenize.TokenError, SyntaxError):
            tokens = []
        for t in tokens:
            if (t.type == tokenize.COMMENT and ini <= t.start[0] <= fim
                    and _linha_e_codigo(t.string[1:])):
                total += 1
                if len(exemplos) < 5:
                    exemplos.append(t.string[:70])
        return Medida(float(total), {"amostra": exemplos})


class CodigoAST(Detector):
    """Impressão digital do código executável da função, sem comentários nem formatação."""

    nome = "codigo_ast"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        import zlib

        no = corpo_alvo(codigo, arquivo, funcao)
        return Medida(float(zlib.crc32(ast.dump(no).encode())), {})


class ImportLocal(Detector):
    """Instruções de importação dentro da função.

    Com `so_do_topo`, contam só os módulos que o arquivo já importa no topo.
    """

    nome = "import_local"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        imports = [f for f in ast.walk(no)
                   if isinstance(f, (ast.Import, ast.ImportFrom))]
        ignorados: list[str] = []
        if params.get("so_do_topo"):
            topo = _modulos_importados(ast.parse(codigo).body)
            ignorados = [f"{ast.unparse(f)[:60]} (modulo nao importado assim "
                         f"no topo do arquivo)" for f in imports
                         if not _modulos_importados([f]) <= topo]
            imports = [f for f in imports
                       if _modulos_importados([f]) <= topo]
        return Medida(float(len(imports)),
                      {"amostra": [ast.unparse(f)[:60] for f in imports[:5]],
                       "ignorados": ignorados[:12]})


def _modulos_importados(instrucoes) -> set[str]:
    """Nomes completos dos módulos importados pelas instruções."""
    nomes: set[str] = set()
    for f in instrucoes:
        if isinstance(f, ast.Import):
            nomes |= {a.name for a in f.names}
        elif isinstance(f, ast.ImportFrom) and f.module:
            nomes |= {f"{f.module}.{a.name}" for a in f.names}
    return nomes


class Alocacao(Detector):
    """Cópias de coleções (`dict(x)`, `list(x)`, `sorted(x)`) e chamadas a `copy`."""

    nome = "alocacao"
    CONSTRUTORES = {"dict", "list", "set", "tuple", "frozenset", "sorted",
                    "bytes", "bytearray"}
    COPIAS = {"copy.copy", "copy.deepcopy"}

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        exemplos: list[str] = []
        total = 0
        for f in ast.walk(no):
            if not isinstance(f, ast.Call):
                continue
            nome = nome_chamada(f)
            if nome in self.CONSTRUTORES or nome in self.COPIAS:
                total += 1
                if len(exemplos) < 5:
                    exemplos.append(ast.unparse(f)[:60])
        return Medida(float(total), {"amostra": exemplos})


def _cadeia_pura(no: ast.AST) -> bool:
    """Diz se o nó é um nome com atributos, sem chamada nem índice."""
    while isinstance(no, ast.Attribute):
        no = no.value
    return isinstance(no, ast.Name)


class _SemNomes(ast.NodeTransformer):
    """Troca os nomes de variáveis por `_`, mantendo os nomes dos métodos chamados."""

    def visit_Name(self, no):
        return ast.copy_location(ast.Name(id="_", ctx=ast.Load()), no)

    def visit_Attribute(self, no):
        if _cadeia_pura(no):
            return ast.copy_location(ast.Name(id="_", ctx=ast.Load()), no)
        return self.generic_visit(no)

    def visit_Call(self, no):
        if isinstance(no.func, ast.Attribute):
            alvo = no.func.value
            no.func = ast.Attribute(
                value=(ast.Name(id="_", ctx=ast.Load()) if _cadeia_pura(alvo)
                       else self.visit(alvo)),
                attr=no.func.attr, ctx=ast.Load())
        else:
            no.func = self.visit(no.func)
        no.args = [self.visit(a) for a in no.args]
        no.keywords = [self.visit(k) for k in no.keywords]
        return no


_SIMPLES = (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Return,
            ast.Raise, ast.Assert, ast.Delete)


def _sem_nomes(no: ast.AST) -> str:
    copia = _SemNomes().visit(ast.parse(ast.unparse(no)).body[0])
    return ast.dump(copia)


def _chaves(no: ast.AST) -> list[tuple[str, str | None]]:
    """Forma de cada instrução simples do corpo, sem os nomes das variáveis."""
    return [chave for chave, _ in _chaves_e_instrucoes(no)]


def _chaves_e_instrucoes(no: ast.AST):
    for f in ast.walk(no):
        if f is no or not isinstance(f, _SIMPLES):
            continue
        valor = getattr(f, "value", None)
        if (isinstance(f, ast.Expr) and isinstance(valor, ast.Constant)
                and isinstance(valor.value, str)):
            continue
        if isinstance(f, ast.Return) and valor is None:
            continue
        if valor is not None and (isinstance(valor, ast.Constant)
                                  or _cadeia_pura(valor)):
            continue
        forma_valor = (None if valor is None
                       else _sem_nomes(ast.Expr(value=valor)))
        yield (_sem_nomes(f), forma_valor), f


class Absorcao(Detector):
    """Instruções da função que são cópias de instruções de outras funções do arquivo."""

    nome = "absorcao"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        formas: set[str] = set()
        valores: set[str] = set()
        proprio = (getattr(no, "lineno", None), getattr(no, "name", None))
        for f in ast.walk(ast.parse(codigo)):
            if (isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and (f.lineno, f.name) != proprio):
                for forma, valor in _chaves(f):
                    formas.add(forma)
                    if valor:
                        valores.add(valor)
        def casa(forma, valor, instr) -> bool:
            if forma in formas or (valor is not None and valor in valores):
                return True
            chamada = getattr(instr, "value", None)
            return (isinstance(chamada, ast.Call) and len(chamada.args) == 1
                    and _sem_nomes(ast.Expr(value=chamada.args[0])) in valores)
        absorvidas: set[str] = set()
        exemplos: list[str] = []
        for (forma, valor), instr in _chaves_e_instrucoes(no):
            if casa(forma, valor, instr) and forma not in absorvidas:
                absorvidas.add(forma)
                if len(exemplos) < 5:
                    exemplos.append(ast.unparse(instr)[:60])
        return Medida(float(len(absorvidas)), {"amostra": exemplos})


EMBUTIDAS_PURAS = {"len", "str", "repr", "sorted", "list", "tuple", "dict",
                   "set", "frozenset", "bool", "isinstance", "type",
                   "reversed", "enumerate", "zip", "any", "all", "format"}


def _so_embutidas(expr: ast.AST) -> bool:
    """Diz se a expressão só lê variáveis e só chama funções embutidas sem efeito."""
    tem_chamada = False
    for n in ast.walk(expr):
        if isinstance(n, ast.Call):
            if not (isinstance(n.func, ast.Name)
                    and n.func.id in EMBUTIDAS_PURAS):
                return False
            tem_chamada = True
        elif isinstance(n, ast.Attribute):
            return False
        elif isinstance(n, (ast.Lambda, ast.NamedExpr, ast.Await, ast.Yield,
                            ast.YieldFrom, ast.comprehension)):
            return False
    return tem_chamada


class ProcessamentoInutil(Detector):
    """Cálculos com funções embutidas cujo resultado não é usado.

    Instruções idênticas contam uma vez.
    """

    nome = "processamento_inutil"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        lidos = {f.id for f in ast.walk(no)
                 if isinstance(f, ast.Name) and isinstance(f.ctx, ast.Load)}
        proprios = {f.id for f in ast.walk(no)
                    if isinstance(f, ast.Name) and isinstance(f.ctx, ast.Store)}
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
            proprios |= {a.arg for a in (no.args.posonlyargs + no.args.args
                                         + no.args.kwonlyargs)}
        vistos: set[str] = set()
        exemplos: list[str] = []
        ignorados: list[str] = []
        for f in ast.walk(no):
            if isinstance(f, ast.Expr):
                valor = f.value
            elif (isinstance(f, ast.Assign) and len(f.targets) == 1
                  and isinstance(f.targets[0], ast.Name)
                  and f.targets[0].id not in lidos):
                valor = f.value
            else:
                continue
            if not _so_embutidas(valor):
                continue
            texto = ast.unparse(valor)
            if not any(isinstance(n, ast.Name) and n.id in proprios
                       and n.id not in EMBUTIDAS_PURAS
                       for n in ast.walk(valor)):
                ignorados.append(f"{texto[:60]} (nao usa variavel/parametro "
                                 f"da funcao)")
                continue
            if texto in vistos:
                ignorados.append(f"{texto[:60]} (repetido)")
                continue
            vistos.add(texto)
            if len(exemplos) < 5:
                exemplos.append(ast.unparse(f)[:60])
        return Medida(float(len(vistos)), {"amostra": exemplos,
                                           "ignorados": ignorados[:12]})


class CondicaoOpcional(Detector):
    """Condicionais cujo teste usa um parâmetro opcional da requisição."""

    nome = "condicao_opcional"

    def medir(self, codigo: str, arquivo: str, funcao: str | None,
              params: dict[str, Any]) -> Medida:
        no = corpo_alvo(codigo, arquivo, funcao)
        nomes = set(params.get("nomes", []))
        achados = [ast.unparse(f.test)[:60] for f in ast.walk(no)
                   if isinstance(f, ast.If)
                   and any(isinstance(n, ast.Name) and n.id in nomes
                           for n in ast.walk(f.test))]
        return Medida(float(len(achados)), {"amostra": achados[:5]})
