"""Cria servidores e redes no projeto admin para que as listagens da carga tenham conteúdo.

Os servidores ficam desligados. Pode ser executado mais de uma vez: o que já existe é mantido.

    python deploy/povoar-carga.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import openstack  # noqa: E402
from stacksmell.config import carregar  # noqa: E402

N_REDES = 20
N_VMS = 12
LOTE = 4
IMAGEM = "cirros-0.6.3-aarch64-disk"
FLAVOR = "cirros256"

cfg = carregar()
os.environ.update(cfg.openstack.as_env())
c = openstack.connect()
pid = c.current_project_id

print("== 1. cota do admin: instances=25 cores=30")
c.set_compute_quotas(pid, instances=25, cores=30)

print(f"== 2. {N_REDES} redes + sub-redes")
existentes = {n.name: n for n in c.network.networks(project_id=pid)}
redes = []
for i in range(1, N_REDES + 1):
    nome = f"sb-carga-net-{i:02d}"
    net = existentes.get(nome) or c.network.create_network(name=nome)
    if not list(c.network.subnets(network_id=net.id)):
        c.network.create_subnet(name=f"{nome}-sub", network_id=net.id,
                                ip_version=4, cidr=f"10.20.{i}.0/24")
    redes.append(net)
print(f"   {len(redes)} redes prontas")

print(f"== 3. {N_VMS} servidores (lotes de {LOTE}, boot emulado)")
img = sorted((i for i in c.image.images() if i.name == IMAGEM), key=lambda i: i.id)[0]
flv = c.compute.find_flavor(FLAVOR)
ja = {s.name for s in c.compute.servers()}
for ini in range(1, N_VMS + 1, LOTE):
    lote = []
    for i in range(ini, min(ini + LOTE, N_VMS + 1)):
        nome = f"sb-carga-vm-{i:02d}"
        if nome not in ja:
            lote.append(c.compute.create_server(
                name=nome, image_id=img.id, flavor_id=flv.id,
                networks=[{"uuid": redes[0].id}]))
    for s in lote:
        s = c.compute.wait_for_server(s, status="ACTIVE", failures=["ERROR"],
                                      interval=5, wait=600)
        print(f"   {s.name}: {s.status}")

print("== 4. desligando todos (SHUTOFF)")
for s in c.compute.servers():
    if s.name.startswith("sb-carga-vm-") and s.status == "ACTIVE":
        c.compute.stop_server(s)
time.sleep(5)
for s in c.compute.servers():
    if s.name.startswith("sb-carga-vm-") and s.status != "SHUTOFF":
        c.compute.wait_for_server(s, status="SHUTOFF", interval=5, wait=300)

vms = [s for s in c.compute.servers() if s.name.startswith("sb-carga-vm-")]
print("== FIM:", len(vms), "servidores",
      {st: sum(1 for s in vms if s.status == st) for st in {s.status for s in vms}},
      "|", len(list(c.network.networks(project_id=pid))), "redes no admin")
