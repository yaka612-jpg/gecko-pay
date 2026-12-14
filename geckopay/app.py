"""HTTP application router and Solana Actions / REST API handlers for GeckoPay."""

from __future__ import annotations

import json
import mimetypes
import re
import urllib.parse
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .coingecko import (
    CURATED_BY_MINT,
    CURATED_SOLANA_TOKENS,
    SUPPORTED_FIATS,
    CoinGeckoClient,
    CoinGeckoError,
)
from .config import BASE_DIR, Settings
from .qr import render_qr_svg
from .safety import assess_token_safety
from .solana_rpc import (
    SOL_MINT,
    USDC_MINT,
    SolanaRPCClient,
    SolanaRPCError,
    build_unsigned_sol_transfer_tx,
    build_unsigned_spl_transfer_tx,
    get_jupiter_quote,
    is_valid_solana_address,
)
from .store import InvoiceStore

STATIC_DIR = BASE_DIR / "static"

# Official Solana Devnet & Mainnet CAIP-2 chain IDs for Solana Actions
SOLANA_DEVNET_CAIP2 = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"
SOLANA_MAINNET_CAIP2 = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"


class GeckoPayApp:
    """Dependency container shared across HTTP requests."""

    def __init__(
        self,
        settings: Settings,
        cg: CoinGeckoClient | None = None,
        solana: SolanaRPCClient | None = None,
        store: InvoiceStore | None = None,
        solana_mainnet: SolanaRPCClient | None = None,
    ) -> None:
        self.settings = settings
        self.cg = cg or CoinGeckoClient(settings)
        self.solana = solana or SolanaRPCClient(settings.solana_rpc_url)
        self.solana_mainnet = solana_mainnet or (
            self.solana
            if settings.solana_cluster == "mainnet-beta"
            else SolanaRPCClient(settings.solana_mainnet_rpc_url)
        )
        self.store = store or InvoiceStore(settings.database_path)
        self._ensure_starter_invoice()

    def _ensure_starter_invoice(self) -> None:
        """Create one sample invoice on fresh DB so first-time users can test immediately."""
        if self.store.list_invoices(limit=1):
            return
        # Valid deterministic Solana Devnet demo merchant address (can be replaced in UI)
        self.store.create_invoice(
            merchant_wallet="9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
            fiat_currency="USD",
            fiat_amount=15.00,
            label="Coffee & Croissant (Demo Checkout)",
            memo="GeckoPay-demo-001",
        )

    @property
    def blockchain_id(self) -> str:
        return (
            SOLANA_MAINNET_CAIP2
            if self.settings.solana_cluster == "mainnet-beta"
            else SOLANA_DEVNET_CAIP2
        )

    def handle_quote(self, fiat: str, amount_str: str, mint: str) -> tuple[int, dict[str, Any]]:
        if not is_valid_solana_address(mint):
            return 400, {"error": "Invalid Solana token mint address."}
        try:
            amount = float(amount_str)
        except ValueError:
            return 400, {"error": "Invalid numeric amount."}
        if amount <= 0 or amount > 1_000_000_000:
            return 400, {"error": "Amount must be between 0 and 1,000,000,000."}

        try:
            quote = self.cg.quote_token_for_fiat(fiat, amount, mint)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        except CoinGeckoError as exc:
            return 502, {"error": str(exc)}

        # Enrich with onchain safety & liquidity check + Solana RPC mint verification
        onchain_mint: dict[str, Any] | None = None
        try:
            onchain_mint = self.solana_mainnet.inspect_mint_onchain(mint)
            if onchain_mint.get("decimals") is not None and mint not in CURATED_BY_MINT:
                quote["decimals"] = int(onchain_mint["decimals"])
        except SolanaRPCError:
            onchain_mint = None

        safety: dict[str, Any]
        is_bluechip = mint in {
            SOL_MINT,
            USDC_MINT,
            "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        }
        try:
            details = self.cg.get_onchain_token_details(mint)
            # If onchain endpoint returned symbol/name for custom token, surface it
            t_attrs = details.get("token") or {}
            if mint not in CURATED_BY_MINT:
                quote["symbol"] = t_attrs.get("symbol") or quote["symbol"]
                quote["name"] = t_attrs.get("name") or quote["name"]
                if t_attrs.get("decimals") is not None:
                    quote["decimals"] = int(t_attrs["decimals"])
            safety = assess_token_safety(
                details=details,
                payment_usd=quote["usd_amount"],
                change_24h_pct=quote["change_24h_pct"],
                is_curated_bluechip=is_bluechip,
                onchain_mint=onchain_mint,
            )
        except CoinGeckoError as exc:
            safety = {
                "verdict": "clear" if is_bluechip else "caution",
                "headline": (
                    f"{quote['symbol']} is a major Solana ecosystem asset"
                    if is_bluechip
                    else f"Limited onchain pool details for {quote['symbol']}"
                ),
                "summary_points": [
                    f"Live CoinGecko price resolved (${quote['token_price_usd']:,.6g}).",
                    f"Onchain pool metadata temporarily unavailable ({exc}).",
                ],
                "metrics": {
                    "symbol": quote["symbol"],
                    "name": quote["name"],
                    "total_liquidity_usd": 0.0,
                    "pools_checked": 0,
                    "onchain_rpc_verified": bool((onchain_mint or {}).get("onchain_rpc_verified")),
                    "token_program": (onchain_mint or {}).get("token_program"),
                    "token_2022_extensions": (onchain_mint or {}).get("extensions") or [],
                },
            }

        # Live Jupiter swap route preview (converting token -> USDC for merchant settlement)
        swap_route: dict[str, Any] | None = None
        if mint != USDC_MINT:
            raw_in = max(1, int(round(quote["token_amount"] * (10 ** int(quote["decimals"])))))
            jup = get_jupiter_quote(mint, USDC_MINT, raw_in)
            if jup:
                swap_route = {
                    "dexes": jup["route_labels"],
                    "expected_usdc": round(jup["out_amount_raw"] / 1_000_000, 4),
                    "price_impact_pct": jup["price_impact_pct"],
                    "slippage_bps": jup["slippage_bps"],
                }

        return 200, {
            "quote": quote,
            "safety": safety,
            "swap_route": swap_route,
            "attribution": {
                "price_text": "Price data provided by CoinGecko",
                "price_url": "https://www.coingecko.com/en/api/?utm_source=geckopay&utm_medium=referral",
                "onchain_text": "On-chain pool & safety data provided by GeckoTerminal",
                "onchain_url": "https://www.geckoterminal.com/?utm_source=geckopay&utm_medium=referral",
            },
        }

    def handle_wallet_scan(
        self, address: str, fiat: str, amount_str: str, network: str = "devnet"
    ) -> tuple[int, dict[str, Any]]:
        if not is_valid_solana_address(address):
            return 400, {"error": "Invalid Solana wallet address."}
        try:
            amount = float(amount_str)
        except ValueError:
            return 400, {"error": "Invalid numeric amount."}
        if amount < 0:
            return 400, {"error": "Amount must be non-negative."}

        rpc = self.solana_mainnet if network.lower() == "mainnet" else self.solana
        try:
            holdings = rpc.get_wallet_holdings(address)
        except SolanaRPCError as exc:
            return 502, {"error": str(exc)}

        try:
            priced = self.cg.price_wallet_holdings(holdings, fiat, amount)
        except (ValueError, CoinGeckoError) as exc:
            return 502, {"error": str(exc)}

        return 200, {
            "address": address,
            "network": "mainnet" if network.lower() == "mainnet" else self.settings.solana_cluster,
            **priced,
        }

    def handle_token_check(self, mint: str, usd_str: str) -> tuple[int, dict[str, Any]]:
        if not is_valid_solana_address(mint):
            return 400, {"error": "Invalid Solana token mint address."}
        try:
            payment_usd = max(1.0, float(usd_str))
        except ValueError:
            payment_usd = 25.0

        is_bluechip = mint in {
            SOL_MINT,
            "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
            "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        }
        try:
            onchain_price = self.cg.get_onchain_token_price(mint)
            details = self.cg.get_onchain_token_details(mint)
        except CoinGeckoError as exc:
            return 502, {"error": str(exc)}

        onchain_mint: dict[str, Any] | None = None
        try:
            onchain_mint = self.solana_mainnet.inspect_mint_onchain(mint)
        except SolanaRPCError:
            onchain_mint = None

        safety = assess_token_safety(
            details=details,
            payment_usd=payment_usd,
            change_24h_pct=onchain_price.get("change_24h_pct"),
            is_curated_bluechip=is_bluechip,
            onchain_mint=onchain_mint,
        )
        return 200, {
            "mint": mint,
            "price_usd": onchain_price.get("price_usd"),
            "volume_24h_usd": onchain_price.get("volume_24h_usd"),
            "market_cap_usd": onchain_price.get("market_cap_usd"),
            "safety": safety,
            "pools": details.get("pools") or [],
        }

    def handle_create_invoice(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        merchant = str(body.get("merchant_wallet", "")).strip()
        fiat = str(body.get("fiat_currency", "USD")).strip().upper()
        label = str(body.get("label", "")).strip()
        memo = str(body.get("memo", "")).strip()
        try:
            amount = float(body.get("fiat_amount", 0))
        except (TypeError, ValueError):
            return 400, {"error": "Invalid fiat_amount."}

        if not is_valid_solana_address(merchant):
            return 400, {"error": "Please enter a valid Solana merchant wallet address."}
        if fiat.lower() not in SUPPORTED_FIATS:
            return 400, {"error": f"Unsupported currency: {fiat}"}
        if amount <= 0 or amount > 1_000_000:
            return 400, {"error": "Amount must be between 0 and 1,000,000."}

        try:
            split_count = int(body.get("split_count", 1) or 1)
        except (TypeError, ValueError):
            return 400, {"error": "Invalid split_count."}
        if split_count < 1 or split_count > 10:
            return 400, {"error": "split_count must be between 1 and 10."}

        if split_count == 1:
            invoice = self.store.create_invoice(
                merchant_wallet=merchant,
                fiat_currency=fiat,
                fiat_amount=amount,
                label=label,
                memo=memo,
            )
            return 201, {"invoice": invoice, "group": None}

        group_id, shares = self.store.create_split_invoices(
            merchant_wallet=merchant,
            fiat_currency=fiat,
            total_fiat_amount=amount,
            label=label,
            split_count=split_count,
            memo=memo,
        )
        return 201, {
            "invoice": shares[0],
            "invoices": shares,
            "group": self.store.get_group_summary(group_id),
        }

    def handle_verify_invoice(
        self, invoice_id: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        invoice = self.store.get_invoice(invoice_id)
        if not invoice:
            return 404, {"error": "Invoice not found."}

        tx_sig = str(body.get("tx_signature", "")).strip()
        if not tx_sig or len(tx_sig) < 32:
            return 400, {"error": "Missing or invalid Solana transaction signature."}

        token_symbol = str(body.get("token_symbol", "SOL")).strip() or "SOL"
        token_mint = str(body.get("token_mint", SOL_MINT)).strip() or SOL_MINT
        try:
            token_amount = float(body.get("token_amount", 0))
            usd_amount = float(body.get("usd_amount", 0))
        except (TypeError, ValueError):
            return 400, {"error": "Invalid token_amount or usd_amount."}

        try:
            if token_mint == SOL_MINT:
                min_lamports = 1
                if token_amount > 0:
                    min_lamports = max(1, int(token_amount * 1_000_000_000 * 0.98))
                verification = self.solana.verify_sol_payment(
                    signature=tx_sig,
                    expected_recipient=invoice["merchant_wallet"],
                    min_lamports=min_lamports,
                )
            else:
                decimals = int(body.get("token_decimals") or 6)
                min_raw = max(1, int(token_amount * (10**decimals) * 0.98)) if token_amount > 0 else 1
                verification = self.solana.verify_spl_payment(
                    signature=tx_sig,
                    expected_recipient=invoice["merchant_wallet"],
                    expected_mint=token_mint,
                    min_raw_amount=min_raw,
                )
        except SolanaRPCError as exc:
            return 502, {"error": str(exc)}

        if not verification.get("verified"):
            return 409, {
                "verified": False,
                "error": verification.get("reason", "Verification failed."),
            }

        updated = self.store.mark_paid(
            invoice_id=invoice_id,
            tx_signature=tx_sig,
            payer_wallet=str(verification.get("payer", "")),
            paid_token_symbol=token_symbol,
            paid_token_mint=token_mint,
            paid_token_amount=token_amount,
            paid_usd_amount=usd_amount,
        )
        return 200, {
            "verified": True,
            "verification": verification,
            "invoice": updated,
        }

    def handle_demo_pay_invoice(
        self, invoice_id: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """Instant Demo Mode settlement so users/judges without Phantom Devnet SOL can test split-bill receipts."""
        invoice = self.store.get_invoice(invoice_id)
        if not invoice:
            return 404, {"error": "Invoice not found."}
        if invoice["status"] == "paid":
            return 200, {"simulated": True, "invoice": invoice}

        token_symbol = str(body.get("token_symbol") or "USDC").strip()[:16] or "USDC"
        token_mint = str(body.get("token_mint") or USDC_MINT).strip() or USDC_MINT
        try:
            token_amount = float(body.get("token_amount") or 0.0)
            usd_amount = float(body.get("usd_amount") or 0.0)
        except (TypeError, ValueError):
            token_amount, usd_amount = 0.0, 0.0

        tx_sig = f"DEMO-SIM-{uuid.uuid4().hex[:24]}"
        updated = self.store.mark_paid(
            invoice_id=invoice_id,
            tx_signature=tx_sig,
            payer_wallet="DemoPayer111111111111111111111111111111111",
            paid_token_symbol=token_symbol,
            paid_token_mint=token_mint,
            paid_token_amount=token_amount,
            paid_usd_amount=usd_amount,
        )
        return 200, {"simulated": True, "invoice": updated}

    def handle_action_get(
        self, invoice_id: str | None, host_header: str
    ) -> tuple[int, dict[str, Any]]:
        """Solana Actions GET metadata endpoint (Blink-compatible)."""
        invoice = (
            self.store.get_invoice(invoice_id)
            if invoice_id
            else (self.store.list_invoices(limit=1) or [None])[0]
        )
        if not invoice:
            return 404, {"error": "No invoice available for Solana Action."}

        fiat_sym = SUPPORTED_FIATS.get(
            invoice["fiat_currency"].lower(), {"symbol": ""}
        )["symbol"]
        sol_note = ""
        try:
            quote = self.cg.quote_token_for_fiat(
                invoice["fiat_currency"], invoice["fiat_amount"], SOL_MINT
            )
            sol_note = f" (~{quote['token_amount']:.4f} SOL via CoinGecko)"
        except CoinGeckoError:
            sol_note = ""

        scheme = "http" if host_header.startswith(("127.0.0.1", "localhost")) else "https"
        base = f"{scheme}://{host_header}" if host_header else ""
        return 200, {
            "type": "action",
            "icon": f"{base}/static/icon.svg" if base else "/static/icon.svg",
            "title": f"Pay {invoice['label']}",
            "description": (
                f"Amount: {fiat_sym}{invoice['fiat_amount']:.2f} {invoice['fiat_currency']}"
                f"{sol_note}. Recipient: {invoice['merchant_wallet'][:6]}..."
                f"{invoice['merchant_wallet'][-4:]}. Price data provided by CoinGecko."
            ),
            "label": f"Pay {fiat_sym}{invoice['fiat_amount']:.2f} {invoice['fiat_currency']}",
            "disabled": invoice["status"] == "paid",
            "links": {
                "actions": [
                    {
                        "label": f"Pay in SOL{sol_note}",
                        "href": f"/api/actions/pay?invoice={invoice['id']}",
                    }
                ]
            },
        }

    def handle_action_post(
        self, invoice_id: str | None, body: dict[str, Any], mint_override: str | None = None
    ) -> tuple[int, dict[str, Any]]:
        """Solana Actions POST endpoint returning an unsigned base64 transaction (SOL or SPL)."""
        payer = str(body.get("account", "")).strip()
        if not is_valid_solana_address(payer):
            return 400, {"error": "Invalid payer 'account' public key."}

        mint = (mint_override or str(body.get("mint", "")).strip() or SOL_MINT).strip()
        if not is_valid_solana_address(mint):
            return 400, {"error": "Invalid token mint address."}

        invoice = (
            self.store.get_invoice(invoice_id)
            if invoice_id
            else (self.store.list_invoices(limit=1) or [None])[0]
        )
        if not invoice:
            return 404, {"error": "Invoice not found."}
        if invoice["status"] == "paid":
            return 400, {"error": "Invoice has already been paid."}

        try:
            quote = self.cg.quote_token_for_fiat(
                invoice["fiat_currency"], invoice["fiat_amount"], mint
            )
        except CoinGeckoError as exc:
            return 502, {"error": f"Unable to quote token rate: {exc}"}

        try:
            blockhash = self.solana.get_latest_blockhash()
            if mint == SOL_MINT:
                lamports = max(1000, int(round(quote["token_amount"] * 1_000_000_000)))
                tx_b64 = build_unsigned_sol_transfer_tx(
                    payer_pubkey=payer,
                    recipient_pubkey=invoice["merchant_wallet"],
                    lamports=lamports,
                    recent_blockhash=blockhash,
                    memo=invoice["memo"],
                )
            else:
                payer_ta = self.solana.find_token_account(payer, mint)
                if not payer_ta:
                    return 400, {
                        "error": (
                            f"Your wallet does not hold a token account for {quote['symbol']} on "
                            f"{self.settings.solana_cluster}. Pay in SOL or switch to a wallet holding {quote['symbol']}."
                        )
                    }
                recip_ta = self.solana.find_token_account(invoice["merchant_wallet"], mint)
                if not recip_ta:
                    return 400, {
                        "error": (
                            f"Merchant wallet does not have a {quote['symbol']} token account on "
                            f"{self.settings.solana_cluster}. Pay in SOL instead."
                        )
                    }
                decimals = int(payer_ta.get("decimals") or quote.get("decimals") or 6)
                raw_amt = max(1, int(round(quote["token_amount"] * (10**decimals))))
                tx_b64 = build_unsigned_spl_transfer_tx(
                    payer_pubkey=payer,
                    payer_token_account=payer_ta["pubkey"],
                    recipient_token_account=recip_ta["pubkey"],
                    mint_pubkey=mint,
                    amount_raw=raw_amt,
                    decimals=decimals,
                    recent_blockhash=blockhash,
                    token_program_id=payer_ta["program_id"],
                    memo=invoice["memo"],
                )
        except (SolanaRPCError, ValueError) as exc:
            return 502, {"error": f"Failed to construct Solana transaction: {exc}"}

        return 200, {
            "transaction": tx_b64,
            "mint": mint,
            "symbol": quote["symbol"],
            "token_amount": quote["token_amount"],
            "usd_amount": quote["usd_amount"],
            "decimals": quote["decimals"],
            "message": (
                f"Paying {invoice['fiat_amount']:.2f} {invoice['fiat_currency']} "
                f"({quote['token_amount']:.5f} {quote['symbol']}) for '{invoice['label']}'. "
                "Rate via CoinGecko."
            ),
        }


def make_handler(app: GeckoPayApp) -> type[BaseHTTPRequestHandler]:
    """Bind a GeckoPayApp instance to a BaseHTTPRequestHandler subclass."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep server stdout concise
            return

        def _send_json(self, status: int, payload: Any, is_action: bool = False) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Content-Type, Authorization, Accept-Encoding",
            )
            if is_action:
                self.send_header("X-Action-Version", "2.1.3")
                self.send_header("X-Blockchain-Ids", app.blockchain_id)
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, file_path: Path) -> None:
            if not file_path.is_file():
                self._send_json(404, {"error": "Not found"})
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix == ".svg":
                mime = "image/svg+xml"
            elif file_path.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif file_path.suffix == ".css":
                mime = "text/css; charset=utf-8"
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            if length > 1_000_000:
                return None
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Content-Type, Authorization, Accept-Encoding",
            )
            self.send_header("X-Action-Version", "2.1.3")
            self.send_header("X-Blockchain-Ids", app.blockchain_id)
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or re.fullmatch(r"/pay/[A-Za-z0-9_-]+", path):
                self._send_file(STATIC_DIR / "index.html")
                return

            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                # Prevent path traversal
                target = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                    self._send_json(403, {"error": "Forbidden"})
                    return
                self._send_file(target)
                return

            if path == "/actions.json":
                self._send_json(
                    200,
                    {
                        "rules": [
                            {"pathPattern": "/pay/*", "apiPath": "/api/actions/pay?invoice=*"},
                            {"pathPattern": "/**", "apiPath": "/api/actions/pay"},
                        ]
                    },
                    is_action=True,
                )
                return

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "solana_cluster": app.settings.solana_cluster,
                        "solana_rpc_url": app.settings.solana_rpc_url,
                        "coingecko_tier": app.settings.coingecko_api_tier,
                        "coingecko_key_configured": bool(app.settings.coingecko_api_key),
                        "supported_fiats": SUPPORTED_FIATS,
                        "curated_tokens": CURATED_SOLANA_TOKENS,
                    },
                )
                return

            if path == "/api/quote":
                fiat = (qs.get("fiat") or ["USD"])[0]
                amount = (qs.get("amount") or ["15"])[0]
                mint = (qs.get("mint") or [SOL_MINT])[0]
                code, payload = app.handle_quote(fiat, amount, mint)
                self._send_json(code, payload)
                return

            if path == "/api/token-check":
                mint = (qs.get("mint") or [SOL_MINT])[0]
                usd = (qs.get("usd") or ["25"])[0]
                code, payload = app.handle_token_check(mint, usd)
                self._send_json(code, payload)
                return

            if path == "/api/wallet-scan":
                addr = (qs.get("address") or [""])[0].strip()
                fiat = (qs.get("fiat") or ["USD"])[0]
                amount = (qs.get("amount") or ["15"])[0]
                network = (qs.get("network") or ["devnet"])[0]
                code, payload = app.handle_wallet_scan(addr, fiat, amount, network)
                self._send_json(code, payload)
                return

            if path == "/api/invoices":
                self._send_json(200, {"invoices": app.store.list_invoices(limit=30)})
                return

            m_inv = re.fullmatch(r"/api/invoices/([A-Za-z0-9_-]+)", path)
            if m_inv:
                inv = app.store.get_invoice(m_inv.group(1))
                if not inv:
                    self._send_json(404, {"error": "Invoice not found"})
                    return
                grp = (
                    app.store.get_group_summary(inv["group_id"])
                    if inv.get("group_id")
                    else None
                )
                self._send_json(200, {"invoice": inv, "group": grp})
                return

            m_grp = re.fullmatch(r"/api/groups/([A-Za-z0-9_-]+)", path)
            if m_grp:
                grp = app.store.get_group_summary(m_grp.group(1))
                if not grp:
                    self._send_json(404, {"error": "Split group not found"})
                    return
                self._send_json(200, {"group": grp})
                return

            if path == "/api/solana/balance":
                addr = (qs.get("address") or [""])[0].strip()
                if not is_valid_solana_address(addr):
                    self._send_json(400, {"error": "Invalid Solana address."})
                    return
                try:
                    bal = app.solana.get_balance_sol(addr)
                    self._send_json(200, {"address": addr, "sol": bal})
                except SolanaRPCError as exc:
                    self._send_json(502, {"error": str(exc)})
                return

            if path == "/api/actions/pay":
                inv_id = (qs.get("invoice") or [None])[0]
                code, payload = app.handle_action_get(
                    inv_id, self.headers.get("Host", "")
                )
                self._send_json(code, payload, is_action=True)
                return

            if path == "/api/qr":
                text = (qs.get("data") or [""])[0]
                if not text or len(text) > 360:
                    self._send_json(400, {"error": "QR data must be 1..360 characters."})
                    return
                try:
                    svg_bytes = render_qr_svg(text, box_size=4, quiet=3).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(svg_bytes)))
                self.send_header("Cache-Control", "public, max-age=300")
                self.end_headers()
                self.wfile.write(svg_bytes)
                return

            self._send_json(404, {"error": f"Unknown route: {path}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            body = self._read_json_body()
            if body is None:
                self._send_json(400, {"error": "Invalid JSON body."})
                return

            if path == "/api/invoices":
                code, payload = app.handle_create_invoice(body)
                self._send_json(code, payload)
                return

            m_verify = re.fullmatch(r"/api/invoices/([A-Za-z0-9_-]+)/verify", path)
            if m_verify:
                code, payload = app.handle_verify_invoice(m_verify.group(1), body)
                self._send_json(code, payload)
                return

            m_demo = re.fullmatch(r"/api/invoices/([A-Za-z0-9_-]+)/demo-pay", path)
            if m_demo:
                code, payload = app.handle_demo_pay_invoice(m_demo.group(1), body)
                self._send_json(code, payload)
                return

            if path == "/api/solana/airdrop":
                if app.settings.solana_cluster != "devnet":
                    self._send_json(
                        400, {"error": "Airdrop is only available on Solana Devnet."}
                    )
                    return
                addr = str(body.get("address", "")).strip()
                if not is_valid_solana_address(addr):
                    self._send_json(400, {"error": "Invalid Solana address."})
                    return
                try:
                    sig = app.solana.request_devnet_airdrop(addr, 1.0)
                    self._send_json(200, {"signature": sig, "sol": 1.0})
                except SolanaRPCError as exc:
                    self._send_json(502, {"error": str(exc)})
                return

            if path == "/api/actions/pay":
                inv_id = (qs.get("invoice") or [None])[0]
                mint_override = (qs.get("mint") or [None])[0]
                code, payload = app.handle_action_post(inv_id, body, mint_override=mint_override)
                self._send_json(code, payload, is_action=True)
                return

            self._send_json(404, {"error": f"Unknown route: {path}"})

    return Handler
