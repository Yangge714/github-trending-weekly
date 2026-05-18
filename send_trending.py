#!/usr/bin/env python3
"""
GitHub Trending Weekly Emailer

Fetches the top ~10 GitHub repos with the most stars gained this week
(via the GitHub Search API) and sends a formatted HTML email via Gmail SMTP.
Uses only stdlib + urllib — no pip dependencies.

Environment variables (or fallback defaults):
  GMAIL_USER     — sender/recipient email          (default: wozhenniupi1@gmail.com)
  GMAIL_APP_PASS — Gmail App Password (16 chars)    (default: jdblhqtwbtkgzwun)
  RECIPIENT      — recipient email                  (default: same as GMAIL_USER)
  TOP_N          — how many repos to include         (default: 10)
  DRY_RUN        — if set, print email instead of sending (default: unset)
"""

import argparse
import datetime
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate

# ── Configuration ──────────────────────────────────────────────────────────

GMAIL_USER = os.environ.get("GMAIL_USER", "wozhenniupi1@gmail.com")
GMAIL_APP_PASS = os.environ.get("GMAIL_APP_PASS", "")
RECIPIENT = os.environ.get("RECIPIENT", GMAIL_USER)
TOP_N = int(os.environ.get("TOP_N", "10"))
DRY_RUN = os.environ.get("DRY_RUN", "")  # non-empty = dry-run mode

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587

# Remove any spaces user might have accidentally kept in the password
GMAIL_APP_PASS = GMAIL_APP_PASS.replace(" ", "")

USER_AGENT = "GitHubTrendingWeekly/1.0"

# ── Helpers ────────────────────────────────────────────────────────────────


def _fetch(url: str, retries: int = 3) -> str:
    """GET a URL with retries.  Returns the text body."""
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8")
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if attempt < retries:
                wait = 2 ** attempt
                print(f"[WARN] Fetch failed (attempt {attempt}/{retries}): {exc}. "
                      f"Retrying in {wait}s…", file=sys.stderr)
                time.sleep(wait)
            else:
                raise RuntimeError(
                    f"Failed to fetch {url} after {retries} attempts: {exc}"
                ) from exc
    # unreachable
    raise RuntimeError(f"Failed to fetch {url}")


def _scrape_trending_page(language: str = "", since: str = "weekly") -> list[dict]:
    """
    Scrape github.com/trending as a fallback data source.
    Returns a list of dicts with keys: name, description, stars_today, stars_total, url.

    NOTE: The scraping uses simple regex since we can't depend on BeautifulSoup.
    This is brittle — the primary source is the GitHub Search API.
    """
    url = "https://github.com/trending"
    if language:
        url += f"/{urllib.parse.quote(language)}"
    url += f"?since={since}"

    print(f"[INFO] Scraping trending page: {url}", file=sys.stderr)
    html_text = _fetch(url)

    repos = []

    # Each repo article looks like: <article class="Box-row">...content...</article>
    # We'll split on article tags and parse each block.
    articles = re.split(r'<article\s+class="Box-row"[^>]*>', html_text, flags=re.IGNORECASE)

    for article_html in articles[1:]:  # skip everything before first article
        article_end = article_html.find("</article>")
        if article_end == -1:
            continue
        block = article_html[:article_end]

        repo = {}

        # --- repo name (owner/name) ---
        m = re.search(
            r'<h2[^>]*>.*?<a[^>]*href\s*=\s*"/([^"]+)"[^>]*>',
            block, re.DOTALL | re.IGNORECASE
        )
        if m:
            repo["name"] = m.group(1).strip()
        else:
            continue  # no name → useless

        # --- description ---
        m = re.search(
            r'<p\s+class="col-9[^"]*color-fg-muted[^"]*"[^>]*>'
            r'\s*(.*?)\s*</p>',
            block, re.DOTALL | re.IGNORECASE
        )
        if m:
            desc = re.sub(r'<[^>]+>', '', m.group(1)).strip()
            repo["description"] = html.unescape(desc)
        else:
            repo["description"] = ""

        # --- stars today (e.g. "1,234 stars today") ---
        m = re.search(
            r'(\d[\d,]*) stars\s+today',
            block, re.IGNORECASE
        )
        if m:
            repo["stars_today"] = int(m.group(1).replace(",", ""))
        else:
            repo["stars_today"] = 0

        # --- total stars ---
        m = re.search(
            r'<a[^>]*href\s*=\s*"/[^"]+/stargazers"[^>]*>'
            r'\s*<svg[^>]*class="octicon[^"]*star"[^>]*>.*?</svg>\s*'
            r'([\d,]+)',
            block, re.DOTALL | re.IGNORECASE
        )
        if m:
            repo["stars_total"] = int(m.group(1).replace(",", ""))
        else:
            repo["stars_total"] = 0

        repo["url"] = f"https://github.com/{repo['name']}"
        repos.append(repo)

    return repos


def _search_api_repos(since_days: int = 7, top_n: int = 10) -> list[dict]:
    """
    Use the GitHub Search API to find repos created/pushed recently,
    sorted by stars.  We search for repos created in the last `since_days`
    days, sorted by stars descending.

    Because the API doesn't directly expose "stars gained this week",
    we use a reasonable proxy: repos with the most stars created recently.

    Returns list of dicts sorted by stars_total desc.
    """
    since_date = (datetime.date.today() - datetime.timedelta(days=since_days)).isoformat()
    query = f"created:>={since_date} sort:stars-desc"
    encoded_query = urllib.parse.quote(query)
    api_url = f"https://api.github.com/search/repositories?q={encoded_query}&per_page={top_n}&sort=stars&order=desc"

    print(f"[INFO] Fetching from GitHub Search API…", file=sys.stderr)
    raw = _fetch(api_url)
    data = json.loads(raw)

    repos = []
    for item in data.get("items", []):
        repos.append({
            "name": item.get("full_name", "unknown/unknown"),
            "description": item.get("description") or "",
            "stars_gained": None,  # not directly available
            "stars_total": item.get("stargazers_count", 0),
            "url": item.get("html_url", ""),
            "language": item.get("language") or "",
            "owner": item.get("owner", {}).get("login", ""),
            "created_at": item.get("created_at", ""),
        })
    return repos


def _hybrid_top_repos(top_n: int = 10) -> list[dict]:
    """
    Primary: use GitHub Search API to find repos with most stars created recently.
    This gives us repos gaining traction.

    If the API call fails (rate limiting, etc.), fall back to scraping the
    github.com/trending page.
    """
    try:
        repos = _search_api_repos(since_days=7, top_n=top_n * 2)
        # If we got enough results, augment stars_gained
        if repos:
            # GitHub API doesn't give "stars this week" directly,
            # but we can roughly measure by sorting by creation date recency
            # and using stars count as proxy.
            # We'll fetch trending page stars-today numbers for the same repos
            # as an approximation.
            try:
                trending = _scrape_trending_page(since="weekly")
                trending_map = {r["name"]: r.get("stars_today", 0) for r in trending}
                for r in repos:
                    r["stars_gained"] = trending_map.get(r["name"], None)
            except Exception:
                # non-fatal
                pass
            repos = repos[:top_n]
            return repos
    except Exception as exc:
        print(f"[WARN] GitHub Search API failed: {exc}. "
              f"Falling back to trending page scrape…", file=sys.stderr)

    # Fallback: scrape trending page
    trending = _scrape_trending_page(since="weekly")
    # Sort by stars_today descending
    trending.sort(key=lambda r: r.get("stars_today", 0), reverse=True)
    for r in trending:
        r.setdefault("stars_gained", r.get("stars_today", None))
    return trending[:top_n]


# ── HTML Email Template ────────────────────────────────────────────────────


def _build_html(repos: list[dict], top_n: int) -> str:
    """Return a complete HTML email body as a string."""
    today = datetime.date.today().strftime("%Y-%m-%d")

    rows = ""
    for idx, repo in enumerate(repos, start=1):
        name = html.escape(repo.get("name", "unknown/unknown"))
        desc = html.escape(repo.get("description", "No description") or "No description")
        stars_total = repo.get("stars_total", 0)
        stars_gained = repo.get("stars_gained")
        url = html.escape(repo.get("url", f"https://github.com/{name}"))
        lang = html.escape(repo.get("language", ""))
        owner = html.escape(repo.get("owner", name.split("/")[0] if "/" in name else ""))

        # Format star counts
        stars_total_str = f"{stars_total:,}" if isinstance(stars_total, int) else str(stars_total)

        if stars_gained is not None:
            stars_gained_str = f"+{stars_gained:,}" if isinstance(stars_gained, int) else f"+{stars_gained}"
            stars_badge = (
                f'<span style="display:inline-block;background:#2ea043;color:#fff;'
                f'font-size:12px;font-weight:600;padding:2px 8px;border-radius:10px;'
                f'white-space:nowrap;">{stars_gained_str} 本周</span>'
            )
        else:
            stars_badge = ""

        lang_tag = (
            f'<span style="color:#8b949e;font-size:13px;">{lang}</span>'
            if lang else ""
        )

        row_color = "#161b22" if idx % 2 == 1 else "#0d1117"

        rows += f"""
        <tr>
          <td style="padding:16px 20px;background:{row_color};border-bottom:1px solid #30363d;">
            <table cellpadding="0" cellspacing="0" border="0" width="100%">
              <tr>
                <td style="width:36px;vertical-align:top;">
                  <span style="display:inline-block;width:32px;height:32px;line-height:32px;
                               text-align:center;font-size:16px;font-weight:700;
                               background:#1f6feb;color:#fff;border-radius:6px;">{idx}</span>
                </td>
                <td style="padding-left:14px;vertical-align:top;">
                  <a href="{url}" target="_blank"
                     style="color:#58a6ff;font-size:16px;font-weight:600;
                            text-decoration:none;">{name}</a>
                  <div style="color:#8b949e;font-size:13px;margin-top:4px;">{desc}</div>
                  <div style="margin-top:8px;display:flex;align-items:center;gap:12px;">
                    <span style="color:#e6edf3;font-size:14px;font-weight:600;">
                      ⭐ {stars_total_str}</span>
                    {stars_badge}
                    {lang_tag}
                  </div>
                </td>
              </tr>
            </table>
          </td>
        </tr>"""

    html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <title>GitHub 本周趋势项目</title>
</head>
<body style="margin:0;padding:0;background:#0d1117;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans SC',Helvetica,Arial,sans-serif;">
  <table cellpadding="0" cellspacing="0" border="0" width="100%"
         style="max-width:640px;margin:0 auto;background:#0d1117;">
    <tr>
      <td style="padding:32px 20px 8px;">
        <table cellpadding="0" cellspacing="0" border="0" width="100%">
          <tr>
            <td>
              <span style="font-size:28px;font-weight:800;color:#e6edf3;">🔥 GitHub 本周趋势</span>
            </td>
            <td style="text-align:right;">
              <span style="color:#8b949e;font-size:13px;">{today}</span>
            </td>
          </tr>
        </table>
        <p style="color:#8b949e;font-size:15px;margin:8px 0 0;">
          本周 Star 增长最快的 Top {top_n} 开源项目
        </p>
      </td>
    </tr>
    <tr>
      <td style="padding:4px 0 0;">
        <table cellpadding="0" cellspacing="0" border="0" width="100%">
          {rows}
        </table>
      </td>
    </tr>
    <tr>
      <td style="padding:24px 20px 32px;border-top:1px solid #30363d;">
        <p style="color:#8b949e;font-size:12px;margin:0;line-height:1.6;">
          本邮件由自动化脚本生成 · 数据来源：<a href="https://github.com/trending"
          style="color:#58a6ff;text-decoration:none;">GitHub Trending</a> ·
          <a href="https://github.com/search?q=created%3A%3E%3D{datetime.date.today() - datetime.timedelta(days=7)}&type=repositories&s=stars&o=desc"
          style="color:#58a6ff;text-decoration:none;">GitHub Search API</a><br>
          排名基于本周新增 Star 数的近似估算，仅供参考。<br>
          如有问题请联系：
          <a href="mailto:{html.escape(GMAIL_USER)}"
             style="color:#58a6ff;text-decoration:none;">{html.escape(GMAIL_USER)}</a>
        </p>
      </td>
    </tr>
  </table>
</body>
</html>"""

    return html_content


def _build_text_plain(repos: list[dict], top_n: int) -> str:
    """Fallback plain-text version."""
    lines = ["🔥 GitHub 本周趋势", f"本周 Star 增长最快的 Top {top_n} 开源项目", f"日期: {datetime.date.today()}", ""]
    for idx, repo in enumerate(repos, start=1):
        name = repo.get("name", "unknown/unknown")
        desc = repo.get("description", "No description") or "No description"
        stars_total = repo.get("stars_total", 0)
        stars_gained = repo.get("stars_gained")
        url = repo.get("url", f"https://github.com/{name}")

        stars_total_str = f"{stars_total:,}" if isinstance(stars_total, int) else str(stars_total)
        gained_str = f" (+{stars_gained:,} 本周)" if stars_gained is not None else ""

        lines.append(f"{idx}. {name}")
        lines.append(f"   {desc}")
        lines.append(f"   ⭐ {stars_total_str}{gained_str}")
        lines.append(f"   {url}")
        lines.append("")
    lines.append("—")
    lines.append(f"本邮件由自动化脚本生成 · 数据来源: GitHub Trending / GitHub Search API")
    lines.append(f"日期: {datetime.date.today()}")
    return "\n".join(lines)


# ── Email Sending ──────────────────────────────────────────────────────────


def send_email(html_body: str, text_body: str, subject: str) -> None:
    """Send an HTML+plain multipart email via Gmail SMTP."""
    msg = MIMEMultipart("alternative")
    msg["From"] = formataddr(("GitHub Trending Weekly", GMAIL_USER))
    msg["To"] = RECIPIENT
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = (
        f"<github-trending-{datetime.date.today().isoformat()}"
        f".{int(time.time())}@{GMAIL_USER.split('@')[0]}>"
    )

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if DRY_RUN:
        print("=" * 60, file=sys.stderr)
        print(f"[DRY RUN] Would send email to {RECIPIENT}", file=sys.stderr)
        print(f"[DRY RUN] Subject: {subject}", file=sys.stderr)
        print(f"[DRY RUN] Body length: {len(html_body)} chars (HTML) + {len(text_body)} chars (text)", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        print(html_body)
        return

    print(f"[INFO] Connecting to {SMTP_HOST}:{SMTP_PORT}…", file=sys.stderr)

    context = ssl.create_default_context()
    try:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(GMAIL_USER, GMAIL_APP_PASS)
        server.sendmail(GMAIL_USER, RECIPIENT, msg.as_string())
        print(f"[OK] Email sent to {RECIPIENT}", file=sys.stderr)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError(
            "Gmail SMTP authentication failed. Check your app password. "
            "Make sure GMAIL_APP_PASS is the 16-character app-specific password "
            "(spaces removed)."
        )
    except smtplib.SMTPException as exc:
        raise RuntimeError(f"SMTP error sending email: {exc}") from exc
    finally:
        try:
            server.quit()
        except Exception:
            pass


# ── Main ───────────────────────────────────────────────────────────────────


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch GitHub trending repos and send a weekly email."
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the email body instead of sending (overrides DRY_RUN env var)."
    )
    parser.add_argument(
        "--top-n", type=int, default=None,
        help=f"Number of repos to include (default: {TOP_N})."
    )
    parser.add_argument(
        "--recipient", default=None,
        help="Recipient email address."
    )
    parser.add_argument(
        "--language", default="",
        help="Filter trending by language (e.g. 'python', 'rust')."
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    global DRY_RUN, TOP_N, RECIPIENT

    if args.dry_run:
        DRY_RUN = "1"
    if args.top_n is not None:
        TOP_N = args.top_n
    if args.recipient:
        RECIPIENT = args.recipient

    print(f"[INFO] Gathering top {TOP_N} trending repos…", file=sys.stderr)

    repos = _hybrid_top_repos(top_n=TOP_N)

    if not repos:
        print("[ERROR] No repos found from any data source.", file=sys.stderr)
        return 1

    print(f"[INFO] Found {len(repos)} repos.", file=sys.stderr)

    html_body = _build_html(repos, TOP_N)
    text_body = _build_text_plain(repos, TOP_N)

    today_display = datetime.date.today().strftime("%Y-%m-%d")
    subject = f"🔥 GitHub 本周趋势项目 Top {TOP_N} — {today_display}"

    try:
        send_email(html_body, text_body, subject)
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[ERROR] Unexpected error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    # Allow top-level overrides via env vars printed at startup
    if os.environ.get("DEBUG_SMTP") or os.environ.get("DEBUG"):
        print(f"[DEBUG] GMAIL_USER={GMAIL_USER}", file=sys.stderr)
        print(f"[DEBUG] RECIPIENT={RECIPIENT}", file=sys.stderr)
        print(f"[DEBUG] TOP_N={TOP_N}", file=sys.stderr)
        print(f"[DEBUG] DRY_RUN={'1' if DRY_RUN else ''}", file=sys.stderr)
    sys.exit(main())
