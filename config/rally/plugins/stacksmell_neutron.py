"""Cenário do Rally que lista as redes, sem criar recursos."""

from rally.task import validation
from rally_openstack.common import consts
from rally_openstack.task import scenario
from rally_openstack.task.scenarios.neutron import utils


@validation.add("required_services", services=[consts.Service.NEUTRON])
@validation.add("required_platform", platform="openstack", users=True)
@scenario.configure(name="StackSmell.list_networks", platform="openstack")
class ListarRedes(utils.NeutronBaseScenario):
    """Lista as redes visíveis ao usuário."""

    def run(self):
        self.neutron.list_networks()
