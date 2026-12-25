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
    "gemini-3.5-flash-lite:generateContent"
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
    parser.add_argument(
        "--topic",
        default="",
        choices=["", *TOPIC_BY_ID.keys()],
        help="Dry-run only: force one topic id instead of the rotation.",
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


TOPIC_BANK: tuple[dict[str, Any], ...] = (
    {
        "id": "rental_appliance",
        "name": "租屋家電踩雷與二選一",
        "angles": (
            "除濕機跟小型乾衣機只能買一台，租屋沒陽台的人先買哪個",
            "烘鞋機到底值不值得買，還是塞報紙、放除濕機旁邊就夠",
            "晚上睡覺用電熱毯還是開暖氣，哪個比較不後悔",
            "小型乾衣機烘完衣服會不會有怪味、很皺，買之前最該問的一件事",
        ),
        "keywords": ("除濕", "乾衣", "烘衣", "烘鞋", "電熱毯", "暖氣", "晾"),
        "fallbacks": (
            "租屋沒陽台，除濕機跟小型乾衣機只能買一台的話，我會選乾衣機。除濕機是讓房間不潮，衣服該不乾還是不乾。\n你們家是先買哪一台？",
            "烘鞋機我本來覺得是智商稅，鞋子塞報紙就好。結果淋一場雨回來，報紙換了兩輪隔天鞋墊還是濕的。\n有買烘鞋機的，真的差很多嗎？",
            "電熱毯跟暖氣只能留一個，我選電熱毯。暖氣開整晚隔天看電費會心痛，電熱毯至少只暖被窩那一塊。\n但電熱毯睡到一半熱醒的人也不少，你們是哪派？",
        ),
    },
    {
        "id": "scooter_commute",
        "name": "機車通勤避坑",
        "angles": (
            "防風手套太厚，等紅燈滑不動手機，每次都要整隻脫掉",
            "雨衣穿了脖子、袖口還是進水，到底是雨衣問題還是穿法問題",
            "安全帽鏡片一起霧前面就看不清楚，防霧片到底有沒有用",
            "冬天騎車手把套跟手套，裝一個就夠還是兩個都要",
        ),
        "keywords": ("騎車", "機車", "手套", "雨衣", "安全帽", "鏡片", "手把"),
        "fallbacks": (
            "防風手套買太厚的下場，就是等紅燈想看導航完全滑不動，只能整隻脫掉，脫完手指直接凍僵。\n有人找到真的戴著也能滑手機的嗎？",
            "雨衣明明穿了，騎到公司脖子跟袖口還是濕一片，裡面的毛衣也跟著潮。\n是我雨衣買太短，還是大家都會遇到這種事？",
            "安全帽鏡片一起霧，前面整片白掉，只能開一條縫讓風吹進來，冷風直接灌眼睛。\n貼防霧片的人來說說，到底撐不撐得過一整個冬天？",
        ),
    },
    {
        "id": "charging_desk",
        "name": "3C 充電與桌面耗材",
        "angles": (
            "便宜充電線用沒幾個月，接頭就開始接觸不良要喬角度",
            "多孔快充頭寫的總瓦數很高，插兩個裝置就一起變慢",
            "充電線越買越長還是越買越短，桌上一堆線到底怎麼收",
            "行動電源放包包一段時間就沒電，是不是根本沒在用也會耗電",
        ),
        "keywords": ("充電", "快充", "傳輸線", "行動電源", "插座", "桌面"),
        "fallbacks": (
            "便宜充電線大概都撐不到半年，接頭那邊開始接觸不良，要喬一個角度才充得進去。\n你們有用超過一年都沒壞的平價線嗎？",
            "多孔快充頭包裝寫總瓦數很高，結果手機跟耳機一起插，兩個都變慢充。\n買之前要看單孔輸出這件事，是不是很多人跟我一樣後來才知道？",
            "桌上充電線越收越多，短的不夠長、長的又纏成一團，最後每條都在那邊卡灰塵。\n你們是固定一條放桌上，還是出門就拔走？",
        ),
    },
    {
        "id": "cheap_vs_once",
        "name": "小資省錢 vs 買貴一次到位",
        "angles": (
            "哪些日常用品買百元的就夠，哪些買便宜一定後悔",
            "雨傘買便宜的用幾次就翻掉，貴的又常常忘在店裡",
            "延長線、拖鞋這種小東西，省錢買跟多花一點差在哪",
            "為了省錢買了一堆替代品，最後反而花更多的經驗",
        ),
        "keywords": ("便宜", "百元", "後悔", "省錢", "一次到位", "雨傘", "延長線"),
        "fallbacks": (
            "我的結論是消耗品買便宜的就好，但每天會用到、壞掉會很煩的東西不要省。充電線跟雨傘我就是省錯地方。\n你們有哪個東西是買便宜後悔到現在的？",
            "雨傘買便宜的，颱風天翻一次骨架就歪了。可是買好一點的，又很容易忘在便利商店。\n所以雨傘到底該買便宜一直換，還是買一支用很久？",
            "延長線我以前都挑最便宜的，後來才發現插孔鬆到插頭輕輕一碰就掉。\n這種每天在用的小東西，你們會多花一點買，還是壞了再換？",
        ),
    },
)
TOPIC_BY_ID = {topic["id"]: topic for topic in TOPIC_BANK}

AI_SLOP_MARKERS = (
    "脆友",
    "大家覺得呢",
    "推薦給你",
    "推薦給大家",
    "讓我們",
    "不僅",
    "總而言之",
    "值得一提",
    "在這個",
    "冬天好冷",
    "小編",
    "快來",
    "一起來",
    "你是否",
    "不容錯過",
    "必備神器",
    "好物",
)
SIMPLIFIED_CHARS = set("这们个说还没为对时会过来开关点问题让从实现样应经与东车电买卖见长门问间头发现觉认识请谢欢吗么后里")


def infer_topic_id(entry: dict[str, Any]) -> str:
    topic = entry.get("topic")
    if isinstance(topic, str) and topic in TOPIC_BY_ID:
        return topic
    text = entry.get("text")
    if not isinstance(text, str):
        return ""
    best_id = ""
    best_hits = 0
    for candidate in TOPIC_BANK:
        hits = sum(1 for word in candidate["keywords"] if word in text)
        if hits > best_hits:
            best_id = candidate["id"]
            best_hits = hits
    return best_id


def choose_topic(
    recent_entries: list[dict[str, Any]],
    forced_topic: str = "",
) -> tuple[dict[str, Any], str]:
    """Pick the next topic in rotation, never the same topic as the previous post."""
    if forced_topic:
        if forced_topic not in TOPIC_BY_ID:
            raise RuntimeError(f"Unknown topic: {forced_topic}")
        topic = TOPIC_BY_ID[forced_topic]
    else:
        order = [topic["id"] for topic in TOPIC_BANK]
        last_id = ""
        for entry in reversed(recent_entries):
            last_id = infer_topic_id(entry)
            if last_id:
                break
        if last_id:
            next_index = (order.index(last_id) + 1) % len(order)
        else:
            next_index = datetime.now(TAIPEI).toordinal() % len(order)
        topic = TOPIC_BY_ID[order[next_index]]

    used_texts = [
        entry.get("text", "") for entry in recent_entries if isinstance(entry.get("text"), str)
    ]
    angles = list(topic["angles"])
    fresh = [angle for angle in angles if not any(angle[:6] in text for text in used_texts)]
    pool = fresh or angles
    same_topic_count = sum(1 for entry in recent_entries if infer_topic_id(entry) == topic["id"])
    angle = pool[same_topic_count % len(pool)]
    return topic, angle


def recent_angles_block(entries: list[dict[str, Any]]) -> str:
    texts: list[str] = []
    for entry in entries:
        text = entry.get("text")
        if isinstance(text, str) and text.strip():
            texts.append(text.strip().replace("\n", " "))
    if not texts:
        return "（目前沒有近期貼文。）"
    numbered = [f"{index}. {text}" for index, text in enumerate(texts, start=1)]
    return "\n".join(numbered)


def build_prompt(
    recent_entries: list[dict[str, Any]],
    topic: dict[str, Any],
    angle: str,
) -> str:
    recent_block = recent_angles_block(recent_entries)
    examples = "\n".join(f"- {item}" for item in topic["fallbacks"][:2])
    return f"""你是住在台灣的一般上班族，在 Threads 上隨手發一則自己的生活吐槽或疑問。不是小編，不是賣東西的帳號。

這次的主題分類：{topic["name"]}
這次要寫的具體角度：{angle}

寫法：
- 繁體中文（台灣用語），2 到 4 句，全篇 120 字以內
- 像真人打字：可以有口語、可以有一點情緒，但不要演
- 要有明確的二選一、反直覺的看法，或一個很具體的踩雷細節，讓看到的人想回一句自己的經驗
- 最後一句是一個具體的問句，問對方的經驗或選擇
- 可以換行，但不要條列

禁止：
- 不要放任何網址、連結、hashtag、價格、品牌或型號
- 不要推銷、不要叫人去買、不要提到商品清單
- 不要用「脆友」「脆友們」「大家覺得呢」「推薦給你」「你是否」「讓我們」「不僅」「冬天好冷」這類小編或 AI 口吻
- 不要用「大家好」開頭，不要加表情符號，不要加免責聲明
- 不要寫成「冬天好冷，推薦你買○○」這種購物推薦

語氣參考（不要照抄）：
{examples}

近期已發過的貼文（不要重複同樣的情境或句子）：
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
    for marker in AI_SLOP_MARKERS:
        if marker in text:
            problems.append(f"AI or editor tone: {marker}")
            break
    if len(text) > 160:
        problems.append("longer than 160 characters")
    if re.search(r"[🌀-🫿☀-➿]", text):
        problems.append("contains emoji")
    if re.search(r"(^|\n)\s*(?:[-*•]|\d+[.、)])", text):
        problems.append("contains a list")
    return problems


def too_similar_to_recent(text: str, recent_entries: list[dict[str, Any]]) -> bool:
    def grams(value: str) -> set[str]:
        compact = re.sub(r"\s+", "", value)
        return {compact[i : i + 3] for i in range(max(len(compact) - 2, 0))}

    current = grams(text)
    if not current:
        return False
    for entry in recent_entries:
        previous = entry.get("text")
        if not isinstance(previous, str):
            continue
        other = grams(previous)
        if not other:
            continue
        overlap = len(current & other) / len(current | other)
        if overlap >= 0.35:
            return True
    return False


def generate_post(
    gemini_key: str,
    openrouter_key: str,
    prompt: str,
    secrets: list[str],
    recent_entries: list[dict[str, Any]] | None = None,
    fallbacks: tuple[str, ...] = (),
) -> str:
    recent_entries = recent_entries or []
    errors: list[str] = []

    def try_providers(active_prompt: str) -> str | None:
        if gemini_key:
            try:
                print("Trying Gemini gemini-3.5-flash-lite...")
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
    if not problems and too_similar_to_recent(text, recent_entries):
        problems.append("too similar to a recent post")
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
    if not retry_problems and too_similar_to_recent(retry_text, recent_entries):
        retry_problems.append("too similar to a recent post")
    if not retry_problems:
        return retry_text

    print(
        "Retry still failed validation: " + "; ".join(retry_problems),
        file=sys.stderr,
    )
    for fallback in fallbacks:
        if not validate_post(fallback) and not too_similar_to_recent(fallback, recent_entries):
            print("Using a prepared post for this topic instead.", file=sys.stderr)
            return fallback
    raise RuntimeError(
        "Generated post still failed validation: " + "; ".join(retry_problems)
    )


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

    if args.topic and not args.dry_run:
        print("--topic is only allowed together with --dry-run.", file=sys.stderr)
        return 2

    recent_entries = read_recent_posts(LOG_PATH)
    topic, angle = choose_topic(recent_entries, args.topic)
    print(f"Topic: {topic['id']} ({topic['name']}) | angle: {angle}")
    prompt = build_prompt(recent_entries, topic, angle)

    try:
        text = generate_post(
            gemini_key,
            openrouter_key,
            prompt,
            secrets,
            recent_entries=recent_entries,
            fallbacks=tuple(topic["fallbacks"]),
        )
    except Exception as exc:
        print(redact(f"Failed to generate Threads post: {exc}", secrets), file=sys.stderr)
        fallback = next(
            (
                item
                for item in topic["fallbacks"]
                if not validate_post(item) and not too_similar_to_recent(item, recent_entries)
            ),
            "",
        )
        if not fallback:
            return 1
        print("Generation failed; using a prepared post for this topic.", file=sys.stderr)
        text = fallback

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
        "topic": topic["id"],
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
