"""
Configuration for Email Data Pipeline
=======================================
Update these values for your environment.
"""

# --- Outlook Settings ---
OUTLOOK_SUBFOLDER = "Inbox\\TradeAlerts"  # Path to subfolder, use \\ for nesting
POLL_INTERVAL_SECONDS = 10  # How often to check for new emails

# --- Regex for Ticker Extraction ---
# Adjust pattern to match your email subject format
# Example subject: "[TRADE] AAPL | BUY | 2025-02-14"
# This extracts the ticker symbol
SUBJECT_PATTERN = r"\[TRADE\]\s+([A-Z]{1,5})\s*\|"

# --- Oracle DB Settings ---
ORACLE_CONNECTION_STRING = "oracle+cx_oracle://user:password@host:1521/service_name"
ORACLE_TABLE = "trade_records"

# --- Bloomberg Settings ---
# Threshold conditions that trigger Bloomberg lookup
# If the Oracle record's notional_amount exceeds this, we hit Bloomberg
NOTIONAL_THRESHOLD = 1_000_000  # $1M example threshold
BLOOMBERG_FIELDS = ["PX_LAST", "PX_BID", "PX_ASK", "VOLUME", "CHG_PCT_1D"]

# --- Power Automate Settings ---
POWER_AUTOMATE_WEBHOOK_URL = "https://prod-XX.westus.logic.azure.com:443/workflows/YOUR_FLOW_ID/triggers/manual/paths/invoke?api-version=2016-06-01&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=YOUR_SIG"

# --- Audit Log Settings ---
AUDIT_LOG_PATH = r"\\shared_drive\audit\email_pipeline_log.xlsx"
# Fallback if shared drive unavailable
AUDIT_LOG_FALLBACK = "audit_log.xlsx"

# --- Logging ---
LOG_FILE = "pipeline.log"
LOG_LEVEL = "INFO"
