# Email Data Pipeline

Automated data pipeline that monitors Outlook for trade emails, extracts tickers, queries Oracle, enriches via Bloomberg, and delivers formatted alerts to Teams via Power Automate.

## Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────┐     ┌────────────────┐
│   Outlook    │────▶│ Intake Agent │────▶│ Data Agent  │────▶│ Delivery Agent │
│  (subfolder) │     │              │     │             │     │                │
└─────────────┘     │ • Poll emails│     │ • Oracle DB │     │ • Format msg   │
                    │ • Regex parse│     │ • Threshold │     │ • PA webhook   │
                    │ • Queue      │     │ • Bloomberg │     │ • Teams post   │
                    └──────┬───────┘     └─────────────┘     └────────────────┘
                           │
                    ┌──────▼───────┐
                    │ Audit Logger │
                    │ (Excel, concurrent-safe)
                    └──────────────┘
```

## Threading Model

- **Poller Thread**: Checks Outlook every N seconds, queues matched emails
- **Processor Thread**: Pulls from queue, runs Oracle → Bloomberg → Teams pipeline
- **Main Thread**: Lifecycle management, graceful shutdown on Ctrl+C

## Setup

1. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

2. Install Bloomberg API (if not already):
   ```
   pip install blpapi
   ```

3. Update `config.py` with your:
   - Outlook subfolder path
   - Regex pattern for your email subject format
   - Oracle connection string
   - Bloomberg threshold conditions
   - Power Automate webhook URL
   - Audit log path (shared drive)

4. Run:
   ```
   python orchestrator.py
   ```

## Configuration

All settings in `config.py`. Key items to customize:

| Setting | Description |
|---------|-------------|
| `OUTLOOK_SUBFOLDER` | Path to monitored folder (e.g., `Inbox\\TradeAlerts`) |
| `SUBJECT_PATTERN` | Regex to extract ticker from subject line |
| `NOTIONAL_THRESHOLD` | Dollar threshold that triggers Bloomberg lookup |
| `POWER_AUTOMATE_WEBHOOK_URL` | Your PA flow's HTTP trigger URL |
| `AUDIT_LOG_PATH` | Shared drive path for audit Excel |

## Stub Points

These are marked with `── STUB ──` in the code and need your real logic:

1. **`data_agent.py → _extract_notional()`**: Parse notional amount from your email format
2. **`data_agent.py → _extract_trade_type()`**: Parse trade type from your email format
3. **`data_agent.py → _should_trigger_bloomberg()`**: Add your specific business conditions
4. **`config.py → SUBJECT_PATTERN`**: Match your actual email subject format

## Audit Log

The audit log handles concurrent access:
- If the auditor has the Excel file open, writes go to a staging file
- Staging rows auto-merge into the primary file when it becomes available
- On shutdown, a force-flush attempts to merge any remaining rows
