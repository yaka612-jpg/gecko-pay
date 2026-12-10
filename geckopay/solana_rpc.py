"""Pure-Python Solana Base58 codec, Transaction builder (for Actions/Blinks), and JSON-RPC client."""

from __future__ import annotations

import base64
import json
import struct
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SYSTEM_PROGRAM_ID = "11111111111111111111111111111111"
MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {ch: idx for idx, ch in enumerate(_B58_ALPHABET)}


class SolanaRPCError(RuntimeError):
    """Raised when a Solana JSON-RPC call fails."""


def b58decode(text: str) -> bytes:
    """Decode a Base58 string to bytes."""
    if not text:
        return b""
    num = 0
    for ch in text:
        if ch not in _B58_INDEX:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + _B58_INDEX[ch]
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    leading_zeros = len(text) - len(text.lstrip("1"))
    return (b"\x00" * leading_zeros) + raw


def b58encode(data: bytes) -> str:
    """Encode bytes to a Base58 string."""
    if not data:
        return ""
    num = int.from_bytes(data, "big")
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(_B58_ALPHABET[rem])
    leading_zeros = len(data) - len(data.lstrip(b"\x00"))
    return ("1" * leading_zeros) + "".join(reversed(chars))


def is_valid_solana_address(address: str) -> bool:
    """Return True if address decodes cleanly to a 32-byte Solana public key."""
    try:
        return len(b58decode(address.strip())) == 32
    except ValueError:
        return False


def encode_compact_u16(value: int) -> bytes:
    """Encode an integer in Solana compact-u16 wire format."""
    if value < 0 or value > 0xFFFF:
        raise ValueError("compact-u16 out of range")
    out = bytearray()
    rem = value
    while True:
        elem = rem & 0x7F
        rem >>= 7
        if rem == 0:
            out.append(elem)
            break
        out.append(elem | 0x80)
    return bytes(out)


def build_unsigned_sol_transfer_tx(
    payer_pubkey: str,
    recipient_pubkey: str,
    lamports: int,
    recent_blockhash: str,
    memo: str = "",
) -> str:
    """Build a base64-encoded unsigned legacy Solana transaction (SystemProgram.transfer + Memo).

    Used by the Solana Actions (/api/actions/pay) endpoint so Blink-compatible wallets
    can simulate, sign, and submit payments without server custody of keys.
    """
    if lamports <= 0:
        raise ValueError("lamports must be positive")
    payer_bytes = b58decode(payer_pubkey.strip())
    recipient_bytes = b58decode(recipient_pubkey.strip())
    blockhash_bytes = b58decode(recent_blockhash.strip())
    if len(payer_bytes) != 32 or len(recipient_bytes) != 32 or len(blockhash_bytes) != 32:
        raise ValueError("Public keys and blockhash must each decode to 32 bytes")

    system_bytes = b58decode(SYSTEM_PROGRAM_ID)
    memo_prog_bytes = b58decode(MEMO_PROGRAM_ID)

    same_account = payer_bytes == recipient_bytes
    if same_account:
        accounts = [payer_bytes, system_bytes, memo_prog_bytes]
        payer_idx, recipient_idx, sys_idx, memo_idx = 0, 0, 1, 2
    else:
        accounts = [payer_bytes, recipient_bytes, system_bytes, memo_prog_bytes]
        payer_idx, recipient_idx, sys_idx, memo_idx = 0, 1, 2, 3

    # Build instructions
    transfer_data = struct.pack("<IQ", 2, lamports)
    ix_transfer = (
        bytes([sys_idx])
        + encode_compact_u16(2)
        + bytes([payer_idx, recipient_idx])
        + encode_compact_u16(len(transfer_data))
        + transfer_data
    )

    instructions = [ix_transfer]
    if memo:
        memo_bytes = memo.encode("utf-8")[:256]
        ix_memo = (
            bytes([memo_idx])
            + encode_compact_u16(1)
            + bytes([payer_idx])
            + encode_compact_u16(len(memo_bytes))
            + memo_bytes
        )
        instructions.append(ix_memo)

    # Message header: 1 required signer, 0 readonly signed, 2 readonly unsigned (System + Memo)
    header = bytes([1, 0, 2])
    message = (
        header
        + encode_compact_u16(len(accounts))
        + b"".join(accounts)
        + blockhash_bytes
        + encode_compact_u16(len(instructions))
        + b"".join(instructions)
    )

    # Unsigned transaction: 1 empty 64-byte signature slot + message
    raw_tx = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(raw_tx).decode("ascii")


class SolanaRPCClient:
    """Minimal JSON-RPC 2.0 client for Solana Devnet / Mainnet."""

    def __init__(self, rpc_url: str, timeout_sec: float = 12.0) -> None:
        self.rpc_url = rpc_url
        self.timeout_sec = timeout_sec

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params or [],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "GeckoPay/0.1",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SolanaRPCError(f"Solana RPC error ({method}): {exc}") from exc

        if "error" in data and data["error"] is not None:
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise SolanaRPCError(f"Solana RPC {method} failed: {msg}")
        return data.get("result")

    def get_latest_blockhash(self) -> str:
        res = self.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        return str((res or {}).get("value", {}).get("blockhash", ""))

    def get_balance_sol(self, address: str) -> float:
        res = self.call("getBalance", [address, {"commitment": "confirmed"}])
        lamports = int((res or {}).get("value", 0))
        return lamports / 1_000_000_000

    def request_devnet_airdrop(self, address: str, sol_amount: float = 1.0) -> str:
        lamports = int(round(sol_amount * 1_000_000_000))
        sig = self.call("requestAirdrop", [address, lamports])
        return str(sig)

    def verify_sol_payment(
        self,
        signature: str,
        expected_recipient: str,
        min_lamports: int = 1,
    ) -> dict[str, Any]:
        """Verify an on-chain Solana transaction succeeded and paid expected_recipient."""
        tx = self.call(
            "getTransaction",
            [
                signature.strip(),
                {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 0},
            ],
        )
        if not tx:
            return {"verified": False, "reason": "Transaction not found yet on RPC (may still be confirming)."}

        meta = tx.get("meta") or {}
        if meta.get("err") is not None:
            return {"verified": False, "reason": f"Transaction failed on-chain: {meta['err']}"}

        message = (tx.get("transaction") or {}).get("message") or {}
        account_keys = message.get("accountKeys") or []
        key_list: list[str] = []
        for entry in account_keys:
            if isinstance(entry, dict):
                key_list.append(str(entry.get("pubkey", "")))
            else:
                key_list.append(str(entry))

        pre_balances = meta.get("preBalances") or []
        post_balances = meta.get("postBalances") or []

        recipient_delta = 0
        if expected_recipient in key_list:
            idx = key_list.index(expected_recipient)
            if idx < len(pre_balances) and idx < len(post_balances):
                recipient_delta = int(post_balances[idx]) - int(pre_balances[idx])

        # Also check parsed SystemProgram transfer instructions in case recipient == payer
        transferred_lamports = 0
        for ix in message.get("instructions") or []:
            parsed = ix.get("parsed") if isinstance(ix, dict) else None
            if isinstance(parsed, dict) and parsed.get("type") == "transfer":
                info = parsed.get("info") or {}
                if info.get("destination") == expected_recipient:
                    transferred_lamports += int(info.get("lamports") or 0)

        observed = max(recipient_delta, transferred_lamports)
        if observed < min_lamports:
            return {
                "verified": False,
                "reason": (
                    f"Recipient {expected_recipient} received {observed} lamports, "
                    f"expected at least {min_lamports}."
                ),
            }

        return {
            "verified": True,
            "signature": signature.strip(),
            "slot": tx.get("slot"),
            "block_time": tx.get("blockTime"),
            "lamports_received": observed,
            "payer": key_list[0] if key_list else "",
        }

    def verify_spl_payment(
        self,
        signature: str,
        expected_recipient: str,
        expected_mint: str,
        min_raw_amount: int = 1,
    ) -> dict[str, Any]:
        """Verify an on-chain SPL / Token-2022 transfer delivered tokens to expected_recipient."""
        tx = self.call(
            "getTransaction",
            [
                signature.strip(),
                {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 0},
            ],
        )
        if not tx:
            return {"verified": False, "reason": "Transaction not found yet on RPC (may still be confirming)."}

        meta = tx.get("meta") or {}
        if meta.get("err") is not None:
            return {"verified": False, "reason": f"Transaction failed on-chain: {meta['err']}"}

        pre_map: dict[int, int] = {}
        for item in meta.get("preTokenBalances") or []:
            if item.get("mint") == expected_mint and item.get("owner") == expected_recipient:
                amt = int((item.get("uiTokenAmount") or {}).get("amount") or 0)
                pre_map[int(item["accountIndex"])] = amt

        token_delta = 0
        for item in meta.get("postTokenBalances") or []:
            if item.get("mint") == expected_mint and item.get("owner") == expected_recipient:
                post_amt = int((item.get("uiTokenAmount") or {}).get("amount") or 0)
                pre_amt = pre_map.get(int(item["accountIndex"]), 0)
                token_delta += max(0, post_amt - pre_amt)

        if token_delta < min_raw_amount:
            return {
                "verified": False,
                "reason": (
                    f"Recipient {expected_recipient} received {token_delta} base units of "
                    f"{expected_mint}, expected at least {min_raw_amount}."
                ),
            }

        message = (tx.get("transaction") or {}).get("message") or {}
        account_keys = message.get("accountKeys") or []
        first_key = account_keys[0] if account_keys else ""
        payer = first_key.get("pubkey", "") if isinstance(first_key, dict) else str(first_key)

        return {
            "verified": True,
            "signature": signature.strip(),
            "slot": tx.get("slot"),
            "block_time": tx.get("blockTime"),
            "token_amount_received": token_delta,
            "payer": payer,
        }

    def inspect_mint_onchain(self, mint_address: str) -> dict[str, Any]:
        """Inspect a Solana mint account via getAccountInfo (detects Token-2022 & authorities)."""
        if mint_address == SOL_MINT:
            return {
                "mint": SOL_MINT,
                "onchain_rpc_verified": True,
                "token_program": "native-sol",
                "is_token_2022": False,
                "mint_authority": None,
                "freeze_authority": None,
                "decimals": 9,
                "extensions": [],
            }
        res = self.call("getAccountInfo", [mint_address, {"encoding": "jsonParsed"}])
        value = (res or {}).get("value")
        if not value:
            return {"mint": mint_address, "onchain_rpc_verified": False}

        owner = str(value.get("owner") or "")
        parsed = ((value.get("data") or {}).get("parsed") or {})
        info = parsed.get("info") or {}
        raw_exts = info.get("extensions") or []
        ext_names = [
            str(e.get("extension"))
            for e in raw_exts
            if isinstance(e, dict) and e.get("extension")
        ]
        return {
            "mint": mint_address,
            "onchain_rpc_verified": True,
            "token_program": "spl-token-2022" if owner == TOKEN_2022_PROGRAM_ID else "spl-token",
            "program_id": owner,
            "is_token_2022": owner == TOKEN_2022_PROGRAM_ID,
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "decimals": info.get("decimals"),
            "supply": info.get("supply"),
            "extensions": ext_names,
            "raw_extensions": raw_exts,
        }

    def find_token_account(self, owner_address: str, mint_address: str) -> dict[str, Any] | None:
        """Return the first token account {pubkey, program_id, amount_raw, decimals} for owner+mint."""
        res = self.call(
            "getTokenAccountsByOwner",
            [owner_address, {"mint": mint_address}, {"encoding": "jsonParsed"}],
        )
        items = (res or {}).get("value") or []
        if not items:
            return None
        best = max(
            items,
            key=lambda it: int(
                ((((it.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {})
                .get("tokenAmount", {})
                .get("amount", 0)
            ),
        )
        acct = best.get("account") or {}
        info = ((acct.get("data") or {}).get("parsed") or {}).get("info") or {}
        tok_amt = info.get("tokenAmount") or {}
        return {
            "pubkey": str(best.get("pubkey") or ""),
            "program_id": str(acct.get("owner") or TOKEN_PROGRAM_ID),
            "amount_raw": int(tok_amt.get("amount") or 0),
            "decimals": int(tok_amt.get("decimals") or 0),
        }

    def get_wallet_holdings(self, wallet_address: str) -> list[dict[str, Any]]:
        """Fetch non-zero SOL, SPL Token, and Token-2022 balances for any Solana wallet."""
        holdings: list[dict[str, Any]] = []
        sol_bal = self.get_balance_sol(wallet_address)
        holdings.append(
            {
                "mint": SOL_MINT,
                "ui_amount": sol_bal,
                "decimals": 9,
                "program": "native-sol",
            }
        )

        for prog_label, prog_id in (
            ("spl-token", TOKEN_PROGRAM_ID),
            ("spl-token-2022", TOKEN_2022_PROGRAM_ID),
        ):
            res = self.call(
                "getTokenAccountsByOwner",
                [wallet_address, {"programId": prog_id}, {"encoding": "jsonParsed"}],
            )
            by_mint: dict[str, dict[str, Any]] = {}
            for item in (res or {}).get("value") or []:
                info = ((((item.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {})
                mint = str(info.get("mint") or "")
                tok_amt = info.get("tokenAmount") or {}
                ui_amt = float(tok_amt.get("uiAmount") or 0.0)
                decimals = int(tok_amt.get("decimals") or 0)
                if not mint or ui_amt <= 0:
                    continue
                if mint in by_mint:
                    by_mint[mint]["ui_amount"] += ui_amt
                else:
                    by_mint[mint] = {
                        "mint": mint,
                        "ui_amount": ui_amt,
                        "decimals": decimals,
                        "program": prog_label,
                    }
            holdings.extend(by_mint.values())

        return holdings


def build_unsigned_spl_transfer_tx(
    payer_pubkey: str,
    payer_token_account: str,
    recipient_token_account: str,
    mint_pubkey: str,
    amount_raw: int,
    decimals: int,
    recent_blockhash: str,
    token_program_id: str = TOKEN_PROGRAM_ID,
    memo: str = "",
) -> str:
    """Build a base64-encoded unsigned SPL / Token-2022 TransferChecked + Memo transaction."""
    if amount_raw <= 0:
        raise ValueError("amount_raw must be positive")
    payer_b = b58decode(payer_pubkey.strip())
    src_b = b58decode(payer_token_account.strip())
    dst_b = b58decode(recipient_token_account.strip())
    mint_b = b58decode(mint_pubkey.strip())
    prog_b = b58decode(token_program_id.strip())
    memo_prog_b = b58decode(MEMO_PROGRAM_ID)
    bh_b = b58decode(recent_blockhash.strip())
    for b in (payer_b, src_b, dst_b, mint_b, prog_b, memo_prog_b, bh_b):
        if len(b) != 32:
            raise ValueError("All Solana pubkeys and blockhash must decode to 32 bytes")

    same_ta = src_b == dst_b
    if same_ta:
        accounts = [payer_b, src_b, mint_b, prog_b, memo_prog_b]
        payer_i, src_i, dst_i, mint_i, prog_i, memo_i = 0, 1, 1, 2, 3, 4
    else:
        accounts = [payer_b, src_b, dst_b, mint_b, prog_b, memo_prog_b]
        payer_i, src_i, dst_i, mint_i, prog_i, memo_i = 0, 1, 2, 3, 4, 5

    # TransferChecked = instruction 12 + u64 amount + u8 decimals
    data = struct.pack("<BQB", 12, amount_raw, decimals)
    ix_transfer = (
        bytes([prog_i])
        + encode_compact_u16(4)
        + bytes([src_i, mint_i, dst_i, payer_i])
        + encode_compact_u16(len(data))
        + data
    )
    instructions = [ix_transfer]
    if memo:
        memo_bytes = memo.encode("utf-8")[:256]
        ix_memo = (
            bytes([memo_i])
            + encode_compact_u16(1)
            + bytes([payer_i])
            + encode_compact_u16(len(memo_bytes))
            + memo_bytes
        )
        instructions.append(ix_memo)

    # 1 required signer, 0 readonly signed, 3 readonly unsigned (mint, token_program, memo_program)
    header = bytes([1, 0, 3])
    message = (
        header
        + encode_compact_u16(len(accounts))
        + b"".join(accounts)
        + bh_b
        + encode_compact_u16(len(instructions))
        + b"".join(instructions)
    )
    raw_tx = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(raw_tx).decode("ascii")


def get_jupiter_quote(
    input_mint: str,
    output_mint: str,
    amount_raw: int,
    slippage_bps: int = 50,
    timeout_sec: float = 8.0,
) -> dict[str, Any] | None:
    """Fetch a live swap route & price impact preview from Jupiter's public quote API."""
    if input_mint == output_mint or amount_raw <= 0:
        return None
    qs = urllib.parse.urlencode(
        {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount_raw),
            "slippageBps": str(slippage_bps),
        }
    )
    url = f"https://lite-api.jup.ag/swap/v1/quote?{qs}"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "GeckoPay/0.1"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError):
        return None

    routes: list[str] = []
    for leg in data.get("routePlan") or []:
        label = ((leg.get("swapInfo") or {}).get("label") or "").strip()
        if label and label not in routes:
            routes.append(label)

    try:
        out_raw = int(data.get("outAmount") or 0)
        impact_pct = float(data.get("priceImpactPct") or 0.0) * 100.0
    except (TypeError, ValueError):
        return None

    return {
        "input_mint": input_mint,
        "output_mint": output_mint,
        "in_amount_raw": amount_raw,
        "out_amount_raw": out_raw,
        "price_impact_pct": round(impact_pct, 4),
        "route_labels": routes,
        "slippage_bps": slippage_bps,
    }
