"""
Data Agent
===========
Transforms email records to DB schema.
Queries/inserts Oracle via SQLAlchemy.
Evaluates conditions and hits Bloomberg Terminal API if triggered.
"""

import logging
from datetime import datetime
from dataclasses import dataclass
from sqlalchemy import create_engine, Column, String, Float, DateTime, Boolean, Integer, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from config import (
    ORACLE_CONNECTION_STRING,
    ORACLE_TABLE,
    NOTIONAL_THRESHOLD,
    BLOOMBERG_FIELDS,
)

logger = logging.getLogger(__name__)


# ─── ORM Model ───────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class TradeRecord(Base):
    """Maps to your Oracle trade records table. Adjust columns to match your schema."""
    __tablename__ = ORACLE_TABLE

    id = Column(Integer, primary_key=True, autoincrement=True)
    ticker = Column(String(10), nullable=False, index=True)
    email_subject = Column(String(500))
    sender = Column(String(200))
    received_time = Column(DateTime)
    notional_amount = Column(Float, default=0.0)
    trade_type = Column(String(50))  # BUY, SELL, etc.
    status = Column(String(50), default="PENDING")
    bloomberg_triggered = Column(Boolean, default=False)
    processed_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<TradeRecord(ticker={self.ticker}, notional={self.notional_amount}, status={self.status})>"


# ─── Bloomberg Result ─────────────────────────────────────────────────────────

@dataclass
class BloombergData:
    """Container for Bloomberg response data."""
    ticker: str
    fields: dict  # e.g., {"PX_LAST": 150.25, "VOLUME": 1234567}
    timestamp: datetime = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.utcnow()


# ─── Data Agent ───────────────────────────────────────────────────────────────

class DataAgent:
    """
    Agent 2: Data processing and enrichment.
    
    - Transforms EmailRecords into TradeRecords (Oracle schema)
    - Inserts/queries Oracle DB
    - Evaluates threshold conditions
    - Calls Bloomberg Terminal API when conditions are met
    """

    def __init__(self):
        self._engine = None
        self._session_factory = None
        self._bbg_session = None

    def connect(self) -> None:
        """Initialize Oracle DB connection and Bloomberg session."""
        # Oracle
        self._engine = create_engine(
            ORACLE_CONNECTION_STRING,
            pool_size=5,
            pool_recycle=3600,
            echo=False,
        )
        self._session_factory = sessionmaker(bind=self._engine)

        # Verify connection
        with self._engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM DUAL"))
        logger.info("Connected to Oracle DB")

        # Bloomberg
        self._init_bloomberg()

    def _init_bloomberg(self) -> None:
        """Initialize Bloomberg Terminal API session."""
        try:
            import blpapi

            session_options = blpapi.SessionOptions()
            session_options.setServerHost("localhost")
            session_options.setServerPort(8194)

            self._bbg_session = blpapi.Session(session_options)
            if not self._bbg_session.start():
                logger.warning("Bloomberg session failed to start — running without BBG")
                self._bbg_session = None
                return

            if not self._bbg_session.openService("//blp/refdata"):
                logger.warning("Bloomberg refdata service unavailable")
                self._bbg_session = None
                return

            logger.info("Connected to Bloomberg Terminal")

        except ImportError:
            logger.warning("blpapi not installed — Bloomberg calls will be stubbed")
            self._bbg_session = None
        except Exception as e:
            logger.warning(f"Bloomberg init failed: {e}")
            self._bbg_session = None

    def process_record(self, email_record) -> dict:
        """
        Main processing pipeline for a single email record.
        
        Returns a result dict with all data needed by the Delivery Agent.
        """
        result = {
            "ticker": email_record.ticker,
            "oracle_status": "",
            "bloomberg_triggered": False,
            "bloomberg_data": None,
            "trade_record": None,
            "error": None,
        }

        try:
            # Step 1: Insert/query Oracle
            trade_record = self._upsert_oracle(email_record)
            result["trade_record"] = trade_record
            result["oracle_status"] = trade_record.status

            # Step 2: Evaluate conditions
            if self._should_trigger_bloomberg(trade_record):
                result["bloomberg_triggered"] = True
                logger.info(
                    f"Bloomberg triggered for {email_record.ticker} "
                    f"(notional: {trade_record.notional_amount:,.2f})"
                )

                # Step 3: Hit Bloomberg
                bbg_data = self._fetch_bloomberg(email_record.ticker)
                result["bloomberg_data"] = bbg_data

            else:
                logger.info(
                    f"Bloomberg NOT triggered for {email_record.ticker} "
                    f"(notional: {trade_record.notional_amount:,.2f}, "
                    f"threshold: {NOTIONAL_THRESHOLD:,.2f})"
                )

        except Exception as e:
            result["error"] = str(e)
            logger.error(f"DataAgent error processing {email_record.ticker}: {e}")

        return result

    def _upsert_oracle(self, email_record) -> TradeRecord:
        """Insert email record into Oracle and return the TradeRecord."""
        session = self._session_factory()
        try:
            trade = TradeRecord(
                ticker=email_record.ticker,
                email_subject=email_record.subject[:500],
                sender=email_record.sender,
                received_time=email_record.received_time,
                # ── STUB: Extract these from email body or subject ──
                # Update the parsing logic below to match your actual email format
                notional_amount=self._extract_notional(email_record),
                trade_type=self._extract_trade_type(email_record),
                status="PROCESSED",
            )
            session.add(trade)
            session.commit()
            session.refresh(trade)
            logger.info(f"Oracle INSERT: {trade}")
            return trade
        except Exception as e:
            session.rollback()
            raise
        finally:
            session.close()

    def _extract_notional(self, email_record) -> float:
        """
        STUB: Extract notional amount from email.
        ── Replace with your actual parsing logic ──
        
        Example: parse from subject like "[TRADE] AAPL | BUY | 1500000"
        or from a structured email body.
        """
        import re
        # Try to find a dollar amount in the subject or body
        patterns = [
            r"\|\s*([\d,]+(?:\.\d{2})?)\s*$",  # End of subject: | 1,500,000.00
            r"\$\s*([\d,]+(?:\.\d{2})?)",  # Dollar sign: $1,500,000.00
            r"notional[:\s]*([\d,]+(?:\.\d{2})?)",  # "Notional: 1500000"
        ]
        for pattern in patterns:
            match = re.search(pattern, email_record.subject + " " + email_record.body, re.IGNORECASE)
            if match:
                return float(match.group(1).replace(",", ""))
        return 0.0

    def _extract_trade_type(self, email_record) -> str:
        """
        STUB: Extract trade type from email.
        ── Replace with your actual parsing logic ──
        """
        subject_upper = email_record.subject.upper()
        if "BUY" in subject_upper:
            return "BUY"
        elif "SELL" in subject_upper:
            return "SELL"
        return "UNKNOWN"

    def _should_trigger_bloomberg(self, trade: TradeRecord) -> bool:
        """
        Evaluate whether this trade record meets conditions for Bloomberg lookup.
        
        ── Customize your conditions here ──
        Currently: notional amount exceeds threshold.
        Add more conditions as needed.
        """
        conditions = [
            trade.notional_amount > NOTIONAL_THRESHOLD,
            trade.status == "PROCESSED",
            # Add more conditions:
            # trade.trade_type in ("BUY", "SELL"),
            # trade.ticker not in EXCLUDED_TICKERS,
        ]
        return all(conditions)

    def _fetch_bloomberg(self, ticker: str) -> BloombergData:
        """
        Fetch reference data from Bloomberg Terminal API.
        Falls back to stub data if Bloomberg is unavailable.
        """
        if self._bbg_session is None:
            logger.info(f"Bloomberg unavailable — returning stub data for {ticker}")
            return BloombergData(
                ticker=ticker,
                fields={f: "N/A (BBG offline)" for f in BLOOMBERG_FIELDS},
            )

        try:
            import blpapi

            refdata_service = self._bbg_session.getService("//blp/refdata")
            request = refdata_service.createRequest("ReferenceDataRequest")

            # Bloomberg expects "AAPL US Equity" format
            security = f"{ticker} US Equity"
            request.getElement("securities").appendValue(security)

            for field_name in BLOOMBERG_FIELDS:
                request.getElement("fields").appendValue(field_name)

            self._bbg_session.sendRequest(request)

            # Collect response
            fields_data = {}
            while True:
                event = self._bbg_session.nextEvent(5000)
                for msg in event:
                    if msg.hasElement("securityData"):
                        sec_data = msg.getElement("securityData")
                        for i in range(sec_data.numValues()):
                            sec = sec_data.getValueAsElement(i)
                            field_data = sec.getElement("fieldData")
                            for f in BLOOMBERG_FIELDS:
                                try:
                                    fields_data[f] = field_data.getElementAsFloat(f)
                                except Exception:
                                    try:
                                        fields_data[f] = str(field_data.getElement(f))
                                    except Exception:
                                        fields_data[f] = "N/A"

                if event.eventType() == blpapi.Event.RESPONSE:
                    break

            logger.info(f"Bloomberg data for {ticker}: {fields_data}")
            return BloombergData(ticker=ticker, fields=fields_data)

        except Exception as e:
            logger.error(f"Bloomberg fetch error for {ticker}: {e}")
            return BloombergData(
                ticker=ticker,
                fields={f: f"ERROR: {e}" for f in BLOOMBERG_FIELDS},
            )

    def disconnect(self) -> None:
        """Clean up connections."""
        if self._engine:
            self._engine.dispose()
        if self._bbg_session:
            self._bbg_session.stop()
        logger.info("DataAgent disconnected")
