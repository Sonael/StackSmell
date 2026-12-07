"""Cenários do Rally que criam e apagam um recurso.

Com `escrita_a_cada: 1`, toda iteração cria e apaga o recurso. Com um valor N maior, uma iteração a
cada N cria e as outras só leem. O recurso é apagado na mesma iteração, para a lista lida não
crescer durante a janela.
"""

from rally.common import cfg
from rally.task import atomic, types, validation
from rally.task import utils as task_utils
from rally_openstack.common import consts
from rally_openstack.task import scenario
from rally_openstack.task.scenarios.keystone import basic as keystone_basic
from rally_openstack.task.scenarios.neutron import utils as neutron_utils
from rally_openstack.task.scenarios.nova import utils as nova_utils


CONF = cfg.CONF


def _escreve(context, escrita_a_cada: int) -> bool:
    return context["iteration"] % escrita_a_cada == 0


@types.convert(image={"type": "glance_image"},
               flavor={"type": "nova_flavor"})
@validation.add("required_services", services=[consts.Service.NOVA])
@validation.add("required_platform", platform="openstack", users=True)
@scenario.configure(name="StackSmell.nova_misto", platform="openstack")
class NovaMisto(nova_utils.NovaScenario):
    """Lista os servidores e, a cada N iterações, cria e apaga um servidor."""

    def run(self, image, flavor, escrita_a_cada=5, detailed=True, **kwargs):
        if _escreve(self.context, escrita_a_cada):
            servidor = self._criar_ou_apagar(image, flavor, **kwargs)
            self._delete_server(servidor)
        else:
            self._list_servers(detailed)

    def _criar_ou_apagar(self, image, flavor, **kwargs):
        """Cria um servidor e o apaga. Se a criação falhar, o servidor também é apagado."""
        nova = self.clients("nova")
        with atomic.ActionTimer(self, "nova.boot_server"):
            servidor = nova.servers.create(self.generate_random_name(),
                                           image, flavor, **kwargs)
            try:
                self.sleep_between(CONF.openstack.nova_server_boot_prepoll_delay)
                return task_utils.wait_for_status(
                    servidor, ready_statuses=["ACTIVE"],
                    update_resource=task_utils.get_from_manager(),
                    timeout=CONF.openstack.nova_server_boot_timeout,
                    check_interval=CONF.openstack.nova_server_boot_poll_interval)
            except Exception:
                try:
                    nova.servers.delete(servidor.id)
                except Exception:  # noqa: BLE001
                    pass
                raise


@validation.add("required_services", services=[consts.Service.NEUTRON])
@validation.add("required_platform", platform="openstack", users=True)
@scenario.configure(name="StackSmell.neutron_misto", platform="openstack")
class NeutronMisto(neutron_utils.NeutronBaseScenario):
    """Lista as redes e, a cada N iterações, cria e apaga uma rede."""

    def run(self, escrita_a_cada=5):
        if _escreve(self.context, escrita_a_cada):
            rede = self.neutron.create_network()
            self.neutron.delete_network(rede["id"])
        else:
            self.neutron.list_networks()


@validation.add("required_platform", platform="openstack", admin=True)
@scenario.configure(name="StackSmell.keystone_misto", platform="openstack")
class KeystoneMisto(keystone_basic.KeystoneBasic):
    """Autentica e valida um token e, a cada N iterações, cria e apaga um projeto."""

    def run(self, escrita_a_cada=5):
        if _escreve(self.context, escrita_a_cada):
            projeto = self.admin_keystone.create_project()
            self.admin_keystone.delete_project(projeto.id)
        else:
            token = self.admin_keystone.fetch_token()
            self.admin_keystone.validate_token(token)
