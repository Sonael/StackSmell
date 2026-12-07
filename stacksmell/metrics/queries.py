"""Consultas PromQL.

As métricas `namedprocess_namegroup_*` vêm do process-exporter e medem cada grupo de processos. As
métricas `node_*` vêm do Node Exporter e medem a máquina inteira.
"""

from __future__ import annotations

JANELA_RATE = "30s"


def _grupos(nomes: list[str]) -> str:
    return "|".join(nomes)


def cpu_processo(grupos: list[str], janela: str = JANELA_RATE) -> str:
    return (f'sum(rate(namedprocess_namegroup_cpu_seconds_total'
            f'{{groupname=~"{_grupos(grupos)}"}}[{janela}])) * 100')


def memoria_processo(grupos: list[str]) -> str:
    return (f'sum(namedprocess_namegroup_memory_bytes'
            f'{{groupname=~"{_grupos(grupos)}",memtype="resident"}}) / 1024 / 1024')


def threads_processo(grupos: list[str]) -> str:
    return (f'sum(namedprocess_namegroup_num_threads'
            f'{{groupname=~"{_grupos(grupos)}"}})')


def descritores_processo(grupos: list[str]) -> str:
    return (f'sum(namedprocess_namegroup_open_filedesc'
            f'{{groupname=~"{_grupos(grupos)}"}})')


def io_leitura_processo(grupos: list[str], janela: str = JANELA_RATE) -> str:
    return (f'sum(rate(namedprocess_namegroup_read_bytes_total'
            f'{{groupname=~"{_grupos(grupos)}"}}[{janela}]))')


def io_escrita_processo(grupos: list[str], janela: str = JANELA_RATE) -> str:
    return (f'sum(rate(namedprocess_namegroup_write_bytes_total'
            f'{{groupname=~"{_grupos(grupos)}"}}[{janela}]))')


def cpu_host(janela: str = JANELA_RATE) -> str:
    return f'100 - (avg(rate(node_cpu_seconds_total{{mode="idle"}}[{janela}])) * 100)'


def memoria_host() -> str:
    return ('(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)'
            ' * 100')


def disco_leitura_host(janela: str = JANELA_RATE) -> str:
    return f'sum(rate(node_disk_read_bytes_total[{janela}])) / 1024 / 1024'


def disco_escrita_host(janela: str = JANELA_RATE) -> str:
    return f'sum(rate(node_disk_written_bytes_total[{janela}])) / 1024 / 1024'


def rede_rx_host(janela: str = JANELA_RATE) -> str:
    return (f'sum(rate(node_network_receive_bytes_total'
            f'{{device!="lo"}}[{janela}])) / 1024 / 1024')


def rede_tx_host(janela: str = JANELA_RATE) -> str:
    return (f'sum(rate(node_network_transmit_bytes_total'
            f'{{device!="lo"}}[{janela}])) / 1024 / 1024')


def conjunto(grupos: list[str]) -> dict[str, str]:
    """Consultas feitas em cada janela, pelo nome da coluna."""
    return {
        "cpu_proc_pct": cpu_processo(grupos),
        "mem_proc_mb": memoria_processo(grupos),
        "threads": threads_processo(grupos),
        "fds": descritores_processo(grupos),
        "io_leitura_bps": io_leitura_processo(grupos),
        "io_escrita_bps": io_escrita_processo(grupos),
        "cpu_host_pct": cpu_host(),
        "mem_host_pct": memoria_host(),
        "disco_leitura_mbps": disco_leitura_host(),
        "disco_escrita_mbps": disco_escrita_host(),
        "rede_rx_mbps": rede_rx_host(),
        "rede_tx_mbps": rede_tx_host(),
    }
