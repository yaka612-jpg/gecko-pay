# GeckoPay — Local-Currency Solana Pay Checkout with Plain-English Token Safety

- **Demo Video (1080p Full-HD Walkthrough):** https://youtu.be/0968wugdm9s

> **Price in your local currency. Pay with any Solana token. Get a plain-English liquidity & safety check before you sign.**

Built from scratch during the **Long Tail: Consumer Apps with CoinGecko Data** hackathon (Dec 2026).

---

## Why GeckoPay?

Everyday freelancers, merchants, and buyers want to price items in familiar money (`USD`, `HKD`, `EUR`, `GBP`, `JPY`, `SGD`, `MYR`, `PHP`, `NGN`, etc.) while paying with whatever Solana token they hold — without opening a 10-tab trading terminal or guessing whether a token is safe or liquid enough to convert.

GeckoPay keeps the complex CoinGecko on-chain math in the backend and shows consumers one simple, jargon-free checkout flow.

---

## Key Features

- **Local-Currency Invoicing & Group Split Bills:** Create a shareable `/pay/<invoice_id>` checkout link in 12+ fiat currencies (`USD`, `HKD`, `EUR`, `GBP`, `JPY`, `SGD`, `TWD`, `AUD`, `CAD`, `MYR`, `PHP`, `NGN`), or split a bill across **2–6 friends** with a live group payment progress bar where each friend pays in any Solana token.
- **Pay-with-Any-Token Live Quoting + Jupiter Swap Route Preview:** Select popular Solana assets (`SOL`, `USDC`, `USDT`, `JUP`, `BONK`, `PYTH`, `WIF`) or paste **any Solana SPL / Token-2022 mint address** to get a live CoinGecko quote, 7-day trend sparkline, and live Jupiter DEX route + price impact preview to USDC.
- **"What Can I Pay With?" Wallet Scanner & Multi-Token Plan:** Connect Phantom or inspect any Solana wallet (Mainnet or Devnet) to scan SOL, SPL, and Token-2022 balances, value every holding in your local currency via CoinGecko, recommend the safest single token, or compute a **Multi-Token Coverage Plan** when combining smaller balances.
- **Dual-Verified Pre-Pay Safety Check (CoinGecko + Solana RPC):** Combines CoinGecko/GeckoTerminal pool depth, pool age, and top-10 holder concentration with live Solana RPC `getAccountInfo` verification to catch active mint/freeze authorities and **Token-2022 extensions** (`transferFeeConfig`, `permanentDelegate`, `nonTransferable`) in plain English.
- **Solana Devnet Settlement + Solana Actions (Blinks) + Scannable QR:**
  - Connect **Phantom** wallet on Solana Devnet (with a 1-click **Get 1 Free Devnet Test SOL** faucet button).
  - Generates standard **Solana Actions / Blinks** (`GET /actions.json`, `GET/POST /api/actions/pay?invoice=<id>` supporting both native SOL and SPL `TransferChecked`), **Solana Pay** URIs, and local SVG **QR Codes** (`GET /api/qr`).
  - Verifies confirmed transactions directly against Solana JSON-RPC and generates a printable receipt with a Solana Explorer link.

---

## How Coingecko API is used

GeckoPay's Python backend (`geckopay/coingecko.py`) connects to CoinGecko API v3 (`api.coingecko.com` for Public/Demo keys or `pro-api.coingecko.com` for Analyst/Pro keys) with short-TTL in-memory caching:

1. **Fiat & Curated Token Pricing (`/simple/price`):** Derives live local fiat exchange rates and prices for major Solana assets (`solana`, `usd-coin`, `tether`, `jupiter-exchange-solana`, `bonk`, `pyth-network`, `dogwifcoin`).
2. **Any-Token Onchain Pricing (`/onchain/simple/networks/solana/token_price/{address}`):** Quotes any arbitrary Solana token mint pasted by the buyer.
3. **Token Security & Pool Liquidity (`/onchain/networks/solana/tokens/{address}`, `/info`, `/pools`):** Retrieves top DEX pool reserves in USD, pool creation age, 24h volume, mint/freeze authority flags, and top-10 holder distribution to power GeckoPay's plain-English pre-pay safety verdict (`geckopay/safety.py`).
4. **7-Day Price Context (`/coins/{id}/market_chart`):** Powers the clean 7-day trend sparkline on checkout.

Price data provided by [CoinGecko](https://www.coingecko.com/en/api/?utm_source=geckopay&utm_medium=referral). On-chain pool & safety data provided by [GeckoTerminal](https://www.geckoterminal.com/?utm_source=geckopay&utm_medium=referral).

---

## How Solana is used

1. **Non-Custodial Phantom Wallet Signing (`static/app.js`):** Buyers connect their Solana wallet (defaulting to **Solana Devnet** so judges can test without spending real funds) and sign transactions locally in their wallet.
2. **Solana Actions & Blinks (`geckopay/app.py` & `geckopay/solana_rpc.py`):** Exposes `/actions.json` and `/api/actions/pay` (`GET` Blink metadata + `POST` unsigned legacy transaction serializer containing `SystemProgram.transfer` + `Memo` instruction with the invoice ID).
3. **Solana Pay URI & On-Chain RPC Verification:** Generates `solana:` payment URIs and verifies submitted transaction signatures against Solana RPC (`getTransaction` with `confirmed` commitment), checking recipient balance deltas and transfer instructions before marking an invoice paid in SQLite.
4. **1-Click Devnet Faucet Helper:** Calls `requestAirdrop` on Solana Devnet RPC so first-time users can immediately test a full payment end-to-end.

---

## Quickstart (Zero External Dependencies)

GeckoPay runs on **Python 3.9+ standard library** with no `npm install` or C++ build steps required.

### 1. Clone & configure

```bash
git clone <your-repo-url>
cd geckopay
cp .env.example .env
```

Edit `.env` (optional — works on `public` CoinGecko tier out of the box, or add your Demo / Hackathon Analyst Pro key):

```env
COINGECKO_API_KEY=your_key_here
COINGECKO_API_TIER=pro   # public | demo | pro
SOLANA_CLUSTER=devnet
```

### 2. Run the server

```bash
python3 server.py
```

Open **http://127.0.0.1:8787** in your browser.

### 3. Run the test suite

```bash
python3 -m unittest discover -s tests -v
```

---

## Screenshots

### 1. Consumer Checkout — Split Bill, Live CoinGecko Quote, Jupiter Route, Solana RPC Safety Check, Wallet Scanner & QR Code
![GeckoPay Checkout with Split Bill, Jupiter Route, Safety Check, Wallet Scanner, and QR Code](docs/screenshots/checkout_split_qr.png)

### 2. Local-Currency Merchant Request & Split Bill Builder
![GeckoPay Local-Currency Request Payment and Split Bill Builder](docs/screenshots/request_split.png)

---

## One-Click Cloud Deployment (Render / Docker)

- **Render:** Connect this repository on [Render](https://render.com) — `render.yaml` is pre-configured to run `python3 server.py` on the free tier. Add `COINGECKO_API_KEY` and `COINGECKO_API_TIER=pro` (or `demo`) in Environment Variables if you have a key.
- **Docker:** `docker build -t geckopay . && docker run -p 8787:8787 geckopay`

---

## Quantitative Checkout Protection & Cost Optimization
- **99% 2-Minute VaR FX Checkout Cushion (`geckopay/coingecko.py`):** Scales 7-day CoinGecko log-return volatility to a 2-minute Solana confirmation window ($z_{0.99} = 2.326$) to compute an exact volatility buffer in bps so local-currency bills never underpay during volatile markets.
- **Minimum-Friction Multi-Token Payment Optimizer:** Ranks single-token recommendations and fractional multi-token split legs by estimated execution friction (`est_friction_bps`, solving the LP relaxation of minimum-cost bill coverage) and reports `weighted_friction_bps`.
