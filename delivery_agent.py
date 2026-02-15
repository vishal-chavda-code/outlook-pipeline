"""
Delivery Agent
===============
Packages pipeline results into a clean, human-readable message.
Pushes to Power Automate webhook for Teams channel delivery.
"""

import json
import logging
from datetime import datetime
import requests
from config import POWER_AUTOMATE_WEBHOOK_URL

logger = logging.getLogger(__name__)


class DeliveryAgent:
    """
    Agent 3: Message formatting and delivery.
    
    Takes processed results from the DataAgent,
    formats them into a readable Teams message,
    and pushes to Power Automate via webhook.
    """

    def __init__(self):
        self.webhook_url = POWER_AUTOMATE_WEBHOOK_URL

    def deliver(self, email_record, processing_result: dict) -> bool:
        """
        Format and deliver a processed result to Teams via Power Automate.
        
        Returns True if delivery succeeded.
        """
        try:
            message = self._format_message(email_record, processing_result)
            success = self._push_to_power_automate(message)

            if success:
                logger.info(f"Delivered to Teams: {email_record.ticker}")
            else:
                logger.error(f"Failed to deliver to Teams: {email_record.ticker}")

            return success

        except Exception as e:
            logger.error(f"DeliveryAgent error: {e}")
            return False

    def _format_message(self, email_record, result: dict) -> dict:
        """
        Build a structured message payload.
        
        Power Automate will receive this JSON and can format it
        however you want in the Teams message (Adaptive Card, etc.)
        """
        ticker = result.get("ticker", "UNKNOWN")
        trade_record = result.get("trade_record")
        bbg_data = result.get("bloomberg_data")

        # ── Header ──
        header = f"📊 Trade Alert: {ticker}"
        if result.get("bloomberg_triggered"):
            header += " ⚡ [Bloomberg Enriched]"

        # ── Trade Details ──
        trade_details = "No Oracle data available"
        if trade_record:
            trade_details = (
                f"• Type: {trade_record.trade_type}\n"
                f"• Notional: ${trade_record.notional_amount:,.2f}\n"
                f"• Status: {trade_record.status}\n"
                f"• Received: {email_record.received_time.strftime('%Y-%m-%d %H:%M:%S')}"
            )

        # ── Bloomberg Data ──
        bbg_section = ""
        if bbg_data and result.get("bloomberg_triggered"):
            bbg_lines = [f"• {k}: {v}" for k, v in bbg_data.fields.items()]
            bbg_section = (
                f"\n{'─' * 30}\n"
                f"Bloomberg Data ({bbg_data.timestamp.strftime('%H:%M:%S')}):\n"
                + "\n".join(bbg_lines)
            )

        # ── Source ──
        source_section = (
            f"\n{'─' * 30}\n"
            f"Source: {email_record.sender}\n"
            f"Subject: {email_record.subject}"
        )

        # ── Full message body ──
        body = f"{header}\n{'═' * 35}\n{trade_details}{bbg_section}{source_section}"

        # ── Payload for Power Automate ──
        payload = {
            "title": header,
            "body": body,
            "ticker": ticker,
            "timestamp": datetime.utcnow().isoformat(),
            "bloomberg_triggered": result.get("bloomberg_triggered", False),
            # Structured data Power Automate can use for Adaptive Cards
            "structured": {
                "ticker": ticker,
                "trade_type": trade_record.trade_type if trade_record else None,
                "notional": trade_record.notional_amount if trade_record else None,
                "status": trade_record.status if trade_record else None,
                "bloomberg": bbg_data.fields if bbg_data else None,
                "sender": email_record.sender,
                "received": email_record.received_time.isoformat(),
            },
        }

        return payload

    def _push_to_power_automate(self, payload: dict) -> bool:
        """
        Send payload to Power Automate webhook.
        
        Power Automate flow should:
        1. Receive HTTP request (JSON)
        2. Parse the payload
        3. Post to Teams channel (use Adaptive Card for rich formatting)
        """
        try:
            response = requests.post(
                self.webhook_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=30,
            )

            if response.status_code in (200, 202):
                logger.info(f"Power Automate accepted: {response.status_code}")
                return True
            else:
                logger.error(
                    f"Power Automate rejected: {response.status_code} — {response.text}"
                )
                return False

        except requests.exceptions.Timeout:
            logger.error("Power Automate webhook timed out")
            return False
        except requests.exceptions.ConnectionError:
            logger.error("Cannot reach Power Automate webhook")
            return False
        except Exception as e:
            logger.error(f"Power Automate push failed: {e}")
            return False
