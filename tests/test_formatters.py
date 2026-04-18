from app import formatters as f


def test_short_hash():
    assert f.short_hash("ABCDEF1234567890", 4, 4) == "ABCD…7890"


def test_is_valid_bech32():
    assert f.is_valid_bech32("g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x") is True
    assert f.is_valid_bech32("not-an-address") is False
    assert f.is_valid_bech32("cosmos1abc") is False  # wrong prefix


def test_is_hex_hash():
    assert f.is_hex_hash("A" * 64)
    assert f.is_hex_hash("0x" + "a" * 64)
    assert not f.is_hex_hash("abc")


def test_is_int():
    assert f.is_int("12345")
    assert not f.is_int("12x")


def test_fmt_amount():
    assert "GNOT" in f.fmt_amount("1000000ugnot")
    assert "1 GNOT" in f.fmt_amount("1000000ugnot").replace(" ", " ")


def test_fmt_time_and_rel():
    assert f.fmt_time_iso("2026-04-17T09:00:00Z").startswith("2026-04-17")
    out = f.rel_time("2026-04-17T08:00:00Z")
    assert out.endswith(" ago") or out == ""


def test_b64_hex():
    assert f.b64_hex("AAAA") == b"\x00\x00\x00".hex().upper()
