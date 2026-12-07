"""O identificador da rodada é único entre os módulos."""

from itertools import product

from stacksmell.models import RunSpec


def _spec(modulo, patch_id, carga="alto", rep=1, ordem="baseline_primeiro"):
    return RunSpec(patch_id=patch_id, modulo=modulo, smell_id="x", dose=10,
                   localizacao="quente", carga=carga, repeticao=rep, ordem=ordem,
                   bateria="principal")


def test_controles_dos_tres_modulos_tem_ids_diferentes():
    ids = {_spec(m, "__sem_patch__").run_id for m in ("nova", "neutron", "keystone")}
    assert len(ids) == 3


def test_nova_e_patches_com_smell_mantem_o_id_antigo():
    import hashlib
    antigo = lambda s: hashlib.sha1(
        f"{s.bateria}|{s.patch_id}|{s.carga}|{s.repeticao}|{s.ordem}".encode()).hexdigest()[:12]
    s = _spec("nova", "__sem_patch__")
    assert s.run_id == antigo(s)
    s = _spec("neutron", "neutron__dead_code__d10__quente")
    assert s.run_id == antigo(s)


def test_sem_repeticao_numa_agenda_completa():
    specs = [_spec(m, p, c, r, o) for m, p, c, r, o in product(
        ("nova", "neutron", "keystone"), ("__sem_patch__", "smell_a", "smell_b"),
        ("baixo", "alto"), range(1, 31), ("baseline_primeiro", "injetado_primeiro"))]
    specs = [s if s.patch_id == "__sem_patch__" else
             _spec(s.modulo, f"{s.modulo}__{s.patch_id}", s.carga, s.repeticao, s.ordem)
             for s in specs]
    assert len({s.run_id for s in specs}) == len(specs)
