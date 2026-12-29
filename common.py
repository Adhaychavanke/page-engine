"""Shared pieces for the MoneyyRefined bots: free AI text writers, repeat checker,
Facebook posting and time slots."""
import os
import re
import time
from datetime import timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import requests

HERE = Path(__file__).parent
GRAPH = "https://graph.facebook.com/v23.0"
IST = timezone(timedelta(hours=5, minutes=30))
CATCH_UP_MINUTES = 75          # a slot GitHub ran late for still gets posted within this time

# ---------- free AI text writers, tried in order (ones without a saved key are skipped) ----------
OPENAI_STYLE_SERVICES = [
    ("Pollinations (no key)", "https://text.pollinations.ai/openai", None, [None]),
    ("Pollinations (key)", "https://gen.pollinations.ai/v1/chat/completions", "POLLINATIONS_API_KEY", [None]),
    ("Groq", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY",
     ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]),
    ("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY",
     ["meta-llama/llama-3.3-70b-instruct:free", "deepseek/deepseek-chat-v3-0324:free"]),
]
GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL"), "gemini-flash-lite-latest", "gemini-flash-latest",
                             "gemma-3-27b-it", "gemma-3-12b-it"] if m]


def openai_style_text(name, url, key_env, models, prompt):
    headers = {"Content-Type": "application/json"}
    if key_env:
        key = os.environ.get(key_env)
        if not key:
            return ""
        headers["Authorization"] = f"Bearer {key}"
    for model in models:
        try:
            body = {"temperature": 1.0, "messages": [{"role": "user", "content": prompt}]}
            if model:
                body["model"] = model
            r = requests.post(url, headers=headers, timeout=120, json=body)
            text = r.json()["choices"][0]["message"]["content"] or ""
            if text.strip():
                return text
        except Exception as e:
            print(f"{name} ({model}) failed: {str(e)[:150]}")
            continue
        if r.status_code == 429:
            time.sleep(15)
    return ""


def gemini_text(prompt, image_parts=None):
    """Gemini; image_parts = list of (mime, base64) for looking at pictures."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return ""
    parts = [{"text": prompt}] + [{"inline_data": {"mime_type": m, "data": d}} for m, d in (image_parts or [])]
    for model in dict.fromkeys(GEMINI_MODELS):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                r = requests.post(url, headers={"x-goog-api-key": key}, timeout=120,
                                  json={"contents": [{"parts": parts}], "generationConfig": {"temperature": 1.0}})
            except requests.RequestException as e:
                print(f"Gemini ({model}) did not answer: {e}")
                continue
            if r.status_code == 200:
                try:
                    return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
                except Exception:
                    break
            print(f"Gemini ({model}) error {r.status_code}, try {attempt + 1} of 2")
            if r.status_code in (429, 500, 503):
                time.sleep(10 * (attempt + 1))
            else:
                break
    return ""


def ai_text(prompt, parse):
    """Ask each free AI in turn until one gives an answer `parse` accepts (non-empty list)."""
    writers = [("Gemini", gemini_text)] + [
        (name, lambda p, a=(name, url, k, m): openai_style_text(*a, p)) for name, url, k, m in OPENAI_STYLE_SERVICES]
    for name, writer in writers:
        try:
            items = parse(writer(prompt) or "")
        except Exception as e:
            print(f"{name} failed: {e}")
            items = []
        if items:
            print(f"{name} gave {len(items)} usable items")
            return items
    print("Every AI text service failed this time")
    return []


# ---------- never repeat ----------
STOP = set("a an the of to and or but is are be you your i me my we it in on for with at as that this what who".split())


def norm(q):
    q = q.lower().replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", q)).strip()


class Dedup:
    def __init__(self, items, limit=0.80):
        self.seen = [norm(q) for q in items]
        self.exact = set(self.seen)
        self.limit = limit

    def is_repeat(self, q):
        n = norm(q)
        if not n or n in self.exact:
            return True
        words = set(n.split())
        cw = words - STOP
        for old in self.seen:
            ow = set(old.split())
            if len(cw) >= 3 and len(cw & (ow - STOP)) / len(cw) >= 0.8:
                return True
            if len(words & ow) / max(1, len(words | ow)) >= 0.4 and SequenceMatcher(None, n, old).ratio() >= self.limit:
                return True
        return False

    def add(self, q):
        n = norm(q)
        self.seen.append(n)
        self.exact.add(n)


# ---------- time slots ----------
def due_slot(now, slot_times):
    """The most recent slot (\"HH:MM\" India time) that is due now or a little late."""
    ist = now.astimezone(IST)
    today = ist.replace(hour=0, minute=0, second=0, microsecond=0)
    mins = [int(t[:2]) * 60 + int(t[3:]) for t in slot_times]
    cands = [today + timedelta(days=d, minutes=m) for d in (-1, 0) for m in mins]
    due = [c for c in cands if c <= ist + timedelta(minutes=5) and ist - c <= timedelta(minutes=CATCH_UP_MINUTES)]
    return max(due) if due else None


# ---------- Facebook ----------
def post_photo(image, caption):
    page_id, token = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
    with open(image, "rb") as f:
        r = requests.post(f"{GRAPH}/{page_id}/photos", data={"message": caption, "access_token": token},
                          files={"source": ("post.jpg", f, "image/jpeg")}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook error: {r.text}")
    return r.json()


def post_reel(video, caption):
    """Publish a Reel on the Page (start, upload, finish)."""
    page_id, token = os.environ["FB_PAGE_ID"], os.environ["FB_PAGE_TOKEN"]
    r = requests.post(f"{GRAPH}/{page_id}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Facebook reel start error: {r.text}")
    video_id = r.json()["video_id"]
    upload_url = r.json().get("upload_url") or f"https://rupload.facebook.com/video-upload/v23.0/{video_id}"
    data = Path(video).read_bytes()
    u = requests.post(upload_url, data=data, timeout=300,
                      headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))})
    if u.status_code != 200:
        raise RuntimeError(f"Facebook reel upload error: {u.text}")
    f = requests.post(f"{GRAPH}/{page_id}/video_reels", timeout=120,
                      data={"upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                            "description": caption, "access_token": token})
    if f.status_code != 200:
        raise RuntimeError(f"Facebook reel finish error: {f.text}")
    return video_id


def post_reel_instagram(video, caption):
    """Post a Reel on the Instagram account linked to the Page (needs IG_TOKEN).
    Uploads the file directly (resumable upload), waits for processing, publishes. Returns the link."""
    import time as _t
    token, page = os.environ.get("IG_TOKEN", "").strip(), os.environ["FB_PAGE_ID"]
    if not token:
        raise RuntimeError("IG_TOKEN secret is missing")
    acct = requests.get(f"{GRAPH}/{page}", timeout=60, params={
        "fields": "instagram_business_account", "access_token": token}).json().get("instagram_business_account")
    if not acct:
        raise RuntimeError("No Instagram account linked to the Page")
    ig = acct["id"]
    r = requests.post(f"{GRAPH}/{ig}/media", timeout=60, data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption,
        "share_to_feed": "true", "access_token": token})
    if r.status_code != 200:
        raise RuntimeError(f"Instagram container error: {r.text[:300]}")
    cid = r.json()["id"]
    uri = r.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/v23.0/{cid}"
    data = Path(video).read_bytes()
    u = requests.post(uri, data=data, timeout=300, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))})
    if u.status_code != 200:
        raise RuntimeError(f"Instagram upload error: {u.text[:300]}")
    st = {}
    for _ in range(40):
        st = requests.get(f"{GRAPH}/{cid}", timeout=60,
                          params={"fields": "status_code,status", "access_token": token}).json()
        if st.get("status_code") in ("FINISHED", "ERROR", "EXPIRED"):
            break
        _t.sleep(10)
    if st.get("status_code") != "FINISHED":
        raise RuntimeError(f"Instagram processing failed: {st}")
    p = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=60, data={"creation_id": cid, "access_token": token})
    if p.status_code != 200:
        raise RuntimeError(f"Instagram publish error: {p.text[:300]}")
    mid = p.json()["id"]
    return requests.get(f"{GRAPH}/{mid}", timeout=60,
                        params={"fields": "permalink", "access_token": token}).json().get("permalink", mid)


def post_photo_instagram(image_url, caption):
    """Post a photo on the linked Instagram account. Instagram fetches the picture from image_url
    (we pass the Facebook copy's link, so no extra hosting is needed). Returns the post link."""
    import time as _t
    token, page = os.environ.get("IG_TOKEN", "").strip(), os.environ["FB_PAGE_ID"]
    if not token:
        raise RuntimeError("IG_TOKEN secret is missing")
    acct = requests.get(f"{GRAPH}/{page}", timeout=60, params={
        "fields": "instagram_business_account", "access_token": token}).json().get("instagram_business_account")
    if not acct:
        raise RuntimeError("No Instagram account linked to the Page")
    ig = acct["id"]
    r = requests.post(f"{GRAPH}/{ig}/media", timeout=60,
                      data={"image_url": image_url, "caption": caption, "access_token": token})
    if r.status_code != 200:
        raise RuntimeError(f"Instagram container error: {r.text[:300]}")
    cid = r.json()["id"]
    for _ in range(12):
        st = requests.get(f"{GRAPH}/{cid}", timeout=60,
                          params={"fields": "status_code", "access_token": token}).json()
        if st.get("status_code") in ("FINISHED", "ERROR", "EXPIRED", None):
            break
        _t.sleep(5)
    p = requests.post(f"{GRAPH}/{ig}/media_publish", timeout=60, data={"creation_id": cid, "access_token": token})
    if p.status_code != 200:
        raise RuntimeError(f"Instagram publish error: {p.text[:300]}")
    mid = p.json()["id"]
    return requests.get(f"{GRAPH}/{mid}", timeout=60,
                        params={"fields": "permalink", "access_token": token}).json().get("permalink", mid)


def facebook_photo_url(photo_id):
    """Full-size link of a photo already posted on the Page."""
    r = requests.get(f"{GRAPH}/{photo_id}", timeout=60,
                     params={"fields": "images", "access_token": os.environ["FB_PAGE_TOKEN"]})
    imgs = r.json().get("images") or []
    if not imgs:
        raise RuntimeError(f"Could not get the photo link: {r.text[:200]}")
    return max(imgs, key=lambda i: i.get("width", 0))["source"]
