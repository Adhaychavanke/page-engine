"""Card style bot: AI-written quotes drawn as tweet-style cards, posted as photos and short reels.

The same bot as the original StoicRise one, made shareable: everything Page-specific lives in the
Page repo (PAGE_DIR):
  page.json      settings (see below)
  style.txt      tells the AI what to write for this Page (topics, tone, hooks, format)
  caption.txt    caption under every post (first line may be replaced by a hook, see hook_captions)
  quotes.txt     queue of quotes waiting (separated by a line with only ---)
  reserve.txt    spare quotes, used only when every AI fails and the queue is nearly empty
  history.txt    every quote ever posted (never repeat, not even reworded)
  posted.json    time slots already posted
  live.txt       "yes" = post, anything else = paused
  assets/logo.jpg  round profile picture on the card
  music/         mp3 tracks for the reels, used in turn (music_state.txt remembers the last one)

page.json keys:
  style          "card"
  name, page_id  Page name and Facebook Page ID
  slots          all posting times, India time "HH:MM" (minutes 07, 22, 37 or 52)
  photo_slots    which of those are photos (the rest are reels)
  card           look of the card: name, handle, badge (true/false), reel_seconds, colours (optional)
  hook_captions  [["quote starts with", "caption first line"], ...]  (optional)
  instagram      true = also post to the linked Instagram, if there is one

Modes (env MODE): normal | test (a photo and a reel for the next 2 quotes into card_test/, nothing
posted, nothing used up) | now (post the next quote now, as the type of the nearest slot)
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import requests

from card_render import Card
from common import IST, due_slot, facebook_photo_url, post_photo, post_photo_instagram, post_reel, post_reel_instagram
from meta import resolve_tokens

DATA = Path(os.environ.get("PAGE_DIR") or Path(__file__).parent).resolve()
CFG = json.loads((DATA / "page.json").read_text(encoding="utf-8"))
NAME = CFG.get("name", "Page")
SLOTS = CFG.get("slots") or []
PHOTO_SLOTS = set(CFG.get("photo_slots") or [])
HOOKS = [tuple(h) for h in CFG.get("hook_captions", [])]

QUEUE, HISTORY, RESERVE = DATA / "quotes.txt", DATA / "history.txt", DATA / "reserve.txt"
POSTED, STYLE, CAPTION, LIVE = DATA / "posted.json", DATA / "style.txt", DATA / "caption.txt", DATA / "live.txt"
OUT, TEST_DIR = DATA / "output", DATA / "card_test"

RESERVE_BELOW = 10           # use reserve.txt only when the queue is this low
REFILL_BELOW = 60            # ask the AI for more when the queue drops below this
BATCH_SIZE = 20
SIMILARITY_LIMIT = 0.80


# ---------- quote files ----------
def read_blocks(path):
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = re.split(r"\n\s*---\s*\n", "\n" + text + "\n")
    return [re.sub(r"\n{3,}", "\n\n", b.strip()) for b in parts if b.strip()]


def write_blocks(path, blocks):
    path.write_text("\n---\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")


STOP = set("a an the of to and or but is are be you your i me my we it in on for with at as that this what who if not no so do don't can than then its it's".split())


def norm(q):
    q = q.lower().replace("\u2019", "'")
    q = re.sub(r"[^a-z0-9' ]+", " ", q)
    return re.sub(r"\s+", " ", q).strip()


class Dedup:
    """Says no to exact copies and near-copies (same key words reshuffled, or very similar wording)."""

    def __init__(self, quotes):
        self.seen = [norm(q) for q in quotes]
        self.exact = set(self.seen)

    def is_repeat(self, q):
        n = norm(q)
        if not n or n in self.exact:
            return True
        words = set(n.split())
        cw = {w for w in words if w not in STOP}
        for old in self.seen:
            ow = set(old.split())
            if len(cw) >= 3 and len(cw & {w for w in ow if w not in STOP}) / len(cw) >= 0.8:
                return True
            if len(words & ow) / max(1, len(words | ow)) < 0.4:
                continue
            if SequenceMatcher(None, n, old).ratio() >= SIMILARITY_LIMIT:
                return True
        return False

    def add(self, q):
        n = norm(q)
        self.seen.append(n)
        self.exact.add(n)


# ---------- AI quote writers (free services, tried in order; ones without a saved key are skipped) ----------
OPENAI_STYLE_SERVICES = [
    ("GitHub Models", "https://models.github.ai/inference/chat/completions", "GITHUB_TOKEN",
     ["openai/gpt-4.1-mini", "openai/gpt-4o-mini"]),
    ("Pollinations (no key)", "https://text.pollinations.ai/openai", None, [None]),
    ("Pollinations (key)", "https://gen.pollinations.ai/v1/chat/completions", "POLLINATIONS_API_KEY", [None]),
    ("Groq", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY",
     ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]),
    ("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY",
     ["meta-llama/llama-3.3-70b-instruct:free", "deepseek/deepseek-chat-v3-0324:free"]),
]
GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL"), "gemini-flash-lite-latest", "gemini-flash-latest",
                             "gemma-3-27b-it", "gemma-3-12b-it"] if m]


def build_prompt(n, avoid):
    style = STYLE.read_text(encoding="utf-8") if STYLE.exists() else ""
    recent = "\n".join(f"- {q.replace(chr(10), ' / ')}" for q in avoid[-150:])
    return f"""{style}

Write {n} NEW quotes.
Rules:
- Follow the mix of themes and formats in the style guide.
- Use empty lines between parts, like the examples (hook line, empty line, message, empty line, punchline).
- Normal quotes: about 12 to 50 words in total.
- Lists: a heading line, then up to 12 very short lines.
- Never mention specific dates or years.
- Every quote must have a different idea. Do not reword the examples or the list below.
- No hashtags, no emojis, no numbering, no quotation marks, no author names.
- Separate quotes with a line containing only ###

Already used (do NOT repeat or reword these):
{recent}
"""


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
        except requests.RequestException as e:
            print(f"{name} ({model}) did not answer: {e}")
            continue
        try:
            text = r.json()["choices"][0]["message"]["content"] or ""
            if text.strip():
                return text
        except (ValueError, KeyError, IndexError, TypeError):
            pass
        print(f"{name} ({model}) status {r.status_code}: {r.text[:150]!r}")
        if r.status_code == 429:
            time.sleep(15)
    return ""


def gemini_text(prompt):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return ""
    for model in dict.fromkeys(GEMINI_MODELS):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                r = requests.post(url, headers={"x-goog-api-key": key}, timeout=120,
                                  json={"contents": [{"parts": [{"text": prompt}]}],
                                        "generationConfig": {"temperature": 1.0}})
            except requests.RequestException as e:
                print(f"Gemini ({model}) did not answer: {e}")
                continue
            if r.status_code == 200:
                try:
                    return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
                except (ValueError, KeyError, IndexError, TypeError):
                    break
            print(f"Gemini ({model}) busy/error {r.status_code}, try {attempt + 1} of 2")
            if r.status_code in (429, 500, 503):
                time.sleep(10 * (attempt + 1))
            else:
                break
    return ""


def parse_quotes(text):
    out = []
    for block in re.split(r"\n\s*#{3,}\s*\n?", text):
        raw = [l.strip() for l in block.strip().split("\n")]
        listy = sum(bool(re.match(r"^\d+[.)]\s", l)) for l in raw if l) >= 4
        strip = r"^[\s\-\*\"\u201c]+|[\"\u201d\s]+$" if listy else r"^[\s\-\*\d\.\)\"\u201c]+|[\"\u201d\s]+$"
        lines = []
        for l in raw:
            l = re.sub(strip, "", l) if l else ""
            if l or (lines and lines[-1]):
                lines.append(l)
        while lines and not lines[-1]:
            lines.pop()
        text_lines = [l for l in lines if l]
        words = sum(len(l.split()) for l in text_lines)
        if not text_lines or "#" in block:
            continue
        normal = len(text_lines) <= 8 and 6 <= words <= 60
        listpost = len(text_lines) <= 16 and words <= 90
        if (normal or listpost) and all(len(l) <= 220 for l in text_lines):
            out.append("\n".join(lines))
    return out


def ai_quotes(n, avoid):
    prompt = build_prompt(n, avoid)
    writers = [(name, lambda p, a=(name, url, k, m): openai_style_text(*a, p))
               for name, url, k, m in OPENAI_STYLE_SERVICES]
    writers.insert(3, ("Gemini", gemini_text))
    for name, writer in writers:
        try:
            quotes = parse_quotes(writer(prompt))
        except Exception as e:
            print(f"{name} failed: {e}")
            quotes = []
        if quotes:
            print(f"{name} wrote {len(quotes)} usable quotes")
            return quotes
    print("Every AI service failed this time")
    return []


def refill(queue, history, dedup, seen_in_queue):
    """Top up the queue. Runs AFTER posting, so it can never block a post."""
    tries = 0
    while len(queue) < REFILL_BELOW and tries < 2:
        tries += 1
        try:
            new = ai_quotes(BATCH_SIZE, history + queue)
        except Exception as e:
            print("AI refill failed, carrying on:", e)
            new = []
        added = 0
        for q in new:
            if not dedup.is_repeat(q) and not seen_in_queue.is_repeat(q):
                queue.append(q)
                seen_in_queue.add(q)
                added += 1
        print(f"AI wrote {len(new)} quotes, {added} were new enough to keep")
        if not new:
            break
    if len(queue) < RESERVE_BELOW and RESERVE.exists():
        reserve = read_blocks(RESERVE)
        taken = 0
        while reserve and len(queue) < RESERVE_BELOW + 20:
            q = reserve.pop(0)
            if not dedup.is_repeat(q) and not seen_in_queue.is_repeat(q):
                queue.append(q)
                seen_in_queue.add(q)
                taken += 1
        write_blocks(RESERVE, reserve)
        if taken:
            print(f"Took {taken} quotes from reserve.txt ({len(reserve)} left there)")


def caption_for(quote, caption):
    """The quote's hook becomes the caption's first line (hook_captions in page.json); hashtags stay."""
    first, _, rest = caption.partition("\n")
    q = quote.strip().lower()
    for start, line in HOOKS:
        if q.startswith(start.lower()):
            first = line
            break
    return (first + ("\n" + rest if rest else "")).strip()


def main():
    mode = (os.environ.get("MODE") or "normal").strip().lower()
    now = datetime.now(timezone.utc)
    card = Card(DATA, dict(CFG.get("card", {}), name=CFG.get("card", {}).get("name", NAME)))
    caption = CAPTION.read_text(encoding="utf-8").strip() if CAPTION.exists() else ""

    history = read_blocks(HISTORY)
    dedup = Dedup(history)
    queue, seen_in_queue = [], Dedup([])
    for q in read_blocks(QUEUE):
        if not dedup.is_repeat(q) and not seen_in_queue.is_repeat(q):
            queue.append(q)
            seen_in_queue.add(q)

    if mode == "test":
        TEST_DIR.mkdir(exist_ok=True)
        for old in TEST_DIR.glob("*"):
            old.unlink()
        if len(queue) < 2:
            refill(queue, history, dedup, seen_in_queue)
            write_blocks(QUEUE, queue)
        state = card.music_state.read_text() if card.music_state.exists() else None
        for i, q in enumerate(queue[:2], 1):
            card.photo(q, TEST_DIR / f"photo_{i}.jpg")
            card.reel(q, TEST_DIR / f"reel_{i}.mp4")
            (TEST_DIR / f"caption_{i}.txt").write_text(caption_for(q, caption))
        for f in TEST_DIR.glob("reel_*.jpg"):
            f.unlink()
        if state is None:
            card.music_state.unlink(missing_ok=True)
        else:
            card.music_state.write_text(state)          # tests don't move the music rotation
        print(f"{NAME}: test cards saved in card_test/ - nothing was posted, {len(queue)} quotes in the queue")
        return

    if mode == "normal" and not (LIVE.exists() and LIVE.read_text().strip().lower() == "yes"):
        print("Paused: live.txt does not say yes")
        return

    posted = json.loads(POSTED.read_text()) if POSTED.exists() else []
    posted = [s for s in posted if s >= (now - timedelta(days=1)).isoformat()]
    slot = due_slot(now, SLOTS)
    if mode == "normal":
        if not slot:
            print("No slot due now")
            return
    key = slot.astimezone(timezone.utc).isoformat() if slot else None
    done = False
    try:
        if mode == "normal" and key in posted:
            print(f"The {slot:%H:%M} IST slot was already posted")
        elif not queue:
            print("Queue is empty - check the AI keys or add quotes")
        else:
            resolve_tokens(CFG)
            quote = queue.pop(0)
            OUT.mkdir(exist_ok=True)
            hhmm = f"{(slot or now.astimezone(IST)):%H:%M}"
            is_photo = hhmm in PHOTO_SLOTS
            cap = caption_for(quote, caption)
            posted_any = False
            if is_photo:
                media = card.photo(quote, OUT / "post.jpg")
                fb_id = None
                try:
                    fb_id = post_photo(media, cap).get("id")
                    print("Posted PHOTO on Facebook")
                    posted_any = True
                except Exception as e:
                    print(f"Facebook photo failed: {e}")
                if fb_id and os.environ.get("IG_TOKEN", "").strip():
                    try:
                        print(f"Posted on Instagram: {post_photo_instagram(facebook_photo_url(fb_id), cap)}")
                    except Exception as e:
                        print(f"Instagram photo failed: {e}")
            else:
                media = card.reel(quote, OUT / "post.mp4")
                try:
                    post_reel(media, cap)
                    print("Posted REEL on Facebook")
                    posted_any = True
                except Exception as e:
                    print(f"Facebook reel failed (Instagram still goes ahead): {e}")
                if os.environ.get("IG_TOKEN", "").strip():
                    try:
                        print(f"Posted on Instagram: {post_reel_instagram(media, cap)}")
                        posted_any = True
                    except Exception as e:
                        print(f"Instagram reel failed: {e}")
            if posted_any:
                history.append(quote)
                dedup.add(quote)
                if key:
                    posted.append(key)
                done = True
                print(f"{NAME}: posted -> {quote.splitlines()[0]}")
            else:
                queue.insert(0, quote)                   # nothing went out: keep the quote for next time
        refill(queue, history, dedup, seen_in_queue)
    finally:
        write_blocks(HISTORY, history)
        write_blocks(QUEUE, queue)
        POSTED.write_text(json.dumps(sorted(set(posted)), indent=0))
    print(f"Done: {'1 post' if done else 'no post'}, {len(queue)} quotes waiting")
    if mode != "normal" and not done:
        sys.exit(1)


if __name__ == "__main__":
    main()
