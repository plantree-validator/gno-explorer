from __future__ import annotations


def test_root_redirect(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].rstrip("/") == "/betanet"





def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_home(client):
    r = client.get("/betanet/")
    assert r.status_code == 200
    assert "Block #" in r.text
    assert "gnoland1" in r.text


def test_unknown_network(client):
    r = client.get("/unknown/")
    assert r.status_code == 404


def test_blocks_list(client):
    r = client.get("/betanet/blocks")
    assert r.status_code == 200
    assert "Height" in r.text


def test_block_detail(client):
    r = client.get("/betanet/blocks/999")  # block with a tx in fixture
    assert r.status_code == 200
    assert "Transactions" in r.text
    assert "CreateBoard" in r.text


def test_tx_detail(client, tx_hash):
    r = client.get(f"/betanet/tx/{tx_hash}")
    assert r.status_code == 200
    assert "success" in r.text.lower()
    assert "gno.land/r/demo/boards" in r.text


def test_tx_list(client):
    r = client.get("/betanet/txs?limit=10")
    assert r.status_code == 200


def test_validators_list(client):
    r = client.get("/betanet/validators")
    assert r.status_code == 200
    assert "Voting power" in r.text
    assert "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x" in r.text


def test_validator_detail(client):
    r = client.get("/betanet/validators/g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x")
    assert r.status_code == 200
    assert "Voting power" in r.text


def test_account_detail(client):
    r = client.get("/betanet/accounts/g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x")
    assert r.status_code == 200
    assert "1000000ugnot" in r.text or "GNOT" in r.text


def test_account_invalid(client):
    r = client.get("/betanet/accounts/not-an-address")
    assert r.status_code == 400


def test_realms_list(client):
    r = client.get("/betanet/realms")
    assert r.status_code == 200
    assert "gno.land/r/demo/boards" in r.text


def test_realm_detail(client):
    r = client.get("/betanet/realms/gno.land/r/demo/boards")
    assert r.status_code == 200
    assert "Demo realm" in r.text
    assert "Hello" in r.text  # function name listed


def test_search_height(client):
    r = client.get("/betanet/search?q=999", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].endswith("/blocks/999")


def test_search_address(client):
    r = client.get("/betanet/search?q=g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x", follow_redirects=False)
    assert r.status_code == 302
    assert "/accounts/" in r.headers["location"]


def test_search_hash(client, tx_hash):
    r = client.get(f"/betanet/search?q={tx_hash}", follow_redirects=False)
    assert r.status_code == 302
    assert tx_hash in r.headers["location"]


def test_proposals_list(client):
    r = client.get("/betanet/proposals")
    assert r.status_code == 200
    assert "Hello world" in r.text
    assert "Test proposal two" in r.text
    assert "ACCEPTED" in r.text


def test_proposal_detail(client):
    r = client.get("/betanet/proposals/1")
    assert r.status_code == 200
    assert "Prop #1" in r.text or "#1" in r.text
    assert "Hello world" in r.text
    assert "YES" in r.text
    # tally and voters parsed
    assert "80" in r.text  # yes_pct
    # vote UI is present
    assert 'data-option="YES"' in r.text
    assert 'data-option="NO"' in r.text


def test_proposal_resolves_username_to_address(client):
    r = client.get("/betanet/proposals/1")
    assert r.status_code == 200
    # The @onbloc voter should resolve to its address + show the @tag
    assert "g12vx7dn3dqq89mz550zwunvg4qw6epq73d9csay" in r.text
    assert "@onbloc" in r.text


def test_extract_userdata_address():
    from app.governance import extract_userdata_address
    s = '(&(struct{("g12vx7dn3dqq89mz550zwunvg4qw6epq73d9csay" .uverse.address),("onbloc" string),(false bool)} gno.land/r/sys/users.UserData) *gno.land/r/sys/users.UserData)'
    assert extract_userdata_address(s) == "g12vx7dn3dqq89mz550zwunvg4qw6epq73d9csay"
    assert extract_userdata_address("") == ""
    assert extract_userdata_address("(nil *gno.land/r/sys/users.UserData)") == ""


def test_markdown_rewrites_relative_gno_links():
    from app.markdown import render
    html = render(
        "[link](/r/demo/profile:u/g1rsrctfwmzxschvkf6e6dtawurx0z700tdgczuw)\n"
        "[pkg](/p/demo/avl)\n"
        "[user](/u/onbloc)\n"
        "[abs](https://example.com)\n",
        net_id="test11",
    )
    assert "/test11/realms/gno.land/r/demo/profile?render=u/g1rsrctfwmzxschvkf6e6dtawurx0z700tdgczuw" in html
    assert "/test11/realms/gno.land/p/demo/avl" in html
    assert "/test11/search?q=onbloc" in html
    assert 'href="https://example.com"' in html  # absolute untouched


def test_parse_votes_mixed_forms():
    from app.governance import parse_votes
    md = (
        "YES from T1 (VPPM 3):\n"
        "- g1manfred47kzduec920z88wfr64ylksmdcedlf5\n"
        "- [@onbloc](/u/onbloc)\n"
        "\n"
        "NO from T2 (VPPM 2):\n"
        "- [@kouteki070](/u/kouteki070)\n"
    )
    rows = parse_votes(md)
    assert len(rows) == 3
    assert rows[0].address.startswith("g1")
    assert rows[1].username == "onbloc" and rows[1].address == ""
    assert rows[2].username == "kouteki070" and rows[2].option == "NO"


def test_proposal_shows_member_gate(client):
    r = client.get("/betanet/proposals/1")
    assert r.status_code == 200
    # Member list is exposed to JS via data-members
    assert 'data-members="' in r.text
    # Known seed addresses appear in the attribute
    assert "g1manfred47kzduec920z88wfr64ylksmdcedlf5" in r.text
    assert "GovDAO members" in r.text


def test_api_members(client):
    r = client.get("/api/betanet/govdao/members")
    assert r.status_code == 200
    body = r.json()
    tiers = {m["tier"] for m in body["members"]}
    assert {"T1", "T2"}.issubset(tiers)


def test_api_proposals(client):
    r = client.get("/api/betanet/proposals")
    assert r.status_code == 200
    body = r.json()
    assert body["gov_realm"].startswith("gno.land/")
    ids = [p["id"] for p in body["proposals"]]
    assert 1 in ids and 2 in ids


def test_stats_page_no_db(client):
    # In RPC-only mode the page still renders but says data unavailable
    r = client.get("/betanet/stats")
    assert r.status_code == 200
    assert "Statistics" in r.text


def test_search_realm(client):
    r = client.get("/betanet/search?q=gno.land/r/demo/boards", follow_redirects=False)
    assert r.status_code == 302
    assert "/realms/gno.land/r/demo/boards" in r.headers["location"]


def test_search_not_found(client):
    r = client.get("/betanet/search?q=nonsense")
    assert r.status_code == 404


def test_api_networks(client):
    r = client.get("/api/networks")
    assert r.status_code == 200
    body = r.json()
    assert body["default"] == "betanet"
    ids = {n["id"] for n in body["networks"]}
    assert {"betanet", "test11", "staging"}.issubset(ids)


def test_api_status(client):
    r = client.get("/api/betanet/status")
    assert r.status_code == 200
    assert r.json()["sync_info"]["latest_block_height"] == "1000"


def test_api_account(client):
    r = client.get("/api/betanet/accounts/g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x")
    assert r.status_code == 200
    body = r.json()
    assert body["balances"].startswith("1000000")


def test_api_recent_txs(client):
    r = client.get("/api/betanet/recent_txs?limit=5")
    assert r.status_code == 200
    assert "txs" in r.json()
