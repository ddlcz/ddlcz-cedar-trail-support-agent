"""Persistent SQLite store seeded with strictly synthetic Cedar Trail Outfitters data."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SEED_ORDERS: tuple[tuple[Any, ...], ...] = (
    (
        "ORD-1001",
        "Jordan",
        "Ridgewalk Waterproof Hiking Boots (Size 10)",
        1,
        145.00,
        "delivered",
        "2026-12-05",
        "TrailPost Express",
        "TPX-90001122",
        12,
        0.00,
    ),
    (
        "ORD-1002",
        "Taylor",
        "AlpineGlow Rechargeable Headlamp",
        1,
        34.50,
        "delivered",
        "2026-12-12",
        "TrailPost Express",
        "TPX-90004455",
        5,
        0.00,
    ),
    (
        "ORD-1003",
        "Morgan",
        "Pinecrest 28L Daypack",
        1,
        89.00,
        "pending",
        "2026-12-22",
        None,
        None,
        None,
        0.00,
    ),
    (
        "ORD-1004",
        "Casey",
        "Summit Insulated Steel Bottle (32 oz)",
        2,
        56.00,
        "delivered",
        "2026-10-10",
        "Canyon Freight",
        "CNF-77880011",
        68,
        0.00,
    ),
    (
        "ORD-1005",
        "Riley",
        "Granite Merino Hiking Socks (2-Pack)",
        1,
        28.00,
        "shipped",
        "2026-12-20",
        "TrailPost Express",
        "TPX-90008899",
        None,
        0.00,
    ),
)

SEED_POLICIES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "POL-RET-01",
        "returns",
        "30-Day Standard Return Policy",
        "Unused items may be returned within 30 calendar days of delivery for a full refund.",
        (
            "Cedar Trail Outfitters accepts returns of unused, unwashed gear with original tags "
            "within 30 calendar days of the delivery date. Prepaid return shipping labels are "
            "provided at no charge for damaged or wrong items; a $7.00 return shipping fee is "
            "deducted for changed-mind returns."
        ),
    ),
    (
        "POL-REF-01",
        "refunds",
        "Refund Processing & Approval Thresholds",
        "Approved refunds return to the original payment method within 3 to 5 business days.",
        (
            "Partial or full refunds are issued to the original payment method and typically "
            "appear within 3 to 5 business days. Refunds of $50.00 USD or less for eligible "
            "orders can be processed immediately after verification; refunds strictly over "
            "$50.00 USD require explicit human confirmation before execution."
        ),
    ),
    (
        "POL-CAN-01",
        "cancellations",
        "Order Cancellation Policy",
        "Orders may only be cancelled while in pending status before carrier handoff.",
        (
            "Pending orders that have not yet shipped can be cancelled with explicit customer "
            "confirmation, releasing the authorization hold automatically. Once an order enters "
            "shipped or delivered status, it cannot be cancelled and must follow the return flow."
        ),
    ),
    (
        "POL-WAR-01",
        "warranty",
        "1-Year Limited Manufacturing Warranty",
        "Manufacturing defects in materials or stitching are covered for 1 year from purchase.",
        (
            "If gear develops a manufacturing defect after the 30-day return window and within "
            "1 year of purchase, open a warranty escalation ticket for repair or replacement "
            "review. Normal trail wear and accidental punctures are excluded."
        ),
    ),
    (
        "POL-SHP-01",
        "shipping",
        "Shipping Methods & Delivery Estimates",
        "Standard shipping takes 4-6 business days; expedited shipping takes 2 business days.",
        (
            "Orders placed before 2:00 PM local warehouse time ship the next business day. "
            "Tracking numbers become active once the carrier scans the parcel. Contact support "
            "if a package shows no scan updates for more than 5 business days."
        ),
    ),
)

_SLA_HOURS_BY_PRIORITY = {"low": 72, "medium": 24, "high": 4}


class SupportStore:
    """SQLite-backed repository for synthetic orders, policies, refunds, and tickets."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._is_memory = str(db_path) == ":memory:"
        self._lock = threading.Lock()
        self._shared_conn: sqlite3.Connection | None = None
        if not self._is_memory:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self._shared_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._shared_conn.row_factory = sqlite3.Row
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._shared_conn is not None:
            with self._lock:
                yield self._shared_conn
                self._shared_conn.commit()
            return
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_first_name TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    total_usd REAL NOT NULL,
                    status TEXT NOT NULL,
                    order_date TEXT NOT NULL,
                    carrier TEXT,
                    tracking_number TEXT,
                    days_since_delivery INTEGER,
                    refunded_amount_usd REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS policies (
                    policy_id TEXT PRIMARY KEY,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS refunds (
                    refund_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS escalation_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    order_id TEXT,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    sla_hours INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.executemany(
                """
                INSERT OR IGNORE INTO orders (
                    order_id, customer_first_name, item_name, quantity, total_usd,
                    status, order_date, carrier, tracking_number, days_since_delivery,
                    refunded_amount_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                SEED_ORDERS,
            )
            conn.executemany(
                """
                INSERT OR IGNORE INTO policies (
                    policy_id, topic, title, summary, details
                ) VALUES (?, ?, ?, ?, ?)
                """,
                SEED_POLICIES,
            )

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        """Fetches a single order record by exact ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id.upper(),)
            ).fetchone()
        return dict(row) if row is not None else None

    def search_policies(self, query: str, topic: str | None = None) -> list[dict[str, Any]]:
        """Ranks policy records by keyword overlap with an optional topic filter."""
        with self._connect() as conn:
            if topic:
                rows = conn.execute("SELECT * FROM policies WHERE topic = ?", (topic,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM policies").fetchall()

        tokens = {
            token.strip(".,?!'\"()").lower()
            for token in query.split()
            if len(token.strip(".,?!'\"()")) >= 2
        }
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            record = dict(row)
            haystack = (
                f"{record['topic']} {record['title']} {record['summary']} {record['details']}"
            ).lower()
            score = sum(1 for token in tokens if token in haystack)
            if topic and score == 0:
                score = 1
            if score > 0:
                scored.append((score, record))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["policy_id"]))
        return [record for _, record in scored]

    def record_refund(self, order_id: str, amount_usd: float, reason: str) -> dict[str, Any]:
        """Atomically validates balance and records a refund against an order."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if row is None:
                raise KeyError(order_id)
            status = str(row["status"])
            if status in {"cancelled", "refunded"}:
                raise ValueError(f"already_{status}")
            total_usd = float(row["total_usd"])
            already_refunded = float(row["refunded_amount_usd"])
            remaining = round(total_usd - already_refunded, 2)
            if round(amount_usd, 2) > remaining:
                raise OverflowError(f"{remaining:.2f}")

            new_refunded = round(already_refunded + amount_usd, 2)
            new_remaining = round(total_usd - new_refunded, 2)
            new_status = "refunded" if new_remaining == 0.0 else status
            refund_id = f"REF-{uuid.uuid4().hex[:8].upper()}"

            conn.execute(
                """
                INSERT INTO refunds (refund_id, order_id, amount_usd, reason, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (refund_id, order_id, round(amount_usd, 2), reason, now),
            )
            conn.execute(
                "UPDATE orders SET refunded_amount_usd = ?, status = ? WHERE order_id = ?",
                (new_refunded, new_status, order_id),
            )
            return {
                "refund_id": refund_id,
                "order_id": order_id,
                "refunded_amount_usd": round(amount_usd, 2),
                "remaining_balance_usd": new_remaining,
                "order_status": new_status,
                "estimated_arrival_business_days": 5,
            }

    def cancel_order(self, order_id: str) -> dict[str, Any]:
        """Cancels a pending order atomically."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if row is None:
                raise KeyError(order_id)
            previous_status = str(row["status"])
            if previous_status != "pending":
                raise ValueError(previous_status)
            total_usd = float(row["total_usd"])
            conn.execute(
                "UPDATE orders SET status = 'cancelled' WHERE order_id = ?",
                (order_id,),
            )
            return {
                "order_id": order_id,
                "previous_status": previous_status,
                "new_status": "cancelled",
                "refund_initiated_usd": total_usd,
            }

    def create_ticket(
        self,
        *,
        order_id: str | None,
        category: str,
        priority: str,
        summary: str,
    ) -> dict[str, Any]:
        """Inserts a new escalation ticket and returns its metadata."""
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        sla_hours = _SLA_HOURS_BY_PRIORITY.get(priority, 24)
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO escalation_tickets (
                    ticket_id, order_id, category, priority, summary, sla_hours, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, order_id, category, priority, summary, sla_hours, now),
            )
        return {
            "ticket_id": ticket_id,
            "category": category,
            "priority": priority,
            "sla_hours": sla_hours,
        }
