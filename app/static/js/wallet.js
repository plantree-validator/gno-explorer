/*
 * gno-explorer wallet bridge for Adena (https://www.adena.app/).
 * Exposes `window.GnoWallet` with:
 *   - connect(chainId) -> { address, chainId }
 *   - account() -> { address, chainId } | null
 *   - disconnect()
 *   - doContract({ realm, func, args, gasWanted, gasFee, memo })
 *   - on(event, fn)    event: 'connect' | 'disconnect' | 'network'
 */
(() => {
  const STORAGE_KEY = "gnoexp.wallet";

  const listeners = new Map();
  const on = (ev, fn) => {
    if (!listeners.has(ev)) listeners.set(ev, new Set());
    listeners.get(ev).add(fn);
    return () => listeners.get(ev).delete(fn);
  };
  const emit = (ev, payload) => {
    (listeners.get(ev) || []).forEach(fn => { try { fn(payload); } catch (e) { console.error(e); } });
  };

  const isInstalled = () => !!window.adena;

  const readSaved = () => {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || "null"); }
    catch { return null; }
  };
  const writeSaved = (v) => {
    if (v) localStorage.setItem(STORAGE_KEY, JSON.stringify(v));
    else localStorage.removeItem(STORAGE_KEY);
  };

  let current = readSaved(); // { address, chainId }

  const _call = async (method, arg) => {
    if (!isInstalled()) {
      throw new Error("Adena wallet is not installed. Get it at https://www.adena.app/");
    }
    const ad = window.adena;
    if (typeof ad[method] !== "function") {
      throw new Error(`Adena does not expose ${method}()`);
    }
    const res = await ad[method](arg);
    if (res && res.status && res.status !== "success" && res.code !== 0) {
      const msg = res.message || res.type || `Adena error (${method})`;
      const err = new Error(msg); err.raw = res; throw err;
    }
    return res;
  };

  const _isAlreadyConnected = (e) => {
    const s = String(e?.message || e || "").toLowerCase();
    return s.includes("already") || s.includes("already_connected");
  };

  async function connect(chainId) {
    try {
      await _call("AddEstablish", "gno-explorer");
    } catch (e) {
      // Adena returns a failure result when the site is already established.
      // That's actually the happy path — don't abort the connect flow.
      if (!_isAlreadyConnected(e)) throw e;
    }
    if (chainId) {
      try { await _call("SwitchNetwork", chainId); } catch (e) { /* user may reject */ }
    }
    const acc = await _call("GetAccount");
    const body = acc?.data ?? acc;
    const address = body?.address || body?.accounts?.[0] || "";
    const activeChain = body?.chainId || body?.network || chainId || "";
    if (!address) throw new Error("No account returned by Adena");
    current = { address, chainId: activeChain };
    writeSaved(current);
    emit("connect", current);
    return current;
  }

  async function account() {
    if (!isInstalled()) return null;
    try {
      const acc = await window.adena.GetAccount();
      const body = acc?.data ?? acc;
      const address = body?.address || body?.accounts?.[0] || "";
      const chainId = body?.chainId || body?.chain_id || body?.network || "";
      if (!address) {
        if (acc) console.debug("[wallet] GetAccount returned without address:", acc);
        return null;
      }
      current = { address, chainId };
      writeSaved(current);
      return current;
    } catch (e) {
      console.debug("[wallet] account() failed:", e);
      return null;
    }
  }

  function disconnect() {
    current = null;
    writeSaved(null);
    emit("disconnect");
  }

  async function doContract({ realm, func, args = [], gasWanted = 10000000, gasFee = "1000000ugnot", memo = "gno-explorer vote", chainId }) {
    if (!isInstalled()) throw new Error("Adena wallet is not installed.");
    if (!current) await connect(chainId);
    const payload = {
      messages: [{
        type: "/vm.m_call",
        value: {
          caller: current.address,
          send: "",
          pkg_path: realm,
          func,
          args: args.map(String),
        },
      }],
      gasFee,
      gasWanted,
      memo,
    };
    const res = await _call("DoContract", payload);
    const body = res?.data ?? res;
    return body?.hash || body?.txhash || body?.hash_hex || "";
  }

  window.GnoWallet = { connect, account, disconnect, doContract, on, isInstalled };

  /* ---------------- topbar widget bindings ---------------- */
  const widget = document.getElementById("walletWidget");
  if (!widget) return;

  const actionBtn = widget.querySelector(".wallet-action");
  const pop       = widget.querySelector(".wallet-pop");
  const bodyConn  = pop.querySelector(".wp-connected");
  const bodyDisc  = pop.querySelector(".wp-disconnected");
  const connectBtn = pop.querySelector(".wp-connect");
  const disconnectBtn = pop.querySelector(".wp-disconnect");
  const addrEl = pop.querySelector(".wp-addr-full");
  const copyEl = pop.querySelector(".wp-copy");
  const balEl  = pop.querySelector(".wp-balance");
  const netNameEls = pop.querySelectorAll(".wp-net-name");
  const chainEls   = pop.querySelectorAll(".wp-chain");
  const statusEl = pop.querySelector(".wp-status");
  const viewEl = pop.querySelector(".wp-view");
  const warnEl = pop.querySelector(".wp-warn");
  const usernameRow = pop.querySelector(".wp-username-row");
  const usernameEl = pop.querySelector(".wp-username");

  const netId = widget.dataset.net || "";
  const chainId = widget.dataset.chain || "";
  const netName = widget.dataset.netName || "";
  const denom = widget.dataset.denom || "";

  netNameEls.forEach(n => n.textContent = netName);
  chainEls.forEach(n => n.textContent = chainId);

  const toastEl = document.getElementById("copyToast");
  let toastTimer;
  const toast = (msg, ms = 2200) => {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms);
  };

  const shortAddr = (a) => (!a ? "" : (a.length > 10 ? `${a.slice(0,6)}…${a.slice(-4)}` : a));

  let lastAcct = null;

  const renderConnected = (acct) => {
    lastAcct = acct;
    widget.classList.remove("disconnected");
    widget.classList.add("connected");
    const mismatch = acct.chainId && chainId && acct.chainId !== chainId;
    widget.classList.toggle("mismatched", !!mismatch);
    actionBtn.title = mismatch
      ? `Wallet on ${acct.chainId}, expected ${chainId}`
      : `Connected · ${shortAddr(acct.address)}`;

    bodyDisc.hidden = true;
    bodyConn.hidden = false;
    addrEl.textContent = acct.address;
    copyEl.dataset.copy = acct.address;
    statusEl.textContent = mismatch ? "Wrong network" : "Connected";
    viewEl.href = `/${netId}/accounts/${acct.address}`;

    if (mismatch) {
      warnEl.hidden = false;
      warnEl.textContent = `Wallet is on ${acct.chainId}. Switch Adena to ${chainId} before transacting.`;
    } else {
      warnEl.hidden = true;
    }

    // Best-effort username + balance
    usernameRow.hidden = true;
    balEl.textContent = "—";
    if (netId) {
      fetch(`/api/${netId}/accounts/${acct.address}`)
        .then(r => r.ok ? r.json() : null)
        .then(j => {
          if (!j) return;
          if (j.balances) {
            balEl.textContent = String(j.balances).replace(/ugnot$/, "") +
              (denom ? "" : "");
            balEl.textContent = formatBalance(j.balances);
          }
        }).catch(() => {});
    }

    document.dispatchEvent(new CustomEvent("wallet:connect", { detail: acct }));
  };

  const formatBalance = (coinsStr) => {
    if (!coinsStr) return "0";
    // "1000000ugnot" -> "1 GNOT" (decimals assumed 6)
    const m = String(coinsStr).match(/^(-?\d+)ugnot$/);
    if (m) {
      const whole = Number(m[1]) / 1e6;
      return `${whole.toLocaleString(undefined, { maximumFractionDigits: 6 })} ${denom || "GNOT"}`;
    }
    return coinsStr;
  };

  const renderDisconnected = () => {
    lastAcct = null;
    widget.classList.remove("connected", "mismatched");
    widget.classList.add("disconnected");
    actionBtn.title = "Wallet · click for details";
    bodyDisc.hidden = false;
    bodyConn.hidden = true;
    document.dispatchEvent(new CustomEvent("wallet:disconnect"));
  };

  /* Popover open/close */
  const openPop = () => {
    pop.hidden = false;
    widget.classList.add("open");
    actionBtn.setAttribute("aria-expanded", "true");
    // On user gesture: re-probe Adena so an already-authorized
    // account shows up immediately without forcing a Connect click.
    if (isInstalled() && !widget.classList.contains("connected")) {
      account().then(a => { if (a) renderConnected(a); });
    }
  };
  const closePop = () => {
    pop.hidden = true;
    widget.classList.remove("open");
    actionBtn.setAttribute("aria-expanded", "false");
  };
  const togglePop = () => { pop.hidden ? openPop() : closePop(); };

  actionBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePop();
  });
  document.addEventListener("click", (e) => {
    if (!widget.contains(e.target)) closePop();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closePop();
  });

  connectBtn.addEventListener("click", async () => {
    if (!isInstalled()) {
      toast("Adena wallet not detected — install from adena.app", 4500);
      window.open("https://www.adena.app/", "_blank", "noopener");
      return;
    }
    try {
      connectBtn.disabled = true;
      toast("Opening Adena… confirm the prompt", 3000);
      const acct = await connect(chainId);
      renderConnected(acct);
      toast(`Connected · ${shortAddr(acct.address)}`);
    } catch (e) {
      console.error("[wallet] connect failed:", e);
      toast("Connect failed: " + (e.message || e), 4500);
      renderDisconnected();
    } finally {
      connectBtn.disabled = false;
    }
  });

  disconnectBtn.addEventListener("click", () => {
    disconnect();
    renderDisconnected();
    toast("Wallet disconnected");
    closePop();
  });

  if (current) renderConnected(current);
  else renderDisconnected();

  const hydrate = () => {
    if (!isInstalled()) return;
    account().then(a => { if (a) renderConnected(a); }).catch(() => {});
  };
  hydrate();
  if (!isInstalled()) setTimeout(hydrate, 500);
  if (!isInstalled()) setTimeout(hydrate, 1500);

  /* ---------------- realm function forms ---------------- */
  document.querySelectorAll(".call-list").forEach(list => {
    const realm = list.dataset.realm;
    const net   = list.dataset.net;
    const chain = list.dataset.chain || "";
    const isQueryList = list.classList.contains("query-list");

    list.querySelectorAll("form.call-form").forEach(form => {
      const status = form.querySelector(".call-status");
      const submit = form.querySelector(".call-submit");
      const resultEl = form.querySelector(".call-result");
      const func = form.dataset.func;
      const isQuery = form.classList.contains("query-form") || isQueryList;
      const typeHints = (form.dataset.types || "").split(",").filter(Boolean);

      const setStatus = (text, cls = "muted") => {
        status.textContent = text;
        status.className = "call-status small " + cls;
      };

      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const args = [];
        form.querySelectorAll("input, select").forEach(el => { args.push(el.value); });

        if (isQuery) {
          submit.disabled = true;
          setStatus("Querying…", "muted");
          if (resultEl) { resultEl.hidden = true; resultEl.textContent = ""; }
          try {
            const r = await fetch(`/api/${net}/realm_eval`, {
              method: "POST",
              headers: { "content-type": "application/json" },
              body: JSON.stringify({ pkg_path: realm, func, args, types: typeHints }),
            });
            const body = await r.json();
            if (!r.ok) {
              setStatus(body.detail || "query failed", "danger");
            } else {
              setStatus(`→ ${body.expr}`, "muted");
              if (resultEl) {
                resultEl.hidden = false;
                resultEl.textContent = body.result || "(no result)";
              }
            }
          } catch (e) {
            setStatus("Query failed: " + e.message, "danger");
          } finally {
            submit.disabled = false;
          }
          return;
        }

        // Call path (state-changing, Adena)
        if (!current) {
          try { await connect(chain); } catch (e) {
            setStatus("Connect a wallet first: " + e.message, "danger"); return;
          }
        }
        submit.disabled = true;
        setStatus("Opening Adena…", "muted");
        try {
          const hash = await doContract({
            realm, func, args, chainId: chain,
            memo: `gno-explorer: ${func}`,
          });
          if (hash) {
            setStatus(`Broadcast ${hash.slice(0,10)}… — loading tx`, "muted");
            window.location.href = `/${net}/tx/${hash}`;
          } else {
            setStatus("Submitted. See your wallet for the hash.", "muted");
          }
        } catch (e) {
          setStatus("Call failed: " + e.message, "danger");
        } finally {
          submit.disabled = false;
        }
      });
    });
  });

  /* ---------------- vote buttons on proposal detail ---------------- */
  const voteCard = document.querySelector(".vote-card");
  if (voteCard) {
    const status = voteCard.querySelector(".vote-status");
    const gate = voteCard.querySelector(".vote-gate");
    const buttons = voteCard.querySelectorAll(".vote-btn");
    const setStatus = (text, cls = "muted") => {
      if (!status) return;
      status.hidden = !text;
      status.textContent = text;
      status.className = "vote-status small " + cls;
    };
    const memberSet = new Set(
      (voteCard.dataset.members || "")
        .split(/\s+/).filter(Boolean)
    );
    const memberTiers = {};
    (voteCard.dataset.memberTiers || "").split(",").forEach(pair => {
      const [addr, tier] = pair.split(":");
      if (addr) memberTiers[addr] = tier;
    });

    const applyGate = () => {
      const addr = (current && current.address) || null;
      let ok = false, reason = "";
      if (!addr) {
        reason = "Connect your wallet (top right) to vote.";
      } else if (!memberSet.has(addr)) {
        reason = `Only GovDAO members can vote. ${shortAddr(addr)} is not in the members list.`;
      } else {
        ok = true;
        const tier = memberTiers[addr];
        if (tier) setStatus(`You are a GovDAO member (${tier}).`, "muted");
      }
      buttons.forEach(b => { b.disabled = !ok; });
      if (gate) {
        gate.hidden = ok;
        gate.textContent = reason;
      }
      if (!ok && status && !status.textContent) setStatus("", "muted");
    };

    applyGate();
    document.addEventListener("wallet:connect", applyGate);
    document.addEventListener("wallet:disconnect", applyGate);

    const humanError = (msg) => {
      if (!msg) return "Vote failed.";
      const m = String(msg);
      if (/member not found/i.test(m)) {
        return "Your wallet is not a GovDAO member — only tiered members (T1/T2/T3) can vote. See the members list at /realms/" + voteCard.dataset.memberstore + ".";
      }
      if (/rejected/i.test(m)) return "Transaction rejected in wallet.";
      if (/insufficient/i.test(m)) return "Insufficient balance for gas.";
      return "Vote failed: " + m;
    };

    buttons.forEach(btn => {
      btn.addEventListener("click", async () => {
        const option = btn.dataset.option;
        const realm = voteCard.dataset.realm;
        const func = voteCard.dataset.func || "MustVoteOnProposalSimple";
        const pid = Number(voteCard.dataset.pid);
        const chain = voteCard.dataset.chain;
        buttons.forEach(b => b.disabled = true);
        setStatus("Opening Adena… please confirm in the extension.", "muted");
        try {
          const hash = await doContract({
            realm, func,
            args: [String(pid), option],
            chainId: chain,
            memo: `gno-explorer: vote ${option} on prop #${pid}`,
          });
          if (hash) {
            setStatus(`Broadcast: ${hash.slice(0,16)}… — loading tx page`, "muted");
            const net = voteCard.dataset.net;
            window.location.href = `/${net}/tx/${hash}`;
          } else {
            setStatus("Submitted. Check your wallet for the transaction hash.", "muted");
            applyGate();
          }
        } catch (e) {
          setStatus(humanError(e.message), "danger");
          applyGate();
        }
      });
    });
  }
})();
