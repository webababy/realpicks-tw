#!/usr/bin/env python3
"""Fetch Threads and Instagram metrics and write sanitized JSON."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TAIPEI = timezone(timedelta(hours=8))
OUTPUT_PATH = Path("data/metrics_latest.json")
LEGACY_OUTPUT_PATH = Path("data/latest-metrics.json")
REQUIRED_ENV = ("THREADS_ACCESS_TOKEN", "IG_ACCESS_TOKEN", "IG_USER_ID")
USER_AGENT = "realpicks-tw-metrics/1.0"
REQUEST_TIMEOUT_SECONDS = 30


def env_value(name: str) -> str:
    value = os.environ.get(name)
    if value is None:
        return ""
    return value.strip()


def redact(text: str, secrets: list[str]) -> str:
    result = text
    for secret in secrets:
        if secret:
            result = result.replace(secret, "[REDACTED]")
    return result


def sanitize(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        return {str(k): sanitize(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(item, secrets) for item in value]
    if isinstance(value, str):
        return redact(value, secrets)
    return value


def fetch_json(url: str, secrets: list[str]) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        detail = err_body or str(exc.reason)
        raise RuntimeError(redact(f"HTTP {exc.code}: {detail}", secrets)) from None
    except Exception as exc:
        raise RuntimeError(redact(str(exc), secrets)) from None


def safe_fetch(label: str, url: str, secrets: list[str]) -> dict[str, Any]:
    try:
        return {"ok": True, "data": sanitize(fetch_json(url, secrets), secrets)}
    except Exception as exc:
        message = redact(str(exc), secrets)
        print(f"Warning: {label} failed: {message}", file=sys.stderr)
        return {"ok": False, "error": message}


def build_url(base: str, params: dict[str, str]) -> str:
    return f"{base}?{urllib.parse.urlencode(params)}"


def summarize_threads(posts_result: dict[str, Any], insights_result: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {"errors": []}

    if posts_result.get("ok"):
        data = posts_result.get("data") or {}
        posts = data.get("data") if isinstance(data, dict) else None
        summary["recent_posts"] = posts if isinstance(posts, list) else []
        summary["post_count"] = len(summary["recent_posts"])
    else:
        summary["recent_posts"] = []
        summary["post_count"] = 0
        summary["errors"].append({"endpoint": "me/threads", "error": posts_result.get("error")})

    if insights_result.get("ok"):
        data = insights_result.get("data") or {}
        summary["insights"] = data.get("data") if isinstance(data, dict) else data
    else:
        summary["insights"] = None
        summary["errors"].append(
            {"endpoint": "me/threads_insights", "error": insights_result.get("error")}
        )

    return summary


def summarize_instagram(profile_result: dict[str, Any], media_result: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {"errors": []}

    if profile_result.get("ok"):
        data = profile_result.get("data")
        summary["profile"] = data if isinstance(data, dict) else {}
    else:
        summary["profile"] = None
        summary["errors"].append({"endpoint": "ig_user", "error": profile_result.get("error")})

    if media_result.get("ok"):
        data = media_result.get("data") or {}
        media = data.get("data") if isinstance(data, dict) else None
        summary["recent_media"] = media if isinstance(media, list) else []
        summary["media_fetched"] = len(summary["recent_media"])
    else:
        summary["recent_media"] = []
        summary["media_fetched"] = 0
        summary["errors"].append({"endpoint": "ig_user_media", "error": media_result.get("error")})

    return summary


def summarize_token_check(me_result, search_result, replies_result):
    """Read-only check: which account the token is, and whether
    keyword_search / replies respond. No posting, no commenting."""
    check: dict[str, Any] = {}
    if me_result.get("ok"):
        check["username"] = (me_result.get("data") or {}).get("username")
    else:
        check["username"] = None
        check["me_error"] = me_result.get("error")
    if search_result.get("ok"):
        rows = (search_result.get("data") or {}).get("data") or []
        check["keyword_search_ok"] = True
        check["keyword_search_results"] = len(rows)
        check["keyword_search_usernames"] = sorted(
            {r.get("username") for r in rows if isinstance(r, dict) and r.get("username")}
        )
    else:
        check["keyword_search_ok"] = False
        check["keyword_search_error"] = search_result.get("error")
    if replies_result is None:
        check["replies_ok"] = None
    elif replies_result.get("ok"):
        rows = (replies_result.get("data") or {}).get("data") or []
        check["replies_ok"] = True
        check["replies_results"] = len(rows)
    else:
        check["replies_ok"] = False
        check["replies_error"] = replies_result.get("error")
    return check


def main() -> int:
    threads_token = env_value("THREADS_ACCESS_TOKEN")
    ig_token = env_value("IG_ACCESS_TOKEN")
    ig_user_id = env_value("IG_USER_ID")

    if not threads_token or not ig_token or not ig_user_id:
        print("Secrets not configured yet; skipping fetch.")
        return 0

    secrets = [threads_token, ig_token]

    threads_posts_url = build_url(
        "https://graph.threads.net/v1.0/me/threads",
        {
            "fields": "id,text,timestamp,permalink",
            "limit": "10",
            "access_token": threads_token,
        },
    )
    threads_insights_url = build_url(
        "https://graph.threads.net/v1.0/me/threads_insights",
        {
            "metric": "views,likes,replies,reposts,quotes,followers_count",
            "access_token": threads_token,
        },
    )

    quoted_user_id = urllib.parse.quote(ig_user_id, safe="")
    ig_profile_url = build_url(
        f"https://graph.facebook.com/v21.0/{quoted_user_id}",
        {
            "fields": "username,followers_count,media_count",
            "access_token": ig_token,
        },
    )
    ig_media_url = build_url(
        f"https://graph.facebook.com/v21.0/{quoted_user_id}/media",
        {
            "fields": "id,caption,timestamp,permalink,like_count,comments_count",
            "limit": "10",
            "access_token": ig_token,
        },
    )

    threads_me_url = build_url(
        "https://graph.threads.net/v1.0/me",
        {"fields": "id,username", "access_token": threads_token},
    )
    keyword_search_url = build_url(
        "https://graph.threads.net/v1.0/keyword_search",
        {
            "q": "好物",
            "search_type": "RECENT",
            "fields": "id,username,permalink",
            "limit": "5",
            "access_token": threads_token,
        },
    )

    threads_posts = safe_fetch("Threads posts", threads_posts_url, secrets)
    threads_insights = safe_fetch("Threads insights", threads_insights_url, secrets)
    threads_me = safe_fetch("Threads me", threads_me_url, secrets)
    keyword_search = safe_fetch("Threads keyword search", keyword_search_url, secrets)
    replies_result = None
    posts_data = (threads_posts.get("data") or {}).get("data") if threads_posts.get("ok") else None
    if isinstance(posts_data, list) and posts_data and posts_data[0].get("id"):
        replies_url = build_url(
            f"https://graph.threads.net/v1.0/{posts_data[0]['id']}/replies",
            {"fields": "id,username", "limit": "5", "access_token": threads_token},
        )
        replies_result = safe_fetch("Threads replies", replies_url, secrets)
    ig_profile = safe_fetch("Instagram profile", ig_profile_url, secrets)
    ig_media = safe_fetch("Instagram media", ig_media_url, secrets)

    payload = sanitize(
        {
            "updated_at_taipei": datetime.now(TAIPEI).isoformat(),
            "threads": summarize_threads(threads_posts, threads_insights),
            "threads_token_check": summarize_token_check(
                threads_me, keyword_search, replies_result
            ),
            "instagram": summarize_instagram(ig_profile, ig_media),
        },
        secrets,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    OUTPUT_PATH.write_text(serialized, encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH}")
    # Keep the previous filename in sync for any existing local consumers.
    if LEGACY_OUTPUT_PATH != OUTPUT_PATH:
        LEGACY_OUTPUT_PATH.write_text(serialized, encoding="utf-8")
        print(f"Wrote {LEGACY_OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
