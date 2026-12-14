"""Unit and HTTP integration tests for GeckoPay."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

from geckopay.app import GeckoPayApp, make_handler
from geckopay.coingecko import CoinGeckoClient
from geckopay.config import Settings
from geckopay.qr import encode_qr_matrix, render_qr_svg
from geckopay.safety import assess_token_safety
from geckopay.solana_rpc import (
    SOL_MINT,
    TOKEN_PROGRAM_ID,
    USDC_MINT,
    b58decode,
    b58encode,
    build_unsigned_sol_transfer_tx,
    build_unsigned_spl_transfer_tx,
    is_valid_solana_address,
)
from geckopay.store import InvoiceStore


class FakeCoinGecko(CoinGeckoClient):
    """Deterministic CoinGecko stub for offline unit & HTTP route testing."""

    def get_json(self, path: str, params=None, ttl_sec: int = 30):  # type: ignore[override]
        if path == "/simple/price":
            return {
                "usd-coin": {"usd": 1.0, "hkd": 7.8, "eur": 0.92},
                "solana": {"usd": 150.0, "hkd": 1170.0, "usd_24h_change": 3.45},
            }
        if path.startswith("/coins/") and path.endswith("/market_chart"):
            return {"prices": [[i * 1000, 140.0 + i * 2.0] for i in range(10)]}
        if path.startswith("/onchain/simple/networks/solana/token_price/"):
            mint = path.rsplit("/", 1)[-1]
            return {
                "data": {
                    "attributes": {
                        "token_prices": {mint: "0.25"},
                        "h24_price_change_percentage": {mint: "-2.1"},
                        "h24_volume_usd": {mint: "450000"},
                        "market_cap_usd": {mint: "12000000"},
                    }
                }
            }
        if path.endswith("/info"):
            return {
                "data": {
                    "attributes": {
                        "gt_score": 88.5,
                        "mint_authority": "no",
                        "freeze_authority": "no",
                        "holders": {"distribution_percentage": {"top_10": "22.4"}},
                    }
                }
            }
        if path.endswith("/pools"):
            return {
                "data": [
                    {
                        "attributes": {
                            "name": "SOL / USDC",
                            "address": "Pool111111111111111111111111111111111111111",
                            "reserve_in_usd": "4500000",
                            "volume_usd": {"h24": "1200000"},
                            "pool_created_at": "2024-01-10T00:00:00Z",
                            "price_change_percentage": {"h24": "1.2"},
                        }
                    }
                ]
            }
        if path.startswith("/onchain/networks/solana/tokens/"):
            return {
                "data": {
                    "attributes": {
                        "symbol": "SOL",
                        "name": "Solana",
                        "decimals": 9,
                        "total_reserve_in_usd": "4500000",
                    }
                }
            }
        raise AssertionError(f"Unexpected CoinGecko path: {path}")


class FakeSolanaRPC:
    """Deterministic Solana RPC stub for transaction & verification tests."""

    def __init__(self) -> None:
        self.blockhash = "11111111111111111111111111111111"

    def get_latest_blockhash(self) -> str:
        return self.blockhash

    def get_balance_sol(self, address: str) -> float:
        return 2.5

    def request_devnet_airdrop(self, address: str, sol_amount: float = 1.0) -> str:
        return "5fakeAirdropSig111111111111111111111111111111111111111111111"

    def verify_sol_payment(self, signature: str, expected_recipient: str, min_lamports: int = 1):
        if signature.startswith("bad"):
            return {"verified": False, "reason": "Insufficient lamports."}
        return {
            "verified": True,
            "signature": signature,
            "slot": 123456,
            "block_time": 1765200000,
            "lamports_received": max(min_lamports, 100_000_000),
            "payer": "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
        }

    def verify_spl_payment(self, signature: str, expected_recipient: str, expected_mint: str, min_raw_amount: int = 1):
        return {
            "verified": True,
            "signature": signature,
            "slot": 123457,
            "block_time": 1765200005,
            "token_amount_received": max(min_raw_amount, 20_000_000),
            "payer": "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
        }

    def inspect_mint_onchain(self, mint_address: str):
        return {
            "mint": mint_address,
            "onchain_rpc_verified": True,
            "token_program": "spl-token",
            "is_token_2022": False,
            "mint_authority": None,
            "freeze_authority": None,
            "decimals": 9 if mint_address == SOL_MINT else 6,
            "extensions": [],
        }

    def find_token_account(self, owner_address: str, mint_address: str):
        return {
            "pubkey": owner_address,
            "program_id": TOKEN_PROGRAM_ID,
            "amount_raw": 50_000_000,
            "decimals": 6,
        }

    def get_wallet_holdings(self, wallet_address: str):
        return [
            {"mint": SOL_MINT, "ui_amount": 2.5, "decimals": 9, "program": "native-sol"},
            {"mint": USDC_MINT, "ui_amount": 35.0, "decimals": 6, "program": "spl-token"},
        ]


class GeckoPayUnitTests(unittest.TestCase):
    def test_base58_roundtrip_and_address_validation(self) -> None:
        sample = "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g"
        decoded = b58decode(sample)
        self.assertEqual(len(decoded), 32)
        self.assertEqual(b58encode(decoded), sample)
        self.assertTrue(is_valid_solana_address(sample))
        self.assertTrue(is_valid_solana_address(SOL_MINT))
        self.assertFalse(is_valid_solana_address("not-a-valid-address-0OIl"))

    def test_unsigned_solana_tx_builder_format(self) -> None:
        payer = "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g"
        recipient = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
        b64 = build_unsigned_sol_transfer_tx(
            payer_pubkey=payer,
            recipient_pubkey=recipient,
            lamports=150_000_000,
            recent_blockhash="11111111111111111111111111111111",
            memo="GeckoPay-test",
        )
        raw = base64.b64decode(b64)
        # 1 signature count byte (0x01) + 64 zero signature bytes + message header (1, 0, 2)
        self.assertEqual(raw[0], 1)
        self.assertEqual(raw[1:65], b"\x00" * 64)
        self.assertEqual(list(raw[65:68]), [1, 0, 2])
        # 4 accounts (payer, recipient, SystemProgram, MemoProgram)
        self.assertEqual(raw[68], 4)

    def test_safety_assessment_tiers(self) -> None:
        healthy = assess_token_safety(
            details={
                "token": {"symbol": "SAFE", "name": "Safe Token"},
                "info": {
                    "mint_authority": "no",
                    "freeze_authority": "no",
                    "holders": {"distribution_percentage": {"top_10": 18.0}},
                },
                "pools": [
                    {
                        "reserve_in_usd": 500_000,
                        "pool_created_at": "2024-01-01T00:00:00Z",
                    }
                ],
            },
            payment_usd=25.0,
            change_24h_pct=4.5,
        )
        self.assertEqual(healthy["verdict"], "clear")

        risky = assess_token_safety(
            details={
                "token": {"symbol": "RUGGY", "name": "Ruggy Coin"},
                "info": {
                    "mint_authority": "yes",
                    "freeze_authority": "yes",
                    "holders": {"distribution_percentage": {"top_10": 82.0}},
                },
                "pools": [
                    {
                        "reserve_in_usd": 800.0,
                        "pool_created_at": "2026-12-08T00:00:00Z",
                    }
                ],
            },
            payment_usd=25.0,
            change_24h_pct=45.0,
        )
        self.assertEqual(risky["verdict"], "high_risk")
        self.assertGreaterEqual(len(risky["summary_points"]), 4)

    def test_qr_encoder_structure_and_svg(self) -> None:
        uri = f"solana:9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g?amount=0.25&memo=GeckoPay-demo"
        mat = encode_qr_matrix(uri)
        n = len(mat)
        self.assertGreaterEqual(n, 37)
        # Verify top-left 7x7 finder pattern outer ring is dark
        for i in range(7):
            self.assertEqual(mat[0][i], 1)
            self.assertEqual(mat[6][i], 1)
            self.assertEqual(mat[i][0], 1)
            self.assertEqual(mat[i][6], 1)
        svg = render_qr_svg(uri)
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn("<rect ", svg)

    def test_spl_tx_builder_and_token_2022_safety(self) -> None:
        payer = "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g"
        recipient = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
        b64 = build_unsigned_spl_transfer_tx(
            payer_pubkey=payer,
            payer_token_account=payer,
            recipient_token_account=recipient,
            mint_pubkey=USDC_MINT,
            amount_raw=15_000_000,
            decimals=6,
            recent_blockhash="11111111111111111111111111111111",
            memo="GeckoPay-spl",
        )
        raw = base64.b64decode(b64)
        self.assertEqual(raw[0], 1)
        self.assertEqual(list(raw[65:68]), [1, 0, 3])

        t22 = assess_token_safety(
            details={"token": {"symbol": "TAX", "name": "Taxed Token"}, "info": {}, "pools": []},
            payment_usd=15.0,
            onchain_mint={
                "onchain_rpc_verified": True,
                "token_program": "spl-token-2022",
                "is_token_2022": True,
                "mint_authority": None,
                "freeze_authority": None,
                "extensions": ["transferFeeConfig"],
            },
        )
        self.assertEqual(t22["verdict"], "high_risk")
        self.assertTrue(any("transfer fee" in p.lower() for p in t22["summary_points"]))
        self.assertTrue(t22["metrics"]["onchain_rpc_verified"])


class _FakeSocket:
    """In-memory socket wrapper so BaseHTTPRequestHandler can be tested without TCP ports."""

    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, buffering: int = -1):
        return self._rfile if "r" in mode else self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


class GeckoPayHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "test.db"
        settings = Settings(
            coingecko_api_key="",
            coingecko_api_tier="public",
            solana_cluster="devnet",
            solana_rpc_url="https://api.devnet.solana.com",
            solana_mainnet_rpc_url="https://api.mainnet-beta.solana.com",
            host="127.0.0.1",
            port=0,
            database_path=db_path,
        )
        fake_rpc = FakeSolanaRPC()
        self.app = GeckoPayApp(
            settings=settings,
            cg=FakeCoinGecko(settings),
            solana=fake_rpc,  # type: ignore[arg-type]
            solana_mainnet=fake_rpc,  # type: ignore[arg-type]
            store=InvoiceStore(db_path),
        )
        self.handler_cls = make_handler(self.app)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None):
        payload = json.dumps(body).encode("utf-8") if body is not None else b""
        headers_lines = [
            f"{method} {path} HTTP/1.1",
            "Host: 127.0.0.1:8787",
            "Content-Type: application/json",
            f"Content-Length: {len(payload)}",
            "",
            "",
        ]
        raw_req = "\r\n".join(headers_lines).encode("utf-8") + payload
        sock = _FakeSocket(raw_req)
        self.handler_cls(sock, ("127.0.0.1", 12345), None)  # type: ignore[arg-type]
        raw_resp = sock.raw_response()
        head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        head_lines = head.decode("utf-8").split("\r\n")
        status = int(head_lines[0].split(" ")[1])
        resp_headers = {}
        for line in head_lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip()] = v.strip()
        ctype = resp_headers.get("Content-Type", "")
        parsed = json.loads(resp_body.decode("utf-8")) if "application/json" in ctype else resp_body.decode("utf-8")
        return status, parsed, resp_headers

    def test_static_and_actions_manifest(self) -> None:
        status, html, _ = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("GeckoPay", html)

        status, manifest, headers = self._req("/actions.json")
        self.assertEqual(status, 200)
        self.assertIn("rules", manifest)
        self.assertIn("X-Action-Version", headers)

        status, qr_svg, qr_headers = self._req("/api/qr?data=solana%3A9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", qr_headers.get("Content-Type", ""))
        self.assertIn("<svg", qr_svg)

        status, qr_err, _ = self._req("/api/qr")
        self.assertEqual(status, 400)
        self.assertIn("error", qr_err)

    def test_quote_and_actions_end_to_end(self) -> None:
        status, health, _ = self._req("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["solana_cluster"], "devnet")

        # Quote HKD -> SOL
        status, qres, _ = self._req(f"/api/quote?fiat=HKD&amount=156&mint={SOL_MINT}")
        self.assertEqual(status, 200)
        self.assertAlmostEqual(qres["quote"]["usd_amount"], 20.0, places=2)
        self.assertAlmostEqual(qres["quote"]["token_amount"], 20.0 / 150.0, places=4)
        self.assertEqual(qres["safety"]["verdict"], "clear")

        # Create invoice
        status, created, _ = self._req(
            "/api/invoices",
            method="POST",
            body={
                "merchant_wallet": "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
                "fiat_currency": "HKD",
                "fiat_amount": 156,
                "label": "Logo Design",
            },
        )
        self.assertEqual(status, 201)
        inv_id = created["invoice"]["id"]

        # Solana Actions GET & POST
        status, act_get, headers = self._req(f"/api/actions/pay?invoice={inv_id}")
        self.assertEqual(status, 200)
        self.assertEqual(act_get["type"], "action")
        self.assertIn("X-Action-Version", headers)

        status, act_post, _ = self._req(
            f"/api/actions/pay?invoice={inv_id}",
            method="POST",
            body={"account": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(len(base64.b64decode(act_post["transaction"])) > 65)

        # Verify invoice payment
        status, ver, _ = self._req(
            f"/api/invoices/{inv_id}/verify",
            method="POST",
            body={
                "tx_signature": "5GoodTestSignature1111111111111111111111111111111111111111",
                "token_symbol": "SOL",
                "token_mint": SOL_MINT,
                "token_amount": 0.1333,
                "usd_amount": 20.0,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(ver["verified"])
        self.assertEqual(ver["invoice"]["status"], "paid")

    def test_wallet_scan_and_spl_action(self) -> None:
        status, scan, _ = self._req(
            "/api/wallet-scan?address=9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g&fiat=HKD&amount=156&network=mainnet"
        )
        self.assertEqual(status, 200)
        self.assertEqual(scan["recommended"]["symbol"], "USDC")
        self.assertGreater(scan["total_usd_value"], 300.0)

        status, created, _ = self._req(
            "/api/invoices",
            method="POST",
            body={
                "merchant_wallet": "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
                "fiat_currency": "USD",
                "fiat_amount": 10,
                "label": "SPL Test",
            },
        )
        inv_id = created["invoice"]["id"]
        status, spl_act, _ = self._req(
            f"/api/actions/pay?invoice={inv_id}&mint={USDC_MINT}",
            method="POST",
            body={"account": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(spl_act["mint"], USDC_MINT)
        self.assertTrue(len(base64.b64decode(spl_act["transaction"])) > 65)

    def test_split_bill_and_multi_token_plan(self) -> None:
        # 1. Split $100.00 across 3 friends -> exact sum 33.34 + 33.33 + 33.33
        status, created, _ = self._req(
            "/api/invoices",
            method="POST",
            body={
                "merchant_wallet": "9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g",
                "fiat_currency": "USD",
                "fiat_amount": 100.00,
                "label": "Team Dinner",
                "split_count": 3,
            },
        )
        self.assertEqual(status, 201)
        shares = created["invoices"]
        self.assertEqual(len(shares), 3)
        self.assertAlmostEqual(sum(s["fiat_amount"] for s in shares), 100.00, places=2)
        group_id = created["group"]["group_id"]

        # Pay Friend 1 and check group progress updates to 1/3
        status, ver, _ = self._req(
            f"/api/invoices/{shares[0]['id']}/verify",
            method="POST",
            body={
                "tx_signature": "5SplitBillGoodSig111111111111111111111111111111111111111111",
                "token_symbol": "SOL",
                "token_mint": SOL_MINT,
                "token_amount": 0.22,
                "usd_amount": 33.34,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(ver["verified"])

        status, grp_res, _ = self._req(f"/api/groups/{group_id}")
        self.assertEqual(status, 200)
        self.assertEqual(grp_res["group"]["paid_shares"], 1)
        self.assertEqual(grp_res["group"]["total_shares"], 3)

        # 2. Multi-token coverage plan: wallet has 2.5 SOL (HK$2,925) + 35 USDC (HK$273) = HK$3,198
        # Bill of HK$3,000 exceeds any single token, so multi_token_plan combines both to cover 100%
        status, scan, _ = self._req(
            "/api/wallet-scan?address=9B5XszUGdMaxCZ7uSQhPzdks5ZQSmWxrmzCSvtJ6Ns6g&fiat=HKD&amount=3000&network=mainnet"
        )
        self.assertEqual(status, 200)
        self.assertIsNone(scan["recommended"])
        self.assertTrue(scan["multi_token_plan"]["possible"])
        self.assertEqual(len(scan["multi_token_plan"]["legs"]), 2)
        self.assertIn("weighted_friction_bps", scan["multi_token_plan"])
        self.assertIn("est_friction_bps", scan["holdings"][0])

        status, qres, _ = self._req(f"/api/quote?fiat=HKD&amount=300&mint={SOL_MINT}")
        self.assertEqual(status, 200)
        self.assertIn("fx_risk_model", qres["quote"])
        self.assertGreaterEqual(qres["quote"]["fx_risk_model"]["var99_2m_cushion_bps"], 0.0)

        # 3. Instant Demo Pay settles Friend 2 without requiring Phantom Devnet SOL
        status, demo_res, _ = self._req(
            f"/api/invoices/{shares[1]['id']}/demo-pay",
            method="POST",
            body={"token_symbol": "USDC", "token_amount": 12.82, "usd_amount": 12.82},
        )
        self.assertEqual(status, 200)
        self.assertTrue(demo_res["simulated"])
        self.assertEqual(demo_res["invoice"]["status"], "paid")
        self.assertTrue(demo_res["invoice"]["tx_signature"].startswith("DEMO-SIM-"))


if __name__ == "__main__":
    unittest.main()
