"""
Intake Agent
=============
Monitors Outlook subfolder for new emails.
Extracts tickers via regex from subject lines.
Logs every email to audit trail.
Queues matched emails for downstream processing.
"""

import re
import logging
import pythoncom
import win32com.client
from datetime import datetime
from dataclasses import dataclass, field
from config import OUTLOOK_SUBFOLDER, SUBJECT_PATTERN

logger = logging.getLogger(__name__)


@dataclass
class EmailRecord:
    """Standardized email record passed through the pipeline."""
    subject: str
    sender: str
    body: str
    received_time: datetime
    ticker: str | None = None
    regex_matched: bool = False
    entry_id: str = ""
    metadata: dict = field(default_factory=dict)


class IntakeAgent:
    """
    Agent 1: Email intake and parsing.
    
    Connects to local Outlook via COM, monitors a subfolder,
    and extracts ticker symbols from subject lines.
    """

    def __init__(self):
        self.pattern = re.compile(SUBJECT_PATTERN)
        self.subfolder_path = OUTLOOK_SUBFOLDER
        self._seen_ids: set[str] = set()
        self._outlook = None
        self._folder = None

    def connect(self) -> None:
        """Initialize COM and connect to Outlook subfolder."""
        pythoncom.CoInitialize()
        self._outlook = win32com.client.Dispatch("Outlook.Application")
        namespace = self._outlook.GetNamespace("MAPI")

        # Navigate to subfolder
        # e.g., "Inbox\\TradeAlerts" -> Inbox > TradeAlerts
        folder = namespace.GetDefaultFolder(6)  # 6 = Inbox
        parts = self.subfolder_path.split("\\")
        for part in parts[1:]:  # Skip "Inbox" since we already have it
            folder = folder.Folders[part]

        self._folder = folder
        logger.info(f"Connected to Outlook folder: {self.subfolder_path}")

        # Seed seen IDs with existing emails to avoid processing old ones on startup
        for i in range(min(self._folder.Items.Count, 50)):
            item = self._folder.Items[i + 1]
            self._seen_ids.add(item.EntryID)
        logger.info(f"Seeded {len(self._seen_ids)} existing email IDs")

    def poll(self) -> list[EmailRecord]:
        """
        Check for new emails since last poll.
        Returns list of EmailRecords (both matched and unmatched for audit).
        """
        if not self._folder:
            raise RuntimeError("IntakeAgent not connected. Call connect() first.")

        new_records = []
        items = self._folder.Items
        items.Sort("[ReceivedTime]", True)  # Newest first

        for i in range(items.Count):
            item = items[i + 1]
            entry_id = item.EntryID

            if entry_id in self._seen_ids:
                continue

            self._seen_ids.add(entry_id)

            record = EmailRecord(
                subject=item.Subject or "",
                sender=self._get_sender(item),
                body=item.Body or "",
                received_time=datetime.fromtimestamp(item.ReceivedTime.timestamp()),
                entry_id=entry_id,
            )

            # Extract ticker
            record = self._extract_ticker(record)
            new_records.append(record)

            logger.info(
                f"New email: '{record.subject}' | "
                f"Ticker: {record.ticker or 'NONE'} | "
                f"Match: {record.regex_matched}"
            )

        return new_records

    def _extract_ticker(self, record: EmailRecord) -> EmailRecord:
        """Apply regex to extract ticker from subject."""
        match = self.pattern.search(record.subject)
        if match:
            record.ticker = match.group(1).upper()
            record.regex_matched = True
        else:
            record.regex_matched = False
            logger.debug(f"No ticker match in subject: '{record.subject}'")
        return record

    def _get_sender(self, item) -> str:
        """Extract sender email address."""
        try:
            if item.SenderEmailType == "EX":
                return item.Sender.GetExchangeUser().PrimarySmtpAddress
            return item.SenderEmailAddress
        except Exception:
            return str(item.SenderName)

    def disconnect(self) -> None:
        """Clean up COM."""
        self._outlook = None
        self._folder = None
        pythoncom.CoUninitialize()
        logger.info("IntakeAgent disconnected")
