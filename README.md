# StackSmell

Ferramenta que insere *code smells* de modo controlado em serviços do OpenStack, com o apoio de um modelo de
linguagem de grande porte (LLM), e compara cada serviço sem e com o *smell*, sob a mesma carga de trabalho.

## Etapas

| Etapa | Script | O que faz |
|---|---|---|
| 1. Caracterização | `scripts/01_characterize.py` | escolhe a função que vai receber os *smells* |
| 2. Geração | `scripts/02_generate_patches.py` | gera e valida os *patches* (única etapa que usa o LLM) |
| 3. Execução | `scripts/03_run_experiment.py` | aplica cada *patch* e mede o serviço sem e com o *smell* |
| 4. Análise | `scripts/04_analyze.py` | consolida as medições e faz os testes estatísticos |

A etapa de geração grava os *patches* em arquivos. A etapa de execução usa só esses arquivos, sem chamar o
modelo, de modo que os experimentos podem ser repetidos com os mesmos *patches*.

## Estrutura

```
config/
  experiment.yaml      serviços, cargas de trabalho, experimentos e parâmetros da geração
  catalog/             um arquivo por code smell
  rally/               tarefas do Rally e cenários próprios (plugins/)
stacksmell/
  profiling/           etapa 1
  llm/ agent/          etapa 2: modelo, prompt, geração e avaliação
  gates/ detectors/    etapa 2: verificações e detectores
  workload/ metrics/ runner/   etapa 3: Rally, Prometheus e execução
  analysis/            etapa 4
scripts/               um script por etapa e scripts de calibração
deploy/                scripts de preparação da máquina alvo
tests/                 testes da ferramenta
patches/               os 24 patches avaliados no estudo de caso
patches_originais/     patch gerado pelo modelo, para os quatro patches editados manualmente
```

## Ambiente

A ferramenta usa duas máquinas.

| Máquina | Programas |
|---|---|
| Máquina alvo | OpenStack (DevStack), Node Exporter (porta 9100) e Process Exporter (porta 9256) |
| Máquina de controle | StackSmell, Rally e Prometheus (porta 9090) |

A máquina de controle acessa a máquina alvo por SSH, com o usuário `stack`. O Process Exporter precisa de um
grupo para cada nome listado em `grupos_processo` e em `grupos_compartilhados` no `config/experiment.yaml`. No
Rally, o ambiente `devstack-admin` deve usar o usuário `admin` já existente no OpenStack.

No estudo de caso, a máquina alvo tinha Ubuntu 24.04, OpenStack 2025.2 e Python 3.12, e a máquina de controle
tinha Rally 5.1.1 e Prometheus 3.15.0.

## Instalação

Na máquina de controle:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # preencha o acesso por SSH, o OpenStack e a chave do Gemini
```

Na máquina alvo, `deploy/instalar-deps-teste.sh` instala as dependências dos testes do OpenStack. Na máquina
de controle, `deploy/povoar-carga.py` cria os servidores e as redes que as tarefas de leitura listam.

## Uso

```bash
python scripts/00_smoke_test.py                                    # confere o ambiente
python scripts/01_characterize.py --estatico --cobertura --frequencia
python scripts/02_generate_patches.py
python scripts/03_run_experiment.py --simular                      # só planeja e estima o tempo
python scripts/03_run_experiment.py
python scripts/03_run_experiment.py --retomar                      # continua de onde parou
python scripts/04_analyze.py
```

Para repetir os experimentos com os *patches* do estudo de caso, copie a pasta `patches/` para `data/patches/`
e execute a partir da etapa 3.

## Catálogo de *code smells*

Cada arquivo de `config/catalog/` traz a definição do *smell*, as regras de inserção, as restrições, exemplos e
o detector que conta as ocorrências. Para acrescentar um *smell*, basta criar um arquivo novo.

| Arquivo | *Code smell* | Estudo de caso |
|---|---|---|
| `blocking_io` | espera bloqueante | sim |
| `commented_out_code` | código comentado | sim |
| `dead_code` | código morto | sim |
| `duplicated_code` | código duplicado | sim |
| `excessive_logging` | *log* excessivo | sim |
| `import_inside_function` | *import* dentro de função | sim |
| `nested_conditionals` | condicionais aninhadas | sim |
| `unnecessary_processing` | processamento desnecessário | sim |
| `excessive_dynamic_allocation` | alocação dinâmica excessiva | não |
| `feature_envy` | *feature envy* | não |
| `long_method` | método longo | não |
| `n_plus_one_query` | consulta N+1 | não |
| `poor_naming` | nomes pouco claros | não |

## Verificações de um *patch*

Cada *patch* passa por sete verificações, da mais barata para a mais cara. No código, cada verificação é um
portão (`stacksmell/gates/`).

| Ordem | Portão | O que confere |
|---|---|---|
| 1 | `aplica` | o *patch* aplica e o arquivo resultante é Python válido |
| 2 | `raio` | só o arquivo e a função alvo foram alterados |
| 3 | `variaveis` | no máximo uma variável local nova na função |
| 4 | `detector` | o *smell* foi inserido na dose pedida |
| 5 | `cobertura` | as ocorrências estão em linhas que a carga de trabalho executa |
| 6 | `testes` | os testes do OpenStack continuam passando |
| 7 | `boot` | o serviço reinicia e responde |

Quando uma verificação reprova o *patch*, a mensagem de erro volta ao modelo como novo pedido. O *patch*
aprovado é avaliado por um segundo modelo.

## *Patches* do estudo de caso

A pasta `patches/` tem os 24 *patches* avaliados, um para cada combinação de serviço (Nova, Neutron e Keystone)
e *smell*, todos com dez ocorrências. Cada pasta tem estes arquivos:

| Arquivo | Conteúdo |
|---|---|
| `patch.diff` | a alteração |
| `metadata.json` | serviço, *smell*, dose, função alvo e *commit* base |
| `generation.jsonl` | uma linha por tentativa, com o *prompt*, a resposta e as verificações |
| `gates.json` | resultado das verificações |
| `static_delta.json` | contagens dos detectores antes e depois |
| `judge.json` | avaliação do segundo modelo |

Quatro *patches* tiveram uma edição manual, registrada no campo `edicao_manual` do `metadata.json`. O *patch*
gerado pelo modelo, antes da edição, está em `patches_originais/`.

As funções alvo foram `nova/api/openstack/wsgi.py::_process_stack`,
`neutron/pecan_wsgi/hooks/policy_enforcement.py::after` e
`keystone/common/rbac_enforcer/enforcer.py::enforce_call`.

## Testes

```bash
python -m pytest tests -q
```

Os testes rodam sem a máquina alvo, sem o Prometheus, sem o Rally e sem a chave do modelo.

## Termos usados no código

| No código | Significado |
|---|---|
| portão | verificação de um *patch* |
| dose | número de ocorrências do *smell* no *patch* |
| rodada | experimento: duas janelas de medição, uma sem e outra com o *smell* |
| `baseline` e `injetado` | janela sem o *smell* e janela com o *smell* |
| bateria | conjunto de rodadas definido no `experiment.yaml` |
| `quente` | função executada pela carga de trabalho |
| `__sem_patch__` | experimento de controle, em que nenhum *patch* é aplicado |

## Licença

O StackSmell é distribuído sob a GNU Affero General Public License, versão 3 (arquivo `LICENSE`). Os trechos de
código do OpenStack presentes nos *patches* continuam sob a licença Apache 2.0.
