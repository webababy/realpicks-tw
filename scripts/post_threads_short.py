#!/usr/bin/env python3
"""Generate and publish one short Threads pain-point post."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TAIPEI = timezone(timedelta(hours=8))
LOG_PATH = Path("data/threads_short_log.jsonl")
RECENT_POST_LIMIT = 15
USER_AGENT = "realpicks-tw-threads-short/1.0"
REQUEST_TIMEOUT_SECONDS = 45
PUBLISH_WAIT_SECONDS = 2
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash-lite:generateContent"
)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
THREADS_CREATE_URL = "https://graph.threads.net/v1.0/me/threads"
THREADS_PUBLISH_URL = "https://graph.threads.net/v1.0/me/threads_publish"
THREADS_TEXT_LIMIT = 500

ROBOTIC_OPENERS = (
    "大家好",
    "你是否也",
    "你是否曾經",
    "哈囉大家好",
    "嗨大家好",
)
DISCLAIMER_MARKERS = (
    "僅供參考",
    "本文僅供",
    "以上純屬",
    "免責聲明",
    "業配",
    "廣告合作",
    "合作邀約",
)
SALESY_MARKERS = (
    "立即購買",
    "限時優惠",
    "下單",
    "點擊連結",
    "點我購買",
    "團購",
    "折扣碼",
    "優惠碼",
    "私訊購買",
    "連結在主頁",
    "主頁連結",
)
URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)
HASHTAG_RE = re.compile(r"#\S+")
PRICE_RE = re.compile(
    r"(NT\$|NTD|\$\s*\d|\d+\s*元|\d+\s*塊|\d+\s*萬元|只要\s*\d)",
    re.IGNORECASE,
)
MODEL_RE = re.compile(
    r"\b(?:iPhone|iPad|AirPods|MacBook|Galaxy|Pixel|Dyson|Xiaomi|Switch)\b",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(r"[。！？!?]+")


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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate and publish one short Threads pain-point post."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print the post without calling Threads or writing the log.",
    )
    return parser.parse_args(argv)


def read_recent_posts(path: Path, limit: int = RECENT_POST_LIMIT) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    entries: list[dict[str, Any]] = []
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"Warning: could not read {path}: {exc}", file=sys.stderr)
        return []

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries[-limit:]


def recent_angles_block(entries: list[dict[str, Any]]) -> str:
    texts: list[str] = []
    for entry in entries:
        text = entry.get("text")
        if isinstance(text, str) and text.strip():
            texts.append(text.strip())
    if not texts:
        return "（目前沒有近期貼文，可自由選一個日常痛點角度。）"
    numbered = [f"{index}. {text}" for index, text in enumerate(texts, start=1)]
    return "\n".join(numbered)


def build_prompt(recent_entries: list[dict[str, Any]]) -> str:
    recent_block = recent_angles_block(recent_entries)
    return f"""你是 @realpicks.tw 的日常觀察帳號，用台灣人口語寫一則超短 Threads。

任務：只產出 1 則貼文正文，不要標題、不要前言、不要解釋。

主題只能從下面選一個，並換成還沒用過的具體生活片刻：
- 台灣冬天通勤（等車、騎車、捷運月台、外套口袋、手腳冰冷）
- 北部陰雨潮濕（衣服晾不乾、地板黏、傘骨壞、室內悶）
- 小套房租屋（收納不夠、曬衣、插座不夠、隔音、空間擠）
- 日常省錢但不談價格（外食份量、重複買消耗品、忘記關電、通勤花費習慣）

寫作規則（必須全部遵守）：
- 繁體中文（zh-Hant-TW），2 到 4 句，像朋友隨口抱怨或碎念
- 最後一句必須是自然的開放式問句，邀請別人回覆自己的經驗
- ZERO prices：不要出現任何價格、金額、元、塊、NT$、折扣
- ZERO product model names：不要出現任何品牌或產品型號
- ZERO URLs/links：不要出現網址或連結
- ZERO salesy tone：不要推銷、不要導購、不要叫人去買
- ZERO hashtags：不要使用 # 或任何 hashtag
- ZERO disclaimers：不要加免責、廣告聲明、僅供參考
- ZERO robotic openers：不要用「大家好」「你是否也...」這類開場
- 不要條列、不要表情符號堆疊、不要自稱小編

近期已發過的貼文（do not repeat these angles，請換主題或換生活片刻）：
{recent_block}

只輸出貼文正文。"""


def request_json(
    url: str,
    secrets: list[str],
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> Any:
    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(
        url,
        data=body,
        headers=request_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8")
            if not raw.strip():
                return {}
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        detail = err_body or str(exc.reason)
        raise RuntimeError(redact(f"HTTP {exc.code}: {detail}", secrets)) from None
    except Exception as exc:
        raise RuntimeError(redact(str(exc), secrets)) from None


def extract_gemini_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise RuntimeError("Gemini response was not a JSON object.")
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("Gemini response did not include candidates.")
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content") if isinstance(first, dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list):
        raise RuntimeError("Gemini response did not include text parts.")
    chunks: list[str] = []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            chunks.append(part["text"])
    text = "".join(chunks).strip()
    if not text:
        raise RuntimeError("Gemini returned empty text.")
    return text


def extract_openrouter_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise RuntimeError("OpenRouter response was not a JSON object.")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("OpenRouter response did not include choices.")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                chunks.append(part["text"])
            elif isinstance(part, str):
                chunks.append(part)
        text = "".join(chunks).strip()
        if text:
            return text
    raise RuntimeError("OpenRouter returned empty text.")


def call_gemini(api_key: str, prompt: str, secrets: list[str]) -> str:
    url = f"{GEMINI_URL}?{urllib.parse.urlencode({'key': api_key})}"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.9,
            "maxOutputTokens": 256,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    response = request_json(
        url,
        secrets,
        method="POST",
        headers={"Content-Type": "application/json"},
        body=body,
    )
    return extract_gemini_text(response)


def call_openrouter(api_key: str, prompt: str, secrets: list[str]) -> str:
    payload = {
        "model": "openrouter/free",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.9,
        "max_tokens": 256,
    }
    body = json.dumps(payload).encode("utf-8")
    response = request_json(
        OPENROUTER_URL,
        secrets,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": "https://webababy.github.io/realpicks-tw/",
            "X-Title": "realpicks-tw",
        },
        body=body,
    )
    return extract_openrouter_text(response)


def clean_generated_text(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:\w+)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip().strip("「」\"'")
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return ""
    # Drop a short label line such as「貼文：」if the model adds one.
    if len(lines) > 1 and len(lines[0]) <= 8 and lines[0].endswith(("：", ":")):
        lines = lines[1:]
    return "\n".join(lines).strip()


def sentence_count(text: str) -> int:
    parts = [part.strip() for part in SENTENCE_SPLIT_RE.split(text) if part.strip()]
    if parts:
        return len(parts)
    return 1 if text.strip() else 0


def validate_post(text: str) -> list[str]:
    problems: list[str] = []
    if not text:
        problems.append("empty text")
        return problems
    if len(text) > THREADS_TEXT_LIMIT:
        problems.append(f"longer than {THREADS_TEXT_LIMIT} characters")
    count = sentence_count(text)
    if count > 4:
        problems.append(f"sentence count {count} is outside 2-4")
    elif count < 2:
        # Some drafts use commas instead of full stops; accept a short question post.
        if not (20 <= len(text) <= 180 and re.search(r"[？?]\s*$", text)):
            problems.append(f"sentence count {count} is outside 2-4")
    if not re.search(r"[？?]\s*$", text):
        problems.append("does not end with an open question")
    if URL_RE.search(text):
        problems.append("contains a URL or link")
    if HASHTAG_RE.search(text) or "#" in text:
        problems.append("contains a hashtag")
    if PRICE_RE.search(text):
        problems.append("contains a price")
    if MODEL_RE.search(text):
        problems.append("contains a product model name")
    for opener in ROBOTIC_OPENERS:
        if text.startswith(opener):
            problems.append(f"robotic opener: {opener}")
            break
    for marker in DISCLAIMER_MARKERS:
        if marker in text:
            problems.append(f"disclaimer or promo marker: {marker}")
            break
    for marker in SALESY_MARKERS:
        if marker in text:
            problems.append(f"salesy tone: {marker}")
            break
    return problems


def generate_post(
    gemini_key: str,
    openrouter_key: str,
    prompt: str,
    secrets: list[str],
) -> str:
    errors: list[str] = []

    def try_providers(active_prompt: str) -> str | None:
        if gemini_key:
            try:
                print("Trying Gemini gemini-2.5-flash-lite...")
                return call_gemini(gemini_key, active_prompt, secrets)
            except Exception as exc:
                message = redact(str(exc), secrets)
                errors.append(f"Gemini failed: {message}")
                print(f"Warning: Gemini failed: {message}", file=sys.stderr)
        if openrouter_key:
            try:
                print("Trying OpenRouter openrouter/free...")
                return call_openrouter(openrouter_key, active_prompt, secrets)
            except Exception as exc:
                message = redact(str(exc), secrets)
                errors.append(f"OpenRouter failed: {message}")
                print(f"Warning: OpenRouter failed: {message}", file=sys.stderr)
        return None

    raw = try_providers(prompt)
    if raw is None:
        raise RuntimeError("; ".join(errors) or "No LLM provider produced a post.")

    text = clean_generated_text(raw)
    problems = validate_post(text)
    if not problems:
        return text

    print(
        "Generated post failed validation; retrying once: " + "; ".join(problems),
        file=sys.stderr,
    )
    retry_prompt = (
        prompt
        + "\n\n上一稿不合格，原因："
        + "；".join(problems)
        + "。請重寫一則完全符合規則的貼文，只輸出正文。"
    )
    raw_retry = try_providers(retry_prompt)
    if raw_retry is None:
        raise RuntimeError("; ".join(errors) or "Retry failed to produce a post.")
    retry_text = clean_generated_text(raw_retry)
    retry_problems = validate_post(retry_text)
    if retry_problems:
        raise RuntimeError(
            "Generated post still failed validation: " + "; ".join(retry_problems)
        )
    return retry_text


def threads_form_post(url: str, fields: dict[str, str], secrets: list[str]) -> Any:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    return request_json(
        url,
        secrets,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=body,
    )


def publish_threads_post(text: str, access_token: str, secrets: list[str]) -> dict[str, str]:
    created = threads_form_post(
        THREADS_CREATE_URL,
        {
            "media_type": "TEXT",
            "text": text,
            "access_token": access_token,
        },
        secrets,
    )
    creation_id = created.get("id") if isinstance(created, dict) else None
    if not creation_id:
        raise RuntimeError("Threads create container response did not include id.")

    time.sleep(PUBLISH_WAIT_SECONDS)

    published = threads_form_post(
        THREADS_PUBLISH_URL,
        {
            "creation_id": str(creation_id),
            "access_token": access_token,
        },
        secrets,
    )
    post_id = published.get("id") if isinstance(published, dict) else None
    if not post_id:
        raise RuntimeError("Threads publish response did not include id.")

    details_url = (
        f"https://graph.threads.net/v1.0/{urllib.parse.quote(str(post_id), safe='')}"
        f"?{urllib.parse.urlencode({'fields': 'id,permalink,timestamp', 'access_token': access_token})}"
    )
    details = request_json(details_url, secrets)
    if not isinstance(details, dict):
        details = {}

    permalink = details.get("permalink")
    timestamp = details.get("timestamp")
    return {
        "post_id": str(details.get("id") or post_id),
        "permalink": str(permalink) if permalink else "",
        "timestamp": str(timestamp) if timestamp else datetime.now(TAIPEI).isoformat(),
    }


def append_log(path: Path, entry: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    threads_token = env_value("THREADS_ACCESS_TOKEN")
    gemini_key = env_value("GEMINI_API_KEY")
    openrouter_key = env_value("OPENROUTER_API_KEY")
    secrets = [value for value in (threads_token, gemini_key, openrouter_key) if value]

    if not gemini_key and not openrouter_key:
        print(
            "GEMINI_API_KEY and OPENROUTER_API_KEY are both missing; "
            "skipping Threads short post."
        )
        return 0

    if not args.dry_run and not threads_token:
        print("THREADS_ACCESS_TOKEN is missing; skipping Threads short post.")
        return 0

    recent_entries = read_recent_posts(LOG_PATH)
    prompt = build_prompt(recent_entries)

    try:
        text = generate_post(gemini_key, openrouter_key, prompt, secrets)
    except Exception as exc:
        print(redact(f"Failed to generate Threads post: {exc}", secrets), file=sys.stderr)
        return 1

    print(text)

    if args.dry_run:
        print("Dry run: skipped Threads publish and log update.")
        return 0

    try:
        published = publish_threads_post(text, threads_token, secrets)
    except Exception as exc:
        print(redact(f"Failed to publish Threads post: {exc}", secrets), file=sys.stderr)
        return 1

    entry = {
        "timestamp": published["timestamp"],
        "text": text,
        "post_id": published["post_id"],
        "permalink": published["permalink"],
    }
    append_log(LOG_PATH, entry)
    permalink = published["permalink"] or published["post_id"]
    print(f"Published Threads post: {permalink}")
    print(f"Appended {LOG_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
