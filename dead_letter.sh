#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# dead_letter.sh — Helper for github-trending-weekly GitHub Actions workflow
#
# Captures failed email send attempts and provides a useful error message.
# Run this as an `if: failure()` step in your workflow.
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TIMESTAMP="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
LOG_FILE="${SCRIPT_DIR}/dead_letter.${TIMESTAMP}.log"

echo "[DEAD LETTER] Error caught at ${TIMESTAMP}" | tee "${LOG_FILE}"

# Collect any available debug info
if [ -f "${SCRIPT_DIR}/send_trending.py" ]; then
    echo "[DEAD LETTER] Script exists at ${SCRIPT_DIR}/send_trending.py" >> "${LOG_FILE}"
fi

# Check Python availability
if command -v python3 &>/dev/null; then
    echo "[DEAD LETTER] python3 available: $(python3 --version)" >> "${LOG_FILE}"
else
    echo "[DEAD LETTER] python3 NOT available!" >> "${LOG_FILE}"
fi

# Check if GMAIL_APP_PASS is set (safely — only check length/format)
if [ -n "${GMAIL_APP_PASS:-}" ]; then
    PASS_LEN="${#GMAIL_APP_PASS}"
    echo "[DEAD LETTER] GMAIL_APP_PASS is set (length=${PASS_LEN})" >> "${LOG_FILE}"
    if [ "${PASS_LEN}" -ne 16 ]; then
        echo "[DEAD LETTER] WARNING: GMAIL_APP_PASS length is ${PASS_LEN}, expected 16" >> "${LOG_FILE}"
    fi
else
    echo "[DEAD LETTER] GMAIL_APP_PASS is NOT set!" >> "${LOG_FILE}"
fi

# Print helpful resolution hints
cat >> "${LOG_FILE}" <<EOF

── Possible causes ──────────────────────────
1. GMAIL_APP_PASS is missing or incorrect
   → Set it as a GitHub Actions secret named GMAIL_APP_PASS
   → Must be the 16-character Gmail app password (spaces removed)

2. GMAIL_USER is not set or does not match
   → Set it as a GitHub Actions secret or env var

3. GitHub API rate limiting
   → Unauthenticated requests are limited to 60/hr
   → Add a GITHUB_TOKEN env var for 5000/hr

4. Network issues (GitHub Actions runner couldn't reach api.github.com)
   → Check GitHub Actions status and runner connectivity

5. SMTP connection refused or timeout
   → Gmail may be blocking the sign-in attempt
   → Check https://myaccount.google.com/lesssecureapps
   → Verify the app password at https://myaccount.google.com/apppasswords
─────────────────────────────────────────────
EOF

echo "[DEAD LETTER] Log written to ${LOG_FILE}"
echo "[DEAD LETTER] See ${LOG_FILE} for details."
exit 1
