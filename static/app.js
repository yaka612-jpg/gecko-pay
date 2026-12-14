const SOL_MINT = "So11111111111111111111111111111111111111112";
const DEMO_DEVNET_MERCHANT = "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g";

const state = {
  health: null,
  invoices: [],
  activeInvoice: null,
  selectedMint: SOL_MINT,
  latestQuote: null,
  walletAddress: null,
  walletBalanceSol: null,
};

const $ = (id) => document.getElementById(id);

function showNotice(msg, kind = "info") {
  const el = $("globalNotice");
  if (!msg) {
    el.classList.add("hidden");
    return;
  }
  el.textContent = msg;
  el.className = `status-banner ${kind}`;
  el.classList.remove("hidden");
}

function getPhantomProvider() {
  if (window.phantom?.solana?.isPhantom) return window.phantom.solana;
  if (window.solana?.isPhantom) return window.solana;
  if (window.solana) return window.solana;
  return null;
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function switchTab(tab) {
  $("viewPay").classList.toggle("hidden", tab !== "pay");
  $("viewOptimizer").classList.toggle("hidden", tab !== "optimizer");
  $("viewRequest").classList.toggle("hidden", tab !== "request");
  $("tabPay").classList.toggle("active", tab === "pay");
  $("tabOptimizer").classList.toggle("active", tab === "optimizer");
  $("tabRequest").classList.toggle("active", tab === "request");
}

function renderTokenPills() {
  const container = $("tokenPills");
  container.innerHTML = "";
  const tokens = state.health?.curated_tokens || [];
  for (const tok of tokens) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `token-pill ${state.selectedMint === tok.mint ? "active" : ""}`;
    btn.textContent = tok.symbol;
    btn.addEventListener("click", () => {
      state.selectedMint = tok.mint;
      $("customMintInput").value = "";
      renderTokenPills();
      refreshQuote();
    });
    container.appendChild(btn);
  }
}

function renderSparkline(points) {
  const svg = $("sparklineSvg");
  if (!points || points.length < 2) {
    svg.innerHTML = "";
    return;
  }
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const w = 110;
  const h = 36;
  const coords = points.map((p, idx) => {
    const x = (idx / (points.length - 1)) * w;
    const y = h - 4 - ((p - min) / span) * (h - 8);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const up = points[points.length - 1] >= points[0];
  const color = up ? "#059669" : "#dc2626";
  svg.innerHTML = `<polyline fill="none" stroke="${color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" points="${coords.join(" ")}" />`;
}

function formatTokenAmount(val) {
  if (val >= 1000) return val.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (val >= 1) return val.toLocaleString(undefined, { maximumFractionDigits: 4 });
  return val.toLocaleString(undefined, { maximumFractionDigits: 6 });
}

async function refreshQuote() {
  const inv = state.activeInvoice;
  if (!inv) return;

  $("quoteTokenAmount").textContent = "Quoting...";
  $("quoteSubtext").textContent = "Fetching live CoinGecko price & on-chain pool liquidity...";

  try {
    const qs = new URLSearchParams({
      fiat: inv.fiat_currency,
      amount: String(inv.fiat_amount),
      mint: state.selectedMint,
    });
    const data = await apiJson(`/api/quote?${qs.toString()}`);
    state.latestQuote = data.quote;
    const q = data.quote;
    const s = data.safety;

    $("quoteTokenAmount").textContent = `${formatTokenAmount(q.token_amount)} ${q.symbol}`;
    const changeText =
      q.change_24h_pct !== null && q.change_24h_pct !== undefined
        ? ` • 24h: ${q.change_24h_pct >= 0 ? "+" : ""}${q.change_24h_pct.toFixed(2)}%`
        : "";
    const fxBufVal = q.fx_risk_model && q.fx_risk_model.var99_2m_cushion_bps > 0
      ? q.fx_risk_model.var99_2m_cushion_bps
      : 0;
    const shieldEl = $("rateShieldBadge");
    if (shieldEl) {
      if (fxBufVal > 0) {
        shieldEl.textContent = `🛡️ 2-Min Rate Shield (±${fxBufVal} bps)`;
        shieldEl.classList.remove("hidden");
      } else {
        shieldEl.textContent = "🛡️ Stable Rate (0 bps swing)";
        shieldEl.classList.remove("hidden");
      }
    }
    const fxMathEl = $("fxMathDetail");
    if (fxMathEl && q.fx_risk_model) {
      fxMathEl.textContent =
        `Quant FX Risk Model: 99% 2-minute VaR cushion = ±${fxBufVal} bps (est. daily volatility ${q.fx_risk_model.daily_vol_pct ?? 0}%).`;
    }
    $("quoteSubtext").textContent =
      `1 ${q.symbol} = $${q.token_price_usd.toLocaleString(undefined, { maximumFractionDigits: 6 })} USD (~$${q.usd_amount.toFixed(2)} total)${changeText}`;

    const routeEl = $("swapRouteText");
    if (data.swap_route) {
      const dexes = (data.swap_route.dexes || []).join(" → ") || "Jupiter Aggregator";
      routeEl.textContent =
        `Jupiter route to USDC: ${dexes} • Est. ${data.swap_route.expected_usdc} USDC • ${data.swap_route.price_impact_pct}% price impact`;
    } else if (q.mint === "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v") {
      routeEl.textContent = "Direct USDC settlement — zero swap slippage.";
    } else {
      routeEl.textContent = "";
    }

    renderSparkline(q.sparkline_7d_usd || []);

    const safetyCard = $("safetyCard");
    safetyCard.className = `safety-card ${s.verdict}`;
    $("safetyHeadline").textContent = s.headline;
    const rpcBadge = $("rpcVerifiedBadge");
    if (s.metrics?.onchain_rpc_verified) {
      const prog = s.metrics.token_program === "spl-token-2022" ? "Token-2022" : "Solana RPC";
      rpcBadge.textContent = `${prog} Verified`;
      rpcBadge.classList.remove("hidden");
    } else {
      rpcBadge.classList.add("hidden");
    }
    const ul = $("safetyPoints");
    ul.innerHTML = "";
    for (const pt of s.summary_points || []) {
      const li = document.createElement("li");
      li.textContent = pt;
      ul.appendChild(li);
    }

    // Solana Pay URI & scannable QR preview
    const solAmt =
      q.mint === SOL_MINT ? `&amount=${q.token_amount.toFixed(6)}` : `&spl-token=${q.mint}&amount=${q.token_amount.toFixed(4)}`;
    const solPayUri =
      `solana:${inv.merchant_wallet}?label=${encodeURIComponent(inv.label)}&memo=${encodeURIComponent(inv.memo)}${solAmt}`;
    $("solanaPayUri").textContent = solPayUri;
    $("solanaPayQrImg").src = `/api/qr?data=${encodeURIComponent(solPayUri)}`;

    updatePayButtonLabel();
  } catch (err) {
    $("quoteTokenAmount").textContent = "Unavailable";
    $("quoteSubtext").textContent = err.message;
    $("swapRouteText").textContent = "";
    $("rpcVerifiedBadge").classList.add("hidden");
    $("safetyCard").className = "safety-card caution";
    $("safetyHeadline").textContent = "Live quote could not be loaded";
    const ul = $("safetyPoints");
    ul.innerHTML = "";
    const li = document.createElement("li");
    li.textContent = err.message;
    ul.appendChild(li);
  }
}

function renderActiveInvoice() {
  const inv = state.activeInvoice;
  if (!inv) return;

  const fiatMeta = state.health?.supported_fiats?.[inv.fiat_currency.toLowerCase()] || { symbol: "" };
  $("invoiceLabel").textContent = inv.label;
  const heroTxt = `${fiatMeta.symbol}${Number(inv.fiat_amount).toFixed(2)} ${inv.fiat_currency}`;
  $("invoiceFiatHero").textContent = heroTxt;
  if ($("optBillSummary")) $("optBillSummary").textContent = `${inv.label} (${heroTxt})`;
  $("invoiceMeta").textContent =
    `To: ${inv.merchant_wallet.slice(0, 6)}...${inv.merchant_wallet.slice(-6)} • Memo: ${inv.memo}`;

  const pill = $("invoiceStatusPill");
  pill.textContent = inv.status;
  pill.className = `pill-status ${inv.status}`;

  const isPaid = inv.status === "paid";
  $("paidReceiptBox").classList.toggle("hidden", !isPaid);
  $("checkoutControls").classList.toggle("hidden", isPaid);

  renderSplitGroup(inv);

  if (isPaid) {
    const sig = inv.tx_signature || "";
    $("receiptTxSig").textContent = sig;
    const isDemo = sig.startsWith("DEMO-SIM-");
    if ($("receiptBanner")) {
      $("receiptBanner").innerHTML = isDemo
        ? "<strong>Instant Demo Payment Complete</strong> — Split progress &amp; receipt updated."
        : "<strong>Payment Verified On-Chain</strong> — Receipt recorded.";
    }
    const expLink = $("receiptExplorerLink");
    if (isDemo) {
      expLink.classList.add("hidden");
    } else {
      expLink.classList.remove("hidden");
      const clusterParam = state.health?.solana_cluster === "mainnet-beta" ? "" : "?cluster=devnet";
      expLink.href = `https://explorer.solana.com/tx/${sig}${clusterParam}`;
    }
  } else {
    refreshQuote();
  }
}

async function renderSplitGroup(inv) {
  const box = $("splitGroupBox");
  if (!inv || !inv.group_id) {
    box.classList.add("hidden");
    return;
  }
  try {
    const res = await apiJson(`/api/groups/${encodeURIComponent(inv.group_id)}`);
    const grp = res.group;
    if (!grp) {
      box.classList.add("hidden");
      return;
    }
    const fiatMeta = state.health?.supported_fiats?.[grp.fiat_currency.toLowerCase()] || { symbol: "" };
    const pct = grp.total_shares > 0 ? Math.round((grp.paid_shares / grp.total_shares) * 100) : 0;
    $("splitGroupTitle").textContent = `Split Bill (${grp.paid_shares}/${grp.total_shares} paid)`;
    $("splitGroupStats").textContent =
      `${fiatMeta.symbol}${Number(grp.paid_fiat_amount).toFixed(2)} / ${fiatMeta.symbol}${Number(grp.total_fiat_amount).toFixed(2)} ${grp.fiat_currency}`;
    $("splitGroupBar").style.width = `${pct}%`;

    const pills = $("splitSharePills");
    pills.innerHTML = "";
    for (const sh of grp.shares || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      const isCurrent = sh.id === inv.id;
      btn.className = `token-pill ${isCurrent ? "active" : ""}`;
      btn.textContent = `Friend ${sh.split_index} (${fiatMeta.symbol}${Number(sh.fiat_amount).toFixed(2)} • ${sh.status})`;
      btn.addEventListener("click", async () => {
        const fetched = await apiJson(`/api/invoices/${encodeURIComponent(sh.id)}`);
        state.activeInvoice = fetched.invoice;
        window.history.replaceState({}, "", `/pay/${sh.id}`);
        renderActiveInvoice();
      });
      pills.appendChild(btn);
    }
    box.classList.remove("hidden");
    const nextBtn = $("nextFriendBtn");
    if (nextBtn) {
      const nextUnpaid = (grp.shares || []).find((s) => s.status !== "paid" && s.id !== inv.id);
      if (inv.status === "paid" && nextUnpaid) {
        nextBtn.textContent = `Pay Friend ${nextUnpaid.split_index}'s Share →`;
        nextBtn.onclick = async () => {
          const fetched = await apiJson(`/api/invoices/${encodeURIComponent(nextUnpaid.id)}`);
          state.activeInvoice = fetched.invoice;
          window.history.replaceState({}, "", `/pay/${nextUnpaid.id}`);
          renderActiveInvoice();
        };
        nextBtn.classList.remove("hidden");
      } else {
        nextBtn.classList.add("hidden");
      }
    }
  } catch {
    box.classList.add("hidden");
  }
}

function renderInvoiceList() {
  const list = $("invoiceList");
  list.innerHTML = "";
  for (const inv of state.invoices) {
    const fiatMeta = state.health?.supported_fiats?.[inv.fiat_currency.toLowerCase()] || { symbol: "" };
    const div = document.createElement("div");
    div.className = "invoice-item";
    div.innerHTML = `
      <div>
        <div style="font-weight:600;font-size:0.9rem;">${escapeHtml(inv.label)}</div>
        <div class="muted">${fiatMeta.symbol}${Number(inv.fiat_amount).toFixed(2)} ${inv.fiat_currency} • ${inv.id}</div>
      </div>
      <span class="pill-status ${inv.status}">${inv.status}</span>
    `;
    div.addEventListener("click", () => {
      state.activeInvoice = inv;
      window.history.replaceState({}, "", `/pay/${inv.id}`);
      switchTab("pay");
      renderActiveInvoice();
    });
    list.appendChild(div);
  }
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function updatePayButtonLabel() {
  const btn = $("payNowBtn");
  const q = state.latestQuote;
  if (!state.walletAddress) {
    btn.textContent = "Connect Phantom & Pay";
    return;
  }
  if (!q) {
    btn.textContent = "Pay with Phantom (Devnet)";
    return;
  }
  if (q.mint === SOL_MINT) {
    btn.textContent = `Pay ${formatTokenAmount(q.token_amount)} SOL via Phantom (${state.health?.solana_cluster || "devnet"})`;
  } else {
    btn.textContent = `Quoted in ${q.symbol} — Settle SOL Equivalent via Phantom (${state.health?.solana_cluster || "devnet"})`;
  }
}

async function refreshWalletBalance() {
  if (!state.walletAddress) return;
  try {
    const res = await apiJson(`/api/solana/balance?address=${encodeURIComponent(state.walletAddress)}`);
    state.walletBalanceSol = res.sol;
    $("walletSummary").textContent =
      `Connected: ${state.walletAddress.slice(0, 6)}...${state.walletAddress.slice(-6)} • Balance: ${res.sol.toFixed(4)} SOL (${state.health?.solana_cluster || "devnet"})`;
  } catch {
    $("walletSummary").textContent =
      `Connected: ${state.walletAddress.slice(0, 6)}...${state.walletAddress.slice(-6)}`;
  }
}

async function connectWallet() {
  const provider = getPhantomProvider();
  if (!provider) {
    showNotice(
      "Phantom wallet extension was not detected in this browser. Install Phantom (free) and switch its network to Devnet to sign test payments.",
      "error"
    );
    return null;
  }
  try {
    const resp = await provider.connect();
    state.walletAddress = resp.publicKey.toString();
    $("connectWalletBtn").textContent =
      `${state.walletAddress.slice(0, 4)}...${state.walletAddress.slice(-4)}`;
    if (state.health?.solana_cluster === "devnet") {
      $("airdropBtn").classList.remove("hidden");
    }
    showNotice("", "info");
    await refreshWalletBalance();
    updatePayButtonLabel();
    $("scanWalletInput").value = state.walletAddress;
    $("scanNetworkSelect").value = state.health?.solana_cluster === "mainnet-beta" ? "mainnet" : "devnet";
    scanWalletHoldings();
    return state.walletAddress;
  } catch (err) {
    showNotice(`Wallet connection cancelled: ${err.message}`, "error");
    return null;
  }
}

async function handleAirdrop() {
  if (!state.walletAddress) return;
  $("airdropBtn").disabled = true;
  $("airdropBtn").textContent = "Requesting 1 SOL...";
  try {
    const res = await apiJson("/api/solana/airdrop", {
      method: "POST",
      body: JSON.stringify({ address: state.walletAddress }),
    });
    showNotice(`Devnet airdrop requested (sig: ${res.signature.slice(0, 14)}...). Refreshing balance...`, "success");
    setTimeout(refreshWalletBalance, 3500);
  } catch (err) {
    showNotice(`Devnet faucet rate-limited or failed: ${err.message}. You can also use https://faucet.solana.com/`, "error");
  } finally {
    $("airdropBtn").disabled = false;
    $("airdropBtn").textContent = "Get 1 Free Devnet Test SOL";
  }
}

async function scanWalletHoldings() {
  const addr = $("scanWalletInput").value.trim();
  const inv = state.activeInvoice;
  if (!addr || !inv) return;
  const net = $("scanNetworkSelect").value;
  $("walletScanSummary").textContent = `Scanning ${net} balances via Solana RPC & CoinGecko...`;
  $("walletScanResults").innerHTML = "";

  try {
    const qs = new URLSearchParams({
      address: addr,
      fiat: inv.fiat_currency,
      amount: String(inv.fiat_amount),
      network: net,
    });
    const res = await apiJson(`/api/wallet-scan?${qs.toString()}`);
    const rec = res.recommended;
    const planBox = $("multiTokenPlanBox");
    const sumEl = $("walletScanSummary");
    sumEl.classList.remove("hidden");
    if (rec) {
      const fricTxt = rec.est_friction_bps !== undefined ? ` (~${(rec.est_friction_bps / 100).toFixed(2)}% est. swap cost)` : "";
      sumEl.className = "status-banner success";
      sumEl.textContent =
        `💡 Best Choice: Pay with ${rec.symbol}${fricTxt} — covers 100% of this bill! (Wallet total: ${res.fiat_symbol}${res.total_fiat_value.toLocaleString()} ${res.fiat_currency})`;
      planBox.classList.add("hidden");
    } else {
      sumEl.className = "status-banner info";
      sumEl.textContent =
        `Wallet total: ${res.fiat_symbol}${res.total_fiat_value.toLocaleString()} ${res.fiat_currency} • No single token covers the full bill.`;
      const plan = res.multi_token_plan;
      if (plan && plan.legs && plan.legs.length > 0) {
        const parts = plan.legs
          .slice(0, 4)
          .map((l) => `${l.use_ui_amount} ${l.symbol} (${l.pct_of_bill}%)`)
          .join(" + ");
        const wFric = plan.weighted_friction_bps !== undefined ? ` (~${plan.weighted_friction_bps} bps weighted friction)` : "";
        if (plan.possible) {
          planBox.className = "status-banner success";
          planBox.textContent = `Optimal Min-Friction Split covers 100%${wFric}: ${parts}`;
        } else {
          planBox.className = "status-banner info";
          planBox.textContent =
            `Combined holdings cover ${res.fiat_symbol}${plan.covered_fiat.toFixed(2)} (${parts}); short by ${res.fiat_symbol}${plan.shortfall_fiat.toFixed(2)}.`;
        }
        planBox.classList.remove("hidden");
      } else {
        planBox.classList.add("hidden");
      }
    }

    const container = $("walletScanResults");
    for (const h of (res.holdings || []).slice(0, 6)) {
      const isRec = rec && rec.mint === h.mint;
      const row = document.createElement("div");
      row.className = "invoice-item";
      row.style.padding = "9px 11px";
      const badgeClass = h.can_cover ? "paid" : "pending";
      const badgeLabel = isRec ? "Recommended" : h.can_cover ? "Covers bill" : "Partial";
      row.innerHTML = `
        <div>
          <div style="font-weight:600;font-size:0.86rem;">${escapeHtml(h.symbol)} <span class="muted">(${h.ui_amount})</span></div>
          <div class="muted">${res.fiat_symbol}${Number(h.fiat_value).toFixed(2)} ${res.fiat_currency}</div>
        </div>
        <span class="pill-status ${badgeClass}">${badgeLabel}</span>
      `;
      row.addEventListener("click", () => {
        state.selectedMint = h.mint;
        $("customMintInput").value = h.mint;
        renderTokenPills();
        switchTab("pay");
        refreshQuote();
      });
      container.appendChild(row);
    }
  } catch (err) {
    $("walletScanSummary").textContent = `Scan failed: ${err.message}`;
  }
}

async function handlePayNow() {
  const inv = state.activeInvoice;
  if (!inv) return;
  if (!state.walletAddress) {
    const addr = await connectWallet();
    if (!addr) return;
  }

  const provider = getPhantomProvider();
  if (!provider) return;

  const btn = $("payNowBtn");
  btn.disabled = true;
  $("payStatusMsg").textContent = "Building Solana Action transaction...";

  try {
    // 1. Fetch unsigned transaction from our Solana Actions endpoint (supports SOL or SPL)
    let actionRes;
    let payMint = state.selectedMint || SOL_MINT;
    try {
      actionRes = await apiJson(
        `/api/actions/pay?invoice=${encodeURIComponent(inv.id)}&mint=${encodeURIComponent(payMint)}`,
        {
          method: "POST",
          body: JSON.stringify({ account: state.walletAddress }),
        }
      );
    } catch (splErr) {
      if (payMint !== SOL_MINT) {
        $("payStatusMsg").textContent = `${splErr.message} Falling back to SOL settlement on Devnet...`;
        payMint = SOL_MINT;
        actionRes = await apiJson(`/api/actions/pay?invoice=${encodeURIComponent(inv.id)}`, {
          method: "POST",
          body: JSON.stringify({ account: state.walletAddress }),
        });
      } else {
        throw splErr;
      }
    }

    // 2. Deserialize via @solana/web3.js ESM and request Phantom signature
    const { Transaction } = await import("https://esm.sh/@solana/web3.js@1.95.8");
    const rawBytes = Uint8Array.from(atob(actionRes.transaction), (c) => c.charCodeAt(0));
    const tx = Transaction.from(rawBytes);

    $("payStatusMsg").textContent = "Waiting for Phantom approval (ensure Phantom is on Devnet)...";
    const signed = await provider.signAndSendTransaction(tx);
    const sig = signed.signature;

    $("payStatusMsg").textContent = `Submitted (${sig.slice(0, 12)}...). Confirming on-chain...`;

    // 3. Poll verify endpoint briefly for Devnet confirmation
    await verifySignatureWithRetry(inv.id, sig, actionRes);
  } catch (err) {
    showNotice(`Payment did not complete: ${err.message}`, "error");
    $("payStatusMsg").textContent = "";
  } finally {
    btn.disabled = false;
    updatePayButtonLabel();
  }
}

async function verifySignatureWithRetry(invoiceId, sig, actionMeta = null) {
  const q = state.latestQuote;
  let lastError = null;
  for (let attempt = 0; attempt < 8; attempt++) {
    try {
      const res = await apiJson(`/api/invoices/${encodeURIComponent(invoiceId)}/verify`, {
        method: "POST",
        body: JSON.stringify({
          tx_signature: sig,
          token_symbol: actionMeta?.symbol || q?.symbol || "SOL",
          token_mint: actionMeta?.mint || SOL_MINT,
          token_decimals: actionMeta?.decimals || q?.decimals || 9,
          token_amount: actionMeta?.token_amount || q?.token_amount || 0,
          usd_amount: actionMeta?.usd_amount || q?.usd_amount || 0,
        }),
      });
      state.activeInvoice = res.invoice;
      await reloadInvoices();
      renderActiveInvoice();
      refreshWalletBalance();
      showNotice("Transaction verified on Solana and receipt saved!", "success");
      $("payStatusMsg").textContent = "";
      return;
    } catch (err) {
      lastError = err;
      await new Promise((r) => setTimeout(r, 2000));
    }
  }
  throw lastError || new Error("Confirmation timed out; try manual verify with the signature.");
}

async function reloadInvoices() {
  const data = await apiJson("/api/invoices");
  state.invoices = data.invoices || [];
  renderInvoiceList();
}

async function init() {
  try {
    state.health = await apiJson("/api/health");
    $("clusterBadge").textContent = state.health.solana_cluster;

    // Populate fiat selector on Request tab
    const fiatSel = $("reqFiat");
    for (const [code, info] of Object.entries(state.health.supported_fiats)) {
      const opt = document.createElement("option");
      opt.value = code.toUpperCase();
      opt.textContent = `${code.toUpperCase()} (${info.symbol})`;
      fiatSel.appendChild(opt);
    }

    renderTokenPills();
    await reloadInvoices();

    // Check URL path /pay/<id>
    const match = window.location.pathname.match(/^\/pay\/([A-Za-z0-9_-]+)$/);
    if (match) {
      const found = state.invoices.find((i) => i.id === match[1]);
      if (found) {
        state.activeInvoice = found;
      } else {
        const fetched = await apiJson(`/api/invoices/${encodeURIComponent(match[1])}`);
        state.activeInvoice = fetched.invoice;
      }
    } else {
      state.activeInvoice = state.invoices[0] || null;
    }

    renderActiveInvoice();
  } catch (err) {
    showNotice(`Failed to initialize GeckoPay: ${err.message}`, "error");
  }

  $("tabPay").addEventListener("click", () => switchTab("pay"));
  $("tabOptimizer").addEventListener("click", () => switchTab("optimizer"));
  $("tabRequest").addEventListener("click", () => switchTab("request"));

  $("trySplitDinnerBtn").addEventListener("click", async () => {
    try {
      const created = await apiJson("/api/invoices", {
        method: "POST",
        body: JSON.stringify({
          label: "Team Dinner (Central)",
          fiat_currency: "HKD",
          fiat_amount: 300,
          merchant_wallet: DEMO_DEVNET_MERCHANT,
          split_count: 3,
        }),
      });
      state.activeInvoice = created.invoice;
      window.history.replaceState({}, "", `/pay/${created.invoice.id}`);
      await reloadInvoices();
      switchTab("pay");
      renderActiveInvoice();
      showNotice("Created HK$300 dinner split 3 ways (HK$100 each)! Click 'Instant Demo Pay' to watch the progress bar fill up.", "success");
    } catch (err) {
      showNotice(err.message, "error");
    }
  });

  $("tryCoffeeBtn").addEventListener("click", async () => {
    try {
      const created = await apiJson("/api/invoices", {
        method: "POST",
        body: JSON.stringify({
          label: "Morning Coffee & Croissant",
          fiat_currency: "USD",
          fiat_amount: 15,
          merchant_wallet: DEMO_DEVNET_MERCHANT,
          split_count: 1,
        }),
      });
      state.activeInvoice = created.invoice;
      window.history.replaceState({}, "", `/pay/${created.invoice.id}`);
      await reloadInvoices();
      switchTab("pay");
      renderActiveInvoice();
    } catch (err) {
      showNotice(err.message, "error");
    }
  });

  $("goOptimizerBtn").addEventListener("click", () => {
    switchTab("optimizer");
    if (!$("scanWalletInput").value.trim()) {
      $("scanWalletInput").value = "vines1vzrYbzLMRdu58ou5XTby4qAqVRLmqo36NKPTg";
      $("scanNetworkSelect").value = "mainnet";
    }
    scanWalletHoldings();
  });

  $("demoPayBtn").addEventListener("click", async () => {
    const inv = state.activeInvoice;
    if (!inv) return;
    const btn = $("demoPayBtn");
    btn.disabled = true;
    btn.textContent = "Settling...";
    try {
      const q = state.latestQuote;
      const res = await apiJson(`/api/invoices/${encodeURIComponent(inv.id)}/demo-pay`, {
        method: "POST",
        body: JSON.stringify({
          token_symbol: q?.symbol || "USDC",
          token_mint: q?.mint || SOL_MINT,
          token_amount: q?.token_amount || 0,
          usd_amount: q?.usd_amount || 0,
        }),
      });
      state.activeInvoice = res.invoice;
      await reloadInvoices();
      renderActiveInvoice();
      showNotice("Instant Demo Payment settled! Split bill progress & receipt updated.", "success");
    } catch (err) {
      showNotice(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "⚡ Instant Demo Pay";
    }
  });
  $("connectWalletBtn").addEventListener("click", connectWallet);
  $("airdropBtn").addEventListener("click", handleAirdrop);
  $("scanWalletBtn").addEventListener("click", scanWalletHoldings);
  $("sampleMainnetWalletBtn").addEventListener("click", () => {
    $("scanWalletInput").value = "vines1vzrYbzLMRdu58ou5XTby4qAqVRLmqo36NKPTg";
    $("scanNetworkSelect").value = "mainnet";
    scanWalletHoldings();
  });
  $("toggleQrBtn").addEventListener("click", () => {
    const box = $("qrBox");
    const isHidden = box.classList.toggle("hidden");
    $("toggleQrBtn").textContent = isHidden ? "Show Solana Pay QR" : "Hide Solana Pay QR";
  });
  $("payNowBtn").addEventListener("click", handlePayNow);
  $("printReceiptBtn").addEventListener("click", () => window.print());

  $("checkCustomMintBtn").addEventListener("click", () => {
    const val = $("customMintInput").value.trim();
    if (!val) return;
    state.selectedMint = val;
    renderTokenPills();
    refreshQuote();
  });

  $("copyShareLinkBtn").addEventListener("click", async () => {
    if (!state.activeInvoice) return;
    const url = `${window.location.origin}/pay/${state.activeInvoice.id}`;
    await navigator.clipboard.writeText(url);
    showNotice(`Copied checkout link: ${url}`, "success");
  });

  $("copyBlinkBtn").addEventListener("click", async () => {
    if (!state.activeInvoice) return;
    const url = `${window.location.origin}/api/actions/pay?invoice=${state.activeInvoice.id}`;
    await navigator.clipboard.writeText(url);
    showNotice(`Copied Solana Action (Blink) endpoint: ${url}`, "success");
  });

  $("verifyManualSigBtn").addEventListener("click", async () => {
    const sig = $("manualSigInput").value.trim();
    if (!sig || !state.activeInvoice) return;
    try {
      await verifySignatureWithRetry(state.activeInvoice.id, sig);
    } catch (err) {
      showNotice(err.message, "error");
    }
  });

  $("fillConnectedBtn").addEventListener("click", async () => {
    if (!state.walletAddress) await connectWallet();
    if (state.walletAddress) $("reqMerchantWallet").value = state.walletAddress;
  });

  $("fillDemoWalletBtn").addEventListener("click", () => {
    $("reqMerchantWallet").value = DEMO_DEVNET_MERCHANT;
  });

  const updateSplitPreview = () => {
    const cnt = Number($("reqSplitCount").value || 1);
    const amt = Number($("reqAmount").value || 0);
    const fiat = $("reqFiat").value || "USD";
    const sym = state.health?.supported_fiats?.[fiat.toLowerCase()]?.symbol || "";
    if (cnt > 1 && amt > 0) {
      $("splitPreviewNote").textContent =
        `Creates ${cnt} linked checkout pages (~${sym}${(amt / cnt).toFixed(2)} ${fiat} each) with a shared group progress bar.`;
    } else {
      $("splitPreviewNote").textContent = "";
    }
  };
  $("reqSplitCount").addEventListener("change", updateSplitPreview);
  $("reqAmount").addEventListener("input", updateSplitPreview);
  $("reqFiat").addEventListener("change", updateSplitPreview);

  $("createInvoiceForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const splitCount = Number($("reqSplitCount").value || 1);
      const created = await apiJson("/api/invoices", {
        method: "POST",
        body: JSON.stringify({
          label: $("reqLabel").value,
          fiat_currency: $("reqFiat").value,
          fiat_amount: Number($("reqAmount").value),
          merchant_wallet: $("reqMerchantWallet").value,
          memo: $("reqMemo").value,
          split_count: splitCount,
        }),
      });
      state.activeInvoice = created.invoice;
      window.history.replaceState({}, "", `/pay/${created.invoice.id}`);
      await reloadInvoices();
      switchTab("pay");
      renderActiveInvoice();
      showNotice(
        splitCount > 1
          ? `Split bill created for ${splitCount} friends! Share each friend's link below.`
          : "Payment request created! Share the link or test checkout below.",
        "success"
      );
    } catch (err) {
      showNotice(err.message, "error");
    }
  });
}

init();
