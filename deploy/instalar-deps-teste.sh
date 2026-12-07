#!/usr/bin/env bash
# Instala no ambiente virtual do DevStack as dependências de teste do Nova, do
# Keystone e do Neutron, usadas pelo portão de testes. Executar na máquina alvo.
set -u
V=/opt/stack/data/venv
echo "== pytest-timeout (usado por alguns testes) =="
"$V/bin/pip" install -q pytest-timeout 2>&1 | tail -2

echo "== libs de sistema do python-ldap =="
sudo -n apt-get install -y -q libldap-dev libsasl2-dev >/dev/null 2>&1 \
  && echo "  ok" || echo "  FALHOU (precisa de sudo sem senha)"
"$V/bin/pip" install -q python-ldap ldappool 2>&1 | tail -2

for m in nova keystone neutron; do
  req="/opt/stack/$m/test-requirements.txt"
  if [ -f "$req" ]; then
    echo "== test-requirements do $m =="
    "$V/bin/pip" install -q -r "$req" 2>&1 | tail -3
  fi
done

echo "== verificacao =="
"$V/bin/python" -c "import ddt, testtools, fixtures; print('  deps de teste OK')" \
  || echo "  FALTAM deps — veja a saida do pip acima"
echo "== smoke do portao 2 (nova scheduler, codigo limpo) =="
cd /opt/stack/nova 2>/dev/null && \
  "$V/bin/python" -m unittest nova.tests.unit.scheduler.test_utils 2>&1 | tail -3
echo "== smoke do portao 2 (keystone, codigo limpo) =="
cd /opt/stack/keystone 2>/dev/null && \
  "$V/bin/python" -m unittest keystone.tests.unit.common.test_rbac_enforcer 2>&1 | tail -3
echo "== smoke do portao 2 (neutron, codigo limpo) =="
cd /opt/stack/neutron 2>/dev/null && \
  "$V/bin/python" -m unittest neutron.tests.unit.common.test_utils 2>&1 | tail -3
echo "== FIM =="
