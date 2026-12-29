"""Build one beat-cut reel from tagged shots.

make_reel(shots, audio, text, out, used_orders) -> list of pieces used
"""
import json, random, subprocess, hashlib, tempfile, os
import numpy as np
import librosa
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1080, 1920
_HERE = os.path.dirname(os.path.abspath(__file__))
FONT = next((p for p in (os.path.join(_HERE, "fonts", "EBGaramond.ttf"), os.path.join(_HERE, "EBGaramond.ttf"))
             if os.path.exists(p)), os.path.join(_HERE, "EBGaramond.ttf"))   # main folder or fonts/
TEXT_SIZE = 58
TEXT_Y = 0.52          # centre of the text, as a share of the height (just below middle)
MIN_PIECE = 0.45       # beats closer than this are merged (every 2nd beat)
MAX_PIECE = 2.2


def beat_pieces(audio, max_len):
    """Cut lengths that land exactly on the beats of the track."""
    y, sr = librosa.load(audio, sr=22050, mono=True, duration=max_len)
    _, beats = librosa.beat.beat_track(y=y, sr=sr, units="time", trim=False)
    beats = [0.0] + [b for b in beats if b > 0.15]
    dur = min(len(y) / sr, max_len)
    marks, last = [0.0], 0.0
    for b in beats[1:]:
        if b - last >= MIN_PIECE:
            marks.append(b); last = b
    # long gaps (slow tracks) are kept as they are, up to MAX_PIECE
    out = []
    for a, b in zip(marks, marks[1:] + [dur]):
        while b - a > MAX_PIECE:
            out.append(MAX_PIECE); a += MAX_PIECE
        if b - a >= 0.2:
            out.append(round(b - a, 3))
    return out, dur


# Share of each reel per category. Fewer "men" shots: the audience prefers cars, places, yachts and details.
CAT_SHARE = {"men": 0.15, "cars": 0.25, "houses": 0.25, "jets": 0.20, "details": 0.15}


def plan_categories(shots, n, rng):
    """Spread n pieces over the categories by CAT_SHARE (only categories that have shots)."""
    cats = [c for c in CAT_SHARE if any(s.get("cat") == c for s in shots)] or \
        sorted({s.get("cat", "any") for s in shots})
    share = {c: CAT_SHARE.get(c, 0.2) for c in cats}
    tot = sum(share.values())
    exact = {c: n * share[c] / tot for c in cats}
    plan = [c for c in cats for _ in range(int(exact[c]))]
    for c in sorted(cats, key=lambda c: exact[c] - int(exact[c]), reverse=True)[:n - len(plan)]:
        plan.append(c)
    rng.shuffle(plan)
    for _ in range(50):                                    # avoid same category back to back
        bad = [i for i in range(1, n) if plan[i] == plan[i - 1]]
        if not bad:
            break
        i = bad[0]; j = rng.randrange(n); plan[i], plan[j] = plan[j], plan[i]
    return plan


def pick_shots(shots, pieces, rng, used_orders, max_per_file=2):
    """One shot per piece, categories balanced, max 2 pieces per file, order never reused."""
    for _ in range(300):
        plan = plan_categories(shots, len(pieces), rng)
        chosen, used, per_file = [], set(), {}
        for need, cat in zip(pieces, plan):
            ok = lambda s: (s["len"] >= need and id(s) not in used
                            and per_file.get(s["file"], 0) < max_per_file
                            and (not chosen or s["file"] != chosen[-1][0]["file"]))
            pool = [s for s in shots if s.get("cat", "any") == cat and ok(s)] or \
                   [s for s in shots if ok(s)]                 # fall back if a category runs dry
            if not pool:
                break
            s = rng.choices(pool, weights=[x.get("w", 1) for x in pool])[0]; used.add(id(s)); per_file[s["file"]] = per_file.get(s["file"], 0) + 1
            start = round(rng.uniform(s["start"], s["end"] - need), 2)
            chosen.append((s, start, need))
        if len(chosen) < len(pieces):
            max_per_file += 1                                   # small folders: relax the cap
            continue
        key = hashlib.sha1("|".join(f'{c[0]["file"]}@{c[0]["start"]}' for c in chosen).encode()).hexdigest()[:16]
        if key not in used_orders:
            used_orders.add(key)
            return chosen, key
    raise RuntimeError("not enough suitable shots for this track")


CAPS_SIZE = 60          # one/two-word ALL CAPS lines (MAFIA, RICH)
CAPS_SPACING = 0.18     # extra space between letters, as a share of the font size


def text_layer(text, path):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0)); sd = ImageDraw.Draw(shadow)
    caps = text.isupper() and len(text.split()) <= 2
    if caps:
        font = ImageFont.truetype(FONT, CAPS_SIZE)
        gap = CAPS_SIZE * CAPS_SPACING
        widths = [d.textlength(ch, font=font) for ch in text]
        total = sum(widths) + gap * (len(text) - 1)
        x, y = (W - total) / 2, int(H * TEXT_Y - CAPS_SIZE * 0.6)
        for ch, w in zip(text, widths):
            sd.text((x + 2, y + 3), ch, font=font, fill=(0, 0, 0, 170))
            d.text((x, y), ch, font=font, fill=(255, 255, 255, 255))
            x += w + gap
    else:
        font = ImageFont.truetype(FONT, TEXT_SIZE)
        words, lines, cur = text.split(), [], ""
        for w in words:                      # wrap to ~85% width
            t = (cur + " " + w).strip()
            if d.textlength(t, font=font) > W * 0.85 and cur:
                lines.append(cur); cur = w
            else:
                cur = t
        lines.append(cur)
        lh = int(TEXT_SIZE * 1.25)
        y0 = int(H * TEXT_Y - lh * len(lines) / 2)
        for i, ln in enumerate(lines):
            x = (W - d.textlength(ln, font=font)) / 2
            sd.text((x + 2, y0 + i * lh + 3), ln, font=font, fill=(0, 0, 0, 170))
            d.text((x, y0 + i * lh), ln, font=font, fill=(255, 255, 255, 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(4))
    Image.alpha_composite(shadow, img).save(path)


def render(chosen, audio, texts, out, paths):
    """chosen = [(shot, start, length)], paths = {shot file id: local video path}.
    texts = one line for the whole reel, or two lines (first half / second half)."""
    if isinstance(texts, str):
        texts = [texts]
    tmp = tempfile.mkdtemp()
    overlays = []
    for k, t in enumerate(texts[:2]):
        p = os.path.join(tmp, f"text{k}.png"); text_layer(t, p); overlays.append(p)
    inputs, filt = [], []
    for i, (s, start, need) in enumerate(chosen):
        inputs += ["-ss", str(start), "-t", str(need), "-i", paths[s["file"]]]
        filt.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={W}:{H},fps=30,setsar=1,format=yuv420p,trim=duration={need},setpts=PTS-STARTPTS[v{i}]")
    n = len(chosen)
    total = round(sum(c[2] for c in chosen), 3)
    filt.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[cat]")
    if len(overlays) == 1:
        filt.append(f"[cat][{n}:v]overlay=0:0[outv]")
    else:                                   # switch text at the cut closest to the middle
        acc, half = 0.0, total / 2
        cuts = []
        for c in chosen:
            acc += c[2]; cuts.append(acc)
        sw = min(cuts[:-1] or [half], key=lambda x: abs(x - half))
        filt.append(f"[cat][{n}:v]overlay=0:0:enable='lt(t,{sw:.3f})'[o1]")
        filt.append(f"[o1][{n + 1}:v]overlay=0:0:enable='gte(t,{sw:.3f})'[outv]")
    ins = []
    for p in overlays:
        ins += ["-i", p]
    a_idx = n + len(overlays)
    cmd = (["ffmpeg", "-v", "error", "-y"] + inputs + ins + ["-i", audio,
           "-filter_complex", ";".join(filt), "-map", "[outv]", "-map", f"{a_idx}:a",
           "-t", str(total), "-af", f"afade=t=out:st={max(total - 0.4, 0)}:d=0.4",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out])
    subprocess.run(cmd, check=True)
    return total


def make_reel(shots, audio, text, out, used_orders, max_len=15.0, seed=None):
    """Local helper (used for the samples): shots[i]["file"] is already a local path."""
    rng = random.Random(seed)
    pieces, dur = beat_pieces(audio, max_len)
    chosen, key = pick_shots(shots, pieces, rng, used_orders)
    render(chosen, audio, text, out, {s["file"]: s["file"] for s, _, _ in chosen})
    return [{"file": s["file"], "from": st, "len": nd} for s, st, nd in chosen], key
