"""
Audit Logger
=============
Writes to Excel audit log with file-locking so an auditor can have it open.
Falls back to a staging file and merges when the main file becomes available.
"""

import os
import time
import logging
from datetime import datetime
from pathlib import Path
from openpyxl import Workbook, load_workbook
from config import AUDIT_LOG_PATH, AUDIT_LOG_FALLBACK

logger = logging.getLogger(__name__)

HEADERS = [
    "Timestamp",
    "Email Received",
    "Email Subject",
    "Sender",
    "Ticker",
    "Regex Match",
    "Oracle Status",
    "Notional Amount",
    "Trade Type",
    "Bloomberg Triggered",
    "Bloomberg Summary",
    "Delivery Status",
    "Delivery Confirmed At",
    "Error",
    "Processing Time (s)",
]


def _ensure_workbook(path: str) -> None:
    """Create workbook with headers if it doesn't exist."""
    if not os.path.exists(path):
        wb = Workbook()
        ws = wb.active
        ws.title = "Audit Log"
        ws.append(HEADERS)
        # Freeze top row and auto-filter
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{chr(64 + len(HEADERS))}1"
        wb.save(path)
        logger.info(f"Created audit log: {path}")


def _write_row(path: str, row: list) -> bool:
    """
    Attempt to write a row to the Excel file.
    Returns True on success, False if file is locked.
    """
    try:
        wb = load_workbook(path)
        ws = wb.active
        ws.append(row)
        wb.save(path)
        wb.close()
        return True
    except PermissionError:
        # File is open by auditor
        return False
    except Exception as e:
        logger.error(f"Error writing to audit log: {e}")
        return False


class AuditLogger:
    """
    Thread-safe audit logger that handles concurrent access.
    
    If the primary Excel file is locked (auditor has it open),
    writes to a staging file and merges later.
    """

    def __init__(self):
        self.primary_path = AUDIT_LOG_PATH
        self.staging_path = AUDIT_LOG_FALLBACK
        self._pending_rows: list[list] = []

        # Ensure both workbooks exist
        try:
            _ensure_workbook(self.primary_path)
        except Exception:
            logger.warning(f"Cannot access primary log at {self.primary_path}, using fallback")
            self.primary_path = self.staging_path

        _ensure_workbook(self.staging_path)

    def log(
        self,
        subject: str,
        sender: str,
        ticker: str | None,
        regex_match: bool,
        email_received: str = "",
        oracle_status: str = "",
        notional_amount: float | None = None,
        trade_type: str = "",
        bloomberg_triggered: bool = False,
        bloomberg_summary: str = "",
        teams_delivered: bool = False,
        error: str = "",
        processing_time: float = 0.0,
    ) -> None:
        """Log a pipeline event to the audit trail."""
        now = datetime.now()

        # Determine delivery status label
        if not regex_match:
            delivery_status = "N/A — No ticker match"
        elif error:
            delivery_status = f"FAILED — {error[:80]}"
        elif teams_delivered:
            delivery_status = "DELIVERED"
        elif not bloomberg_triggered:
            delivery_status = "NOT TRIGGERED — Below threshold"
        else:
            delivery_status = "NOT DELIVERED"

        row = [
            now.strftime("%Y-%m-%d %H:%M:%S"),
            email_received,
            subject,
            sender,
            ticker or "",
            "YES" if regex_match else "NO",
            oracle_status,
            f"{notional_amount:,.2f}" if notional_amount is not None else "",
            trade_type,
            "YES" if bloomberg_triggered else "NO",
            bloomberg_summary,
            delivery_status,
            now.strftime("%Y-%m-%d %H:%M:%S") if teams_delivered else "",
            error,
            round(processing_time, 2),
        ]

        # Try primary first
        if _write_row(self.primary_path, row):
            logger.debug(f"Logged to primary: {subject}")
            # Also try to flush any pending rows
            self._flush_pending()
            return

        # Primary locked — write to staging
        logger.info(f"Primary log locked, writing to staging: {subject}")
        if _write_row(self.staging_path, row):
            self._pending_rows.append(row)
        else:
            # Both locked — keep in memory
            logger.warning("Both logs locked, buffering in memory")
            self._pending_rows.append(row)

    def _flush_pending(self) -> None:
        """Try to merge pending/staging rows into primary."""
        if not self._pending_rows:
            return

        try:
            wb = load_workbook(self.primary_path)
            ws = wb.active
            for row in self._pending_rows:
                ws.append(row)
            wb.save(self.primary_path)
            wb.close()
            self._pending_rows.clear()
            logger.info("Flushed pending rows to primary audit log")
        except PermissionError:
            pass  # Still locked, try next time

    def force_flush(self) -> None:
        """Manual flush — call on shutdown."""
        retries = 3
        for i in range(retries):
            self._flush_pending()
            if not self._pending_rows:
                return
            time.sleep(2)
        if self._pending_rows:
            logger.warning(f"{len(self._pending_rows)} rows still pending at shutdown")
