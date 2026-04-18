/*
 * Optional live feed using the CometBFT /websocket endpoint.
 * Subscribes to tm.event='NewBlock' and prepends a row into .live-blocks
 * on the dashboard. Falls back silently if the endpoint is unreachable.
 */
(() => {
  const root = document.getElementById("dashboard");
  if (!root) return;
  const wsUrl = root.dataset.ws;
  const netId = root.dataset.net;
  if (!wsUrl) return;

  const blocksTbody = document.querySelector("#liveBlocks tbody");
  if (!blocksTbody) return;

  const shortAddr = (a) => (!a ? "" : (a.length > 12 ? `${a.slice(0,6)}…${a.slice(-4)}` : a));

  let ws, backoff = 1000, alive = false;

  const subscribe = () => {
    ws.send(JSON.stringify({
      jsonrpc: "2.0", method: "subscribe", id: 1,
      params: ["tm.event='NewBlock'"],
    }));
  };

  const handleMessage = (m) => {
    let payload;
    try { payload = JSON.parse(m.data); } catch { return; }
    const ev = payload?.result?.data;
    if (!ev || !ev.value || !ev.value.block) return;
    const h = ev.value.block.header || {};
    const height = h.height;
    const numTxs = parseInt(h.num_txs || "0", 10);
    const proposer = h.proposer_address || "";
    const when = h.time || "";

    const row = document.createElement("tr");
    row.className = "live-flash";
    row.innerHTML =
      `<td><a class="mono" href="/${netId}/blocks/${height}">${Number(height).toLocaleString()}</a></td>` +
      `<td class="muted small">just now</td>` +
      `<td>${numTxs}</td>` +
      `<td><a class="mono small" href="/${netId}/validators/${proposer}">${shortAddr(proposer)}</a></td>`;
    blocksTbody.insertBefore(row, blocksTbody.firstChild);
    while (blocksTbody.childElementCount > 12) {
      blocksTbody.removeChild(blocksTbody.lastChild);
    }
    setTimeout(() => row.classList.remove("live-flash"), 1200);

    const dot = document.getElementById("liveDot");
    if (dot) { dot.classList.add("on"); clearTimeout(dot._t); dot._t = setTimeout(() => dot.classList.remove("on"), 600); }
  };

  const connect = () => {
    try { ws = new WebSocket(wsUrl); }
    catch (e) { return scheduleReconnect(); }
    ws.onopen = () => {
      alive = true;
      backoff = 1000;
      subscribe();
      document.getElementById("liveIndicator")?.classList.add("connected");
      // Live feed is working — pause the poll-based reload so we don't
      // whiteout the screen every N seconds.
      if (typeof window.__gnoReloadPause === "function") window.__gnoReloadPause();
    };
    ws.onmessage = handleMessage;
    ws.onerror   = () => { alive = false; };
    ws.onclose   = () => {
      alive = false;
      document.getElementById("liveIndicator")?.classList.remove("connected");
      // ws dropped — resume the poll.
      if (typeof window.__gnoReloadResume === "function") window.__gnoReloadResume();
      scheduleReconnect();
    };
  };

  const scheduleReconnect = () => {
    backoff = Math.min(backoff * 2, 30000);
    setTimeout(connect, backoff);
  };

  connect();
})();
