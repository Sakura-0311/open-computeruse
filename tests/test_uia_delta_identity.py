"""Pure synthetic UIA identity lifecycle regressions."""
from open_computeruse.uia_dsl import UIADeltaCache


def test_uia_duplicate_ids_are_unique_never_reused_and_pruned():
    c = UIADeltaCache()
    a = {"control_type":"Button", "automation_id":"same", "name":"A", "rect":[0,0,10,10]}
    b = {**a, "name":"B", "rect":[30,0,40,10]}
    acc = lambda nodes: {"window":{"hwnd":1}, "elements":nodes}
    first = c.encode("lease",acc([a,b,a]))
    refs = [line.split("|")[0] for line in first["dsl"].splitlines()[1:]]
    assert len(set(refs)) == 3
    second = c.encode("lease",acc([b,a,a]))
    new_refs = [line.split("|")[0] for line in second["dsl"].splitlines()[1:]]
    assert len(set(new_refs)) == 3 and not set(refs) & set(new_refs)
    unique = c.encode("lease",acc([a]))["dsl"].splitlines()[1].split("|")[0].lstrip("+")
    assert unique not in refs + new_refs
    assert c.encode("lease",acc([a]))["unchanged"]
    switched = c.encode("lease", {"window":{"hwnd":2}, "elements":[a]})
    assert switched["mode"] == "full"
    assert switched["dsl"].splitlines()[1].split("|")[0] != unique
    for i in range(100):
        c.encode("lease",acc([{**a,"runtime_id":[i]}]))
        assert len(c._leases["lease"].identity_to_ref) == 1
    c.encode("lease",acc([]))
    assert not c._leases["lease"].identity_to_ref
    assert c.encode("lease",acc([a]))["dsl"].splitlines()[1].split("|")[0] not in refs

    prior = c.encode("lease",acc([a]),full_tree=True)["dsl"].splitlines()[1].split("|")[0]
    c.clear_lease("lease")
    reset = c.encode("lease",acc([a]))["dsl"].splitlines()[1].split("|")[0]
    assert prior != reset
    assert c.encode("other",acc([a]))["dsl"].splitlines()[1].split("|")[0] not in {prior, reset}
