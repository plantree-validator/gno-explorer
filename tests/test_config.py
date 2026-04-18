from app.config import load_config


def test_loads_example_config():
    cfg = load_config()
    assert cfg.networks
    betanet = cfg.get("betanet")
    assert betanet is not None
    assert betanet.chain_id == "gnoland1"
    assert cfg.default_network().id == "betanet"
    assert cfg.ui.items_per_page == 25
    # trailing slashes stripped
    assert not betanet.rpc_url.endswith("/")
