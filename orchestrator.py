"""
Pipeline Controller
====================
Main controller that ties Intake, Data, and Delivery agents together.
Uses a threaded queue so email polling never blocks processing.

Usage:
    python orchestrator.py
    
    Ctrl+C to stop gracefully.
"""

import time
import logging
import signal
import sys
from queue import Queue, Empty
from threading import Thread, Event
from datetime import datetime

from config import POLL_INTERVAL_SECONDS, LOG_FILE, LOG_LEVEL
from audit_logger import AuditLogger
from agents.intake_agent import IntakeAgent
from agents.data_agent import DataAgent
from agents.delivery_agent import DeliveryAgent


# ─── Logging Setup ────────────────────────────────────────────────────────────

def setup_logging():
    """Configure logging to both file and console."""
    log_format = "%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s"

    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL),
        format=log_format,
        handlers=[
            logging.FileHandler(LOG_FILE),
            logging.StreamHandler(sys.stdout),
        ],
    )


# ─── Pipeline Controller ──────────────────────────────────────────────────────

class PipelineController:
    """
    Main pipeline controller.
    
    Architecture:
        [Outlook] → IntakeAgent → Queue → DataAgent → DeliveryAgent → [Teams]
                                    ↓
                              AuditLogger (every email logged)
    
    Threading model:
        Thread 1 (Poller):     IntakeAgent polls Outlook on interval
        Thread 2 (Processor):  Pulls from queue, runs Data + Delivery agents
        Main thread:           Manages lifecycle, handles shutdown
    """

    def __init__(self):
        self.intake = IntakeAgent()
        self.data = DataAgent()
        self.delivery = DeliveryAgent()
        self.audit = AuditLogger()

        self._queue: Queue = Queue()
        self._shutdown = Event()
        self._threads: list[Thread] = []

        # Stats
        self._stats = {
            "emails_seen": 0,
            "regex_matched": 0,
            "bloomberg_triggered": 0,
            "teams_delivered": 0,
            "errors": 0,
            "started_at": None,
        }

    def start(self) -> None:
        """Start the data pipeline."""
        logger = logging.getLogger(__name__)
        logger.info("=" * 60)
        logger.info("EMAIL DATA PIPELINE STARTING")
        logger.info("=" * 60)

        self._stats["started_at"] = datetime.now()

        # Connect agents
        try:
            self.intake.connect()
            logger.info("✓ IntakeAgent connected")
        except Exception as e:
            logger.critical(f"IntakeAgent failed to connect: {e}")
            raise

        try:
            self.data.connect()
            logger.info("✓ DataAgent connected")
        except Exception as e:
            logger.critical(f"DataAgent failed to connect: {e}")
            raise

        logger.info("✓ DeliveryAgent ready")
        logger.info("✓ AuditLogger ready")
        logger.info(f"Polling every {POLL_INTERVAL_SECONDS}s")
        logger.info("=" * 60)

        # Start worker threads
        poller = Thread(target=self._poll_loop, name="Poller", daemon=True)
        processor = Thread(target=self._process_loop, name="Processor", daemon=True)

        self._threads = [poller, processor]
        poller.start()
        processor.start()

        logger.info("Pipeline running. Press Ctrl+C to stop.")

    def _poll_loop(self) -> None:
        """Continuously poll Outlook for new emails."""
        logger = logging.getLogger("Poller")
        while not self._shutdown.is_set():
            try:
                new_emails = self.intake.poll()
                for record in new_emails:
                    self._stats["emails_seen"] += 1

                    # Log EVERY email to audit (matched or not)
                    if not record.regex_matched:
                        self.audit.log(
                            subject=record.subject,
                            sender=record.sender,
                            ticker=None,
                            regex_match=False,
                            email_received=record.received_time.strftime("%Y-%m-%d %H:%M:%S"),
                        )
                        continue

                    # Matched — queue for processing
                    self._stats["regex_matched"] += 1
                    self._queue.put(record)
                    logger.info(f"Queued: {record.ticker} ({self._queue.qsize()} in queue)")

            except Exception as e:
                logger.error(f"Poll error: {e}")
                self._stats["errors"] += 1

            self._shutdown.wait(POLL_INTERVAL_SECONDS)

    def _process_loop(self) -> None:
        """Process queued email records through Data and Delivery agents."""
        logger = logging.getLogger("Processor")
        while not self._shutdown.is_set():
            try:
                record = self._queue.get(timeout=2)
            except Empty:
                continue

            start_time = time.time()
            teams_delivered = False
            error_msg = ""
            result = {}

            try:
                # ── DataAgent: Oracle + Bloomberg ──
                result = self.data.process_record(record)

                if result.get("error"):
                    error_msg = result["error"]
                    self._stats["errors"] += 1
                    logger.error(f"Processing error for {record.ticker}: {error_msg}")
                else:
                    if result.get("bloomberg_triggered"):
                        self._stats["bloomberg_triggered"] += 1

                    # ── DeliveryAgent: Format + Push to Teams ──
                    if result.get("bloomberg_triggered"):
                        teams_delivered = self.delivery.deliver(record, result)
                        if teams_delivered:
                            self._stats["teams_delivered"] += 1

            except Exception as e:
                error_msg = str(e)
                self._stats["errors"] += 1
                logger.error(f"Pipeline error for {record.ticker}: {e}")

            finally:
                processing_time = time.time() - start_time

                # ── Build Bloomberg summary for audit ──
                bbg_summary = ""
                bbg_data = result.get("bloomberg_data")
                if bbg_data and hasattr(bbg_data, "fields"):
                    # Show key fields so auditor can see the enrichment
                    summary_parts = [f"{k}: {v}" for k, v in bbg_data.fields.items()]
                    bbg_summary = " | ".join(summary_parts)

                # ── Extract trade details for audit ──
                trade_record = result.get("trade_record")
                notional = trade_record.notional_amount if trade_record else None
                trade_type = trade_record.trade_type if trade_record else ""

                # ── Audit: Log full pipeline result ──
                self.audit.log(
                    subject=record.subject,
                    sender=record.sender,
                    ticker=record.ticker,
                    regex_match=True,
                    email_received=record.received_time.strftime("%Y-%m-%d %H:%M:%S"),
                    oracle_status=result.get("oracle_status", ""),
                    notional_amount=notional,
                    trade_type=trade_type,
                    bloomberg_triggered=result.get("bloomberg_triggered", False),
                    bloomberg_summary=bbg_summary,
                    teams_delivered=teams_delivered,
                    error=error_msg,
                    processing_time=processing_time,
                )

                self._queue.task_done()

    def stop(self) -> None:
        """Graceful shutdown."""
        logger = logging.getLogger(__name__)
        logger.info("Shutting down pipeline...")

        self._shutdown.set()

        # Wait for queue to drain (up to 30s)
        if not self._queue.empty():
            logger.info(f"Draining queue ({self._queue.qsize()} remaining)...")
            try:
                self._queue.join()
            except Exception:
                pass

        # Wait for threads
        for t in self._threads:
            t.join(timeout=5)

        # Flush audit log
        self.audit.force_flush()

        # Disconnect agents
        self.intake.disconnect()
        self.data.disconnect()

        # Print final stats
        elapsed = (datetime.now() - self._stats["started_at"]).total_seconds()
        logger.info("=" * 60)
        logger.info("PIPELINE STOPPED — Final Stats:")
        logger.info(f"  Runtime:            {elapsed:.0f}s")
        logger.info(f"  Emails seen:        {self._stats['emails_seen']}")
        logger.info(f"  Regex matched:      {self._stats['regex_matched']}")
        logger.info(f"  Bloomberg triggered: {self._stats['bloomberg_triggered']}")
        logger.info(f"  Teams delivered:     {self._stats['teams_delivered']}")
        logger.info(f"  Errors:             {self._stats['errors']}")
        logger.info("=" * 60)


# ─── Entry Point ──────────────────────────────────────────────────────────────

def main():
    setup_logging()
    pipeline = PipelineController()

    # Handle Ctrl+C gracefully
    def signal_handler(sig, frame):
        pipeline.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    pipeline.start()

    # Keep main thread alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pipeline.stop()


if __name__ == "__main__":
    main()
