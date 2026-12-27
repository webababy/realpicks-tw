"""Read-only Threads token scope check.

Run in GitHub Actions with the THREADS_ACCESS_TOKEN secret set.
Prints account username and whether keyword_search / replies respond.
Never prints the token.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "")


def get(path, params):
    params = dict(params, access_token=TOKEN)
    url = "https://graph.threads.net/v1.0/" + path + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {}
        return exc.code, body


def main():
    if not TOKEN:
        print("FAIL: THREADS_ACCESS_TOKEN secret is empty")
        return 1
    ok = True

    status, me = get("me", {"fields": "id,username"})
    print(f"me: HTTP {status} username={me.get('username')}")
    if status != 200 or not me.get("username"):
        print("me error:", json.dumps(me.get("error", me), ensure_ascii=False)[:500])
        ok = False

    status, search = get("keyword_search", {
        "q": "好物", "search_type": "RECENT",
        "fields": "id,username,permalink", "limit": "5",
    })
    rows = search.get("data", []) if isinstance(search, dict) else []
    names = sorted({r.get("username") for r in rows if r.get("username")})
    print(f"keyword_search: HTTP {status} results={len(rows)} usernames={names}")
    if status != 200:
        print("keyword_search error:", json.dumps(search.get("error", search), ensure_ascii=False)[:500])
        ok = False

    status, threads = get("me/threads", {"fields": "id,permalink", "limit": "1"})
    rows = threads.get("data", []) if isinstance(threads, dict) else []
    print(f"me/threads: HTTP {status} results={len(rows)}")
    if status == 200 and rows:
        status2, replies = get(f"{rows[0]['id']}/replies", {"fields": "id,username", "limit": "5"})
        rrows = replies.get("data", []) if isinstance(replies, dict) else []
        print(f"replies: HTTP {status2} results={len(rrows)}")
        if status2 != 200:
            print("replies error:", json.dumps(replies.get("error", replies), ensure_ascii=False)[:500])
            ok = False
    elif status != 200:
        print("me/threads error:", json.dumps(threads.get("error", threads), ensure_ascii=False)[:500])
        ok = False

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
