from app.amino import _name_prefix, inspect_tx, PREFIX_TO_NAME
from tests.conftest import TX_B64, TX_HASH


def test_prefix_map_has_known_types():
    for n in ("/vm.m_call", "/vm.m_run", "/vm.m_addpkg", "/bank.MsgSend"):
        p = _name_prefix(n)
        assert len(p) == 4, f"{n} prefix is {p!r}"
        assert PREFIX_TO_NAME[p] == n


def test_inspect_decodes_vm_mcall():
    parsed = inspect_tx(TX_B64, TX_HASH)
    assert parsed.messages, "should yield at least one message"
    m = parsed.messages[0]
    assert m.type_url == "/vm.m_call"
    assert m.caller.startswith("g1")
    assert m.pkg_path == "gno.land/r/demo/boards"
    assert m.func == "CreateBoard"
    assert m.args == ["hello"]
