# GeckoPay — 2.5-Minute Hackathon Demo Script (Long Tail: Consumer Apps)

**Goal:** Show how someone new to crypto can price a real bill in local currency, split it with friends, avoid risky tokens using plain-English safety checks, and settle on Solana Devnet with a verified receipt — all in under 3 minutes.

---

## Scene 1 — The Problem & Merchant Request (0:00 – 0:40)
- **Screen:** Open GeckoPay -> click **Request Payment** tab.
- **Action:** Type `"Team Dinner"` • Select `HKD (HK$)` • Amount `300.00` • Choose **Split 3 ways** (`HK$100.00 HKD` each) • Click **Use Demo Devnet Wallet** -> **Create Checkout Link & Blink**.
- **Narration:** *"Everyday merchants and friends think in HKD, USD, or EUR — not token decimals. With GeckoPay, I price a HK$300 dinner, split it 3 ways, and get instant checkout links, Solana Pay QR codes, and Blink URLs."*

## Scene 2 — Plain-English Quote, Jupiter Route & Dual Safety Check (0:40 – 1:30)
- **Screen:** Checkout page for Friend 1 (`HK$100.00 HKD`), showing the **Split Bill Progress Bar (0/3 paid)**.
- **Action:**
  1. Show live **SOL** quote + 7-day sparkline (powered by CoinGecko).
  2. Click **BONK** -> show live **Jupiter swap route & price impact to USDC** + **Solana RPC Verified** badge + plain-English safety bullets (pool liquidity, pool age, fixed supply, top-10 holder distribution).
  3. Paste a custom Solana mint (e.g. ORCA `orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE`) -> click **Check Token** -> show instant on-chain liquidity & authority check.
- **Narration:** *"Before signing, GeckoPay combines CoinGecko & GeckoTerminal pool data with live Solana RPC inspection — including Token-2022 transfer-fee detection — so buyers get a plain-English verdict instead of a 10-tab dashboard."*

## Scene 3 — "What Can I Pay With?" Wallet Scanner (1:30 – 2:00)
- **Screen:** Right sidebar **What Can I Pay With?** card.
- **Action:** Click **Preview Sample Wallet** -> show SOL + SPL balances priced in HKD, automatic **Recommended** badge (and mention the Multi-Token Coverage Plan when no single token covers 100%).
- **Narration:** *"New users don't have to guess which token covers the bill — GeckoPay scans their wallet in local currency and recommends the safest option."*

## Scene 4 — Non-Custodial Devnet Payment, QR & Verified Receipt (2:00 – 2:45)
- **Screen:** Click **Show Solana Pay QR** briefly -> then click **Connect Phantom & Pay** (on Solana Devnet).
- **Action:** Approve in Phantom -> GeckoPay verifies the confirmed signature via Solana RPC -> shows **Payment Verified On-Chain** receipt + **Solana Explorer** link + **Split Bill Progress Bar** updating to `1/3 paid`!
- **Narration:** *"Payments settle wallet-to-wallet via Solana Actions with an on-chain Memo, verified directly against Solana RPC. Simple enough for anyone to use next week."*
