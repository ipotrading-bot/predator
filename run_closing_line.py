"""
run_closing_line.py — PREDATOR PAIM v9.5 — Real closing-line capture entry point.
Triggered by .github/workflows/closing_line.yml (3 ticks/h, aligned on
CLOSING_LINE_REFRESH_MIN) and by a post-scan pass in scan.yml — independent of
run_audit.py's settlement/CLV cadence (core.constants.AUDIT_INTERVAL_H): a
kickoff ± 5 min rarely lines up with an audit.
"""
from core.audit_engine import run_closing_lines

if __name__ == "__main__":
    run_closing_lines()
