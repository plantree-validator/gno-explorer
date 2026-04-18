-- gno-explorer database schema.
-- Applied idempotently on startup. Safe to run many times.

CREATE TABLE IF NOT EXISTS network_state (
    network_id          TEXT        PRIMARY KEY,
    chain_id            TEXT,
    tip_height          BIGINT      NOT NULL DEFAULT 0,
    indexed_height      BIGINT      NOT NULL DEFAULT 0,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS blocks (
    network_id          TEXT        NOT NULL,
    height              BIGINT      NOT NULL,
    block_time          TIMESTAMPTZ NOT NULL,
    num_txs             INT         NOT NULL DEFAULT 0,
    proposer            TEXT        NOT NULL,
    hash                TEXT        NOT NULL,
    PRIMARY KEY (network_id, height)
);
CREATE INDEX IF NOT EXISTS blocks_net_time_idx   ON blocks (network_id, block_time DESC);
CREATE INDEX IF NOT EXISTS blocks_net_prop_idx   ON blocks (network_id, proposer, height DESC);

CREATE TABLE IF NOT EXISTS txs (
    network_id          TEXT        NOT NULL,
    hash                TEXT        NOT NULL,
    height              BIGINT      NOT NULL,
    idx                 INT         NOT NULL,
    caller              TEXT,
    pkg_path            TEXT,
    func                TEXT,
    msg_type            TEXT,
    args                TEXT[],
    success             BOOLEAN     NOT NULL DEFAULT TRUE,
    gas_wanted          BIGINT      NOT NULL DEFAULT 0,
    gas_used            BIGINT      NOT NULL DEFAULT 0,
    size_bytes          INT         NOT NULL DEFAULT 0,
    block_time          TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (network_id, hash)
);
ALTER TABLE txs ADD COLUMN IF NOT EXISTS args TEXT[];
CREATE INDEX IF NOT EXISTS txs_net_height_idx    ON txs (network_id, height DESC, idx);
CREATE INDEX IF NOT EXISTS txs_net_caller_idx    ON txs (network_id, caller, height DESC) WHERE caller IS NOT NULL;
CREATE INDEX IF NOT EXISTS txs_net_pkg_idx       ON txs (network_id, pkg_path, height DESC) WHERE pkg_path IS NOT NULL;
CREATE INDEX IF NOT EXISTS txs_net_time_idx      ON txs (network_id, block_time DESC);

CREATE TABLE IF NOT EXISTS validator_signatures (
    network_id          TEXT        NOT NULL,
    height              BIGINT      NOT NULL,
    address             TEXT        NOT NULL,
    signed              BOOLEAN     NOT NULL,
    PRIMARY KEY (network_id, height, address)
);
CREATE INDEX IF NOT EXISTS valsig_net_addr_idx   ON validator_signatures (network_id, address, height DESC);

CREATE TABLE IF NOT EXISTS validators (
    network_id          TEXT        NOT NULL,
    address             TEXT        NOT NULL,
    pub_key_type        TEXT,
    pub_key_value       TEXT,
    voting_power        BIGINT      NOT NULL DEFAULT 0,
    proposer_priority   BIGINT      NOT NULL DEFAULT 0,
    first_seen_height   BIGINT,
    last_seen_height    BIGINT,
    moniker             TEXT,
    description         TEXT,
    moniker_updated_at  TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (network_id, address)
);
ALTER TABLE validators ADD COLUMN IF NOT EXISTS moniker TEXT;
ALTER TABLE validators ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE validators ADD COLUMN IF NOT EXISTS moniker_updated_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS balances (
    network_id          TEXT        NOT NULL,
    address             TEXT        NOT NULL,
    ugnot               BIGINT      NOT NULL DEFAULT 0,
    raw                 TEXT,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (network_id, address)
);
CREATE INDEX IF NOT EXISTS balances_net_ugnot_idx ON balances (network_id, ugnot DESC);

CREATE TABLE IF NOT EXISTS daily_stats (
    network_id          TEXT        NOT NULL,
    day                 DATE        NOT NULL,
    blocks              INT         NOT NULL DEFAULT 0,
    txs                 INT         NOT NULL DEFAULT 0,
    unique_callers      INT         NOT NULL DEFAULT 0,
    PRIMARY KEY (network_id, day)
);

-- Materialised helper: latest sample of validator set (rank by voting power).
-- Populated by the indexer each cycle.
CREATE TABLE IF NOT EXISTS validator_set_snapshot (
    network_id          TEXT        NOT NULL,
    address             TEXT        NOT NULL,
    pub_key_type        TEXT,
    pub_key_value       TEXT,
    voting_power        BIGINT      NOT NULL,
    proposer_priority   BIGINT      NOT NULL DEFAULT 0,
    height              BIGINT      NOT NULL,
    moniker             TEXT,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (network_id, address)
);
ALTER TABLE validator_set_snapshot ADD COLUMN IF NOT EXISTS moniker TEXT;
