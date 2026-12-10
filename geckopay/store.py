"""SQLite storage for GeckoPay merchant invoices and verified payment receipts."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class InvoiceStore:
    """Thread-safe SQLite store for payment requests and verified receipts."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS invoices (
                    id TEXT PRIMARY KEY,
                    merchant_wallet TEXT NOT NULL,
                    fiat_currency TEXT NOT NULL,
                    fiat_amount REAL NOT NULL,
                    label TEXT NOT NULL,
                    memo TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    paid_at TEXT,
                    tx_signature TEXT,
                    payer_wallet TEXT,
                    paid_token_symbol TEXT,
                    paid_token_mint TEXT,
                    paid_token_amount REAL,
                    paid_usd_amount REAL,
                    group_id TEXT,
                    split_index INTEGER NOT NULL DEFAULT 1,
                    split_total INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            # Safe additive migration for existing SQLite databases
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(invoices)").fetchall()
            }
            if "group_id" not in existing_cols:
                conn.execute("ALTER TABLE invoices ADD COLUMN group_id TEXT")
            if "split_index" not in existing_cols:
                conn.execute("ALTER TABLE invoices ADD COLUMN split_index INTEGER NOT NULL DEFAULT 1")
            if "split_total" not in existing_cols:
                conn.execute("ALTER TABLE invoices ADD COLUMN split_total INTEGER NOT NULL DEFAULT 1")
            conn.commit()

    def create_invoice(
        self,
        merchant_wallet: str,
        fiat_currency: str,
        fiat_amount: float,
        label: str,
        memo: str = "",
        group_id: str | None = None,
        split_index: int = 1,
        split_total: int = 1,
    ) -> dict[str, Any]:
        invoice_id = uuid.uuid4().hex[:10]
        clean_memo = memo.strip() or f"GeckoPay-{invoice_id}"
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO invoices (
                    id, merchant_wallet, fiat_currency, fiat_amount, label, memo, status, created_at,
                    group_id, split_index, split_total
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    merchant_wallet.strip(),
                    fiat_currency.upper(),
                    round(float(fiat_amount), 2),
                    label.strip() or "Payment Request",
                    clean_memo,
                    now,
                    group_id,
                    split_index,
                    split_total,
                ),
            )
            conn.commit()
        return self.get_invoice(invoice_id)  # type: ignore[return-value]

    def create_split_invoices(
        self,
        merchant_wallet: str,
        fiat_currency: str,
        total_fiat_amount: float,
        label: str,
        split_count: int,
        memo: str = "",
    ) -> tuple[str, list[dict[str, Any]]]:
        """Split a total bill cleanly across 2..10 friends so shares sum exactly to total."""
        total_cents = int(round(float(total_fiat_amount) * 100))
        base_cents, rem_cents = divmod(total_cents, split_count)
        group_id = f"grp-{uuid.uuid4().hex[:8]}"
        base_label = label.strip() or "Shared Bill"
        created: list[dict[str, Any]] = []
        for idx in range(1, split_count + 1):
            share_cents = base_cents + (1 if idx <= rem_cents else 0)
            share_memo = (
                f"{memo.strip()}-{idx}of{split_count}"
                if memo.strip()
                else f"GeckoPay-{group_id}-{idx}of{split_count}"
            )
            inv = self.create_invoice(
                merchant_wallet=merchant_wallet,
                fiat_currency=fiat_currency,
                fiat_amount=share_cents / 100.0,
                label=f"{base_label} (Friend {idx}/{split_count})",
                memo=share_memo,
                group_id=group_id,
                split_index=idx,
                split_total=split_count,
            )
            created.append(inv)
        return group_id, created

    def get_group_summary(self, group_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM invoices WHERE group_id = ? ORDER BY split_index ASC",
                (group_id,),
            ).fetchall()
        if not rows:
            return None
        shares = [dict(r) for r in rows]
        total_amt = round(sum(float(s["fiat_amount"]) for s in shares), 2)
        paid_shares = [s for s in shares if s["status"] == "paid"]
        paid_amt = round(sum(float(s["fiat_amount"]) for s in paid_shares), 2)
        return {
            "group_id": group_id,
            "fiat_currency": shares[0]["fiat_currency"],
            "total_shares": len(shares),
            "paid_shares": len(paid_shares),
            "total_fiat_amount": total_amt,
            "paid_fiat_amount": paid_amt,
            "shares": [
                {
                    "id": s["id"],
                    "split_index": s["split_index"],
                    "label": s["label"],
                    "fiat_amount": s["fiat_amount"],
                    "status": s["status"],
                }
                for s in shares
            ],
        }

    def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM invoices WHERE id = ?", (invoice_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_invoices(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM invoices ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_paid(
        self,
        invoice_id: str,
        tx_signature: str,
        payer_wallet: str,
        paid_token_symbol: str,
        paid_token_mint: str,
        paid_token_amount: float,
        paid_usd_amount: float,
    ) -> dict[str, Any] | None:
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE invoices
                SET status = 'paid',
                    paid_at = ?,
                    tx_signature = ?,
                    payer_wallet = ?,
                    paid_token_symbol = ?,
                    paid_token_mint = ?,
                    paid_token_amount = ?,
                    paid_usd_amount = ?
                WHERE id = ?
                """,
                (
                    now,
                    tx_signature.strip(),
                    payer_wallet.strip(),
                    paid_token_symbol,
                    paid_token_mint,
                    paid_token_amount,
                    paid_usd_amount,
                    invoice_id,
                ),
            )
            conn.commit()
        return self.get_invoice(invoice_id)
