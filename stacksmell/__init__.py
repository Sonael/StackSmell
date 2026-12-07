"""Inserção de code smells em serviços do OpenStack com um modelo de linguagem e medição do efeito.

    config, catalog, remote, workspace   núcleo
    profiling                            Etapa 1: escolha da função alvo
    llm, agent, gates, detectors         Etapa 2: geração e validação dos patches
    workload, metrics, runner            Etapa 3: execução das rodadas
    analysis                             Etapa 4: consolidação, estatística e figuras
"""

__version__ = "0.1.0"
