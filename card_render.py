"""Card style: a tweet-style quote card. Photos are 4:5, reels are 9:16 with music.

Looks exactly like StoicRise's original template. Everything that differs per Page comes from
page.json ("card" section) and the Page repo (assets/logo.jpg, music/).
"""
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ENGINE = Path(__file__).parent
FONTS = ENGINE / "fonts"

DEFAULTS = {
    "name": "Page", "handle": "@page", "badge": True,
    "photo_size": [1080, 1350], "reel_size": [1080, 1920], "reel_seconds": 6,
    "bg": [0, 0, 0], "name_color": [240, 240, 240], "handle_color": [125, 128, 132],
    "text_color": [238, 238, 238], "badge_color": [29, 155, 240],
    "bg_gradient": None,          # [top colour, bottom colour] instead of a flat background
    "bg_images": False,           # true = a random photo from assets/backgrounds/ behind the card
    "image_dim": 0.55,            # how much darker the photo is made, 0-1 (so text stays readable)
    "panel": None,                # {"color": [r,g,b], "radius": 36, "padding": 56}: the post sits on a card
    "font": "inter",              # "inter" (clean) or "serif" (EB Garamond, softer and classic)
    "avatar_color": [90, 90, 90],  # circle colour when there is no assets/logo.jpg
    # decorations (all optional)
    "align": "left",              # "left" (tweet style) or "center" (avatar on top, text centred)
    "accent": None,               # [r,g,b] colour used by the decorations below
    "punch_accent": False,        # last paragraph (the punchline) in the accent colour
    "quote_mark": False,          # a large faded quotation mark behind the text
    "glow": 0,                    # number of soft light circles in the background (0 = none)
    "stars": 0,                   # number of small stars (night-sky look)
    "frame": False,               # a thin inset border in the accent colour
    "grain": 0,                   # film grain strength 0-20 (subtle texture)
    "divider": False,             # a short accent line between the header and the text
    "text_size": 46,              # quote text size (StoicRise 46); line spacing grows with it
    "balanced_wrap": False,       # true = a line too long to fit splits into even parts (no lone last word)
}
MARGIN_X, AVATAR, NAME_SIZE, HANDLE_SIZE = 90, 118, 44, 38
QUOTE_SIZE, LINE_GAP, PARA_GAP = 46, 62, 50
FONT_NAME = str(FONTS / "Inter-SemiBold.otf")
FONT_HANDLE = str(FONTS / "Inter-Regular.otf")
FONT_TEXT = str(FONTS / "Inter-Light.otf")
FONT_SERIF = str(FONTS / "EBGaramond.ttf")


class Card:
    def __init__(self, page_dir, settings):
        self.dir = Path(page_dir)
        self.s = dict(DEFAULTS, **(settings or {}))
        self.logo = self.dir / "assets" / "logo.jpg"
        self.music = self.dir / "music"
        self.music_state = self.dir / "music_state.txt"

    def _avatar(self, size):
        s = size * 4
        if self.logo.exists():
            logo = Image.open(self.logo).convert("RGB").resize((s, s), Image.LANCZOS)
        else:
            logo = Image.new("RGB", (s, s), tuple(self.s["avatar_color"]))
            initials = "".join(w[0] for w in self.s["name"].split()[:2]).upper() or "P"
            f = ImageFont.truetype(FONT_NAME, int(s * 0.38))
            dd = ImageDraw.Draw(logo)
            w = dd.textlength(initials, font=f)
            dd.text(((s - w) / 2, s * 0.27), initials, font=f, fill=(255, 255, 255))
        mask = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, s - 1, s - 1), fill=255)
        out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        out.paste(logo, (0, 0), mask)
        return out.resize((size, size), Image.LANCZOS)

    def _background(self, W, H):
        imgs = sorted((self.dir / "assets" / "backgrounds").glob("*.jpg")) if self.s["bg_images"] else []
        if imgs:
            import random
            bg = Image.open(random.choice(imgs)).convert("RGB")
            scale = max(W / bg.width, H / bg.height)
            bg = bg.resize((int(bg.width * scale) + 1, int(bg.height * scale) + 1), Image.LANCZOS)
            l, t = (bg.width - W) // 2, (bg.height - H) // 2
            bg = bg.crop((l, t, l + W, t + H))
            return Image.blend(bg, Image.new("RGB", (W, H), (0, 0, 0)), self.s["image_dim"])
        g = self.s["bg_gradient"]
        if g:
            top, bot = g
            col = Image.new("RGB", (1, H))
            for y in range(H):
                k = y / (H - 1)
                col.putpixel((0, y), tuple(int(top[i] + (bot[i] - top[i]) * k) for i in range(3)))
            return col.resize((W, H))
        return Image.new("RGB", (W, H), tuple(self.s["bg"]))

    def _badge(self, size):
        s = size * 4
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        c, pts, n = s / 2, [], 24
        for i in range(n):
            a = 2 * math.pi * i / n - math.pi / 2
            r = s / 2 if i % 2 == 0 else s / 2 * 0.86
            pts.append((c + r * math.cos(a), c + r * math.sin(a)))
        d.polygon(pts, fill=tuple(self.s["badge_color"]))
        d.line([(s * .30, s * .52), (s * .44, s * .65), (s * .71, s * .37)],
               fill=(255, 255, 255), width=int(s * .09), joint="curve")
        return img.resize((size, size), Image.LANCZOS)

    def _wrap(self, text, font, draw, max_w):
        if not self.s.get("balanced_wrap"):
            return self._wrap_plain(text, font, draw, max_w)
        out = []
        for para in text.strip().split("\n"):
            if not para.strip():
                if out and out[-1] is not None:
                    out.append(None)
                continue
            words = para.split()
            full = draw.textlength(" ".join(words), font=font)
            if full <= max_w:
                out.append(" ".join(words))
                continue
            k = 2
            while full / k > max_w * 0.97:
                k += 1
            target = full / k
            cur = ""
            lines = []
            for w in words:
                test = (cur + " " + w).strip()
                if cur and (draw.textlength(test, font=font) > max_w or
                            (draw.textlength(cur, font=font) >= target and len(lines) < k - 1)):
                    lines.append(cur)
                    cur = w
                else:
                    cur = test
            lines.append(cur)
            out += lines
        while out and out[-1] is None:
            out.pop()
        return out

    @staticmethod
    def _wrap_plain(text, font, draw, max_w):
        out = []
        for para in text.strip().split("\n"):
            if not para.strip():
                if out and out[-1] is not None:
                    out.append(None)
                continue
            cur = ""
            for w in para.split():
                test = (cur + " " + w).strip()
                if draw.textlength(test, font=font) <= max_w:
                    cur = test
                else:
                    out.append(cur)
                    cur = w
            out.append(cur)
        while out and out[-1] is None:
            out.pop()
        return out

    def _decorate(self, img, seed):
        import random
        from PIL import ImageFilter
        W, H = img.size
        rng = random.Random(seed)
        acc = tuple(self.s["accent"] or self.s["badge_color"])
        if self.s["glow"]:                       # soft light patches in the accent colour (works on light and dark)
            mask = Image.new("L", (W, H), 0)
            dm = ImageDraw.Draw(mask)
            for _ in range(self.s["glow"]):
                r = rng.randint(W // 6, int(W / 2.5))
                x, y = rng.randint(-r // 2, W + r // 2), rng.randint(-r // 2, H + r // 2)
                dm.ellipse((x - r, y - r, x + r, y + r), fill=int(255 * rng.uniform(0.25, 0.45)))
            mask = mask.filter(ImageFilter.GaussianBlur(W // 9))
            img = Image.composite(Image.new("RGB", (W, H), acc), img, mask)
        d = ImageDraw.Draw(img)
        for _ in range(self.s["stars"]):
            x, y = rng.randint(0, W), rng.randint(0, H)
            r = rng.choice([1, 1, 1, 2, 2, 3])
            v = rng.randint(140, 255)
            d.ellipse((x - r, y - r, x + r, y + r), fill=(v, v, min(255, v + 20)))
        if self.s["frame"]:
            m = 44
            d.rounded_rectangle((m, m, W - m, H - m), radius=24, outline=acc, width=3)
        if self.s["grain"]:
            import numpy as np
            a = np.asarray(img).astype("int16")
            n = np.random.default_rng(seed).normal(0, self.s["grain"], a.shape[:2])[..., None]
            img = Image.fromarray(np.clip(a + n, 0, 255).astype("uint8"))
        return img

    def draw(self, quote, size):
        W, H = size
        seed = sum(map(ord, quote)) + W
        img = self._decorate(self._background(W, H), seed)
        d = ImageDraw.Draw(img)
        serif = self.s["font"] == "serif"
        center = self.s["align"] == "center"
        acc = tuple(self.s["accent"] or self.s["badge_color"])
        font_file = FONT_SERIF if serif else FONT_TEXT
        base = self.s["text_size"]
        k = base / QUOTE_SIZE
        qsize, gap, pgap = (base + 6, round(LINE_GAP * k) + 4, PARA_GAP) if serif else (base, round(LINE_GAP * k), round(PARA_GAP * k))
        panel = self.s["panel"]
        pad = panel.get("padding", 56) if panel else 0
        max_w = W - 2 * MARGIN_X - 2 * pad
        f_text = ImageFont.truetype(font_file, qsize)
        lines = self._wrap(quote, f_text, d, max_w)
        if len([l for l in lines if l]) > 11:            # long lists: slightly smaller text
            qsize, gap, pgap = qsize - 6, gap - 8, 28
            f_text = ImageFont.truetype(font_file, qsize)
            lines = self._wrap(quote, f_text, d, max_w)
        text_h = sum(pgap if l is None else gap for l in lines)
        head_h = (AVATAR + 24 + NAME_SIZE + HANDLE_SIZE + 20) if center else AVATAR
        div_h = 36 if self.s["divider"] else 0
        block = head_h + 40 + div_h + text_h
        top = max(80, (H - block) // 2 - 20)
        x0 = MARGIN_X + pad
        if panel:
            d.rounded_rectangle((MARGIN_X - 10, top - pad, W - MARGIN_X + 10, top + block + pad - 10),
                                radius=panel.get("radius", 36), fill=tuple(panel["color"]))
        if self.s["quote_mark"] and not center:     # big faded quote mark at the top-right of the text
            f_q = ImageFont.truetype(FONT_SERIF, 360)
            qm = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(qm).text((W - MARGIN_X - pad - 150, top + head_h - 60), "\u201d", font=f_q, fill=acc + (70,))
            img.paste(qm, (0, 0), qm)
            d = ImageDraw.Draw(img)
        f_name = ImageFont.truetype(FONT_NAME, NAME_SIZE)
        f_handle = ImageFont.truetype(FONT_HANDLE, HANDLE_SIZE)
        av = self._avatar(AVATAR)
        name = self.s["name"]
        badge = self._badge(40) if self.s["badge"] else None
        nw = d.textlength(name, font=f_name)
        if center:
            img.paste(av, ((W - AVATAR) // 2, top), av)
            total = nw + (50 if badge else 0)
            nx = (W - total) / 2
            ny = top + AVATAR + 18
            d.text((nx, ny), name, font=f_name, fill=tuple(self.s["name_color"]))
            if badge:
                img.paste(badge, (int(nx + nw + 10), ny + 5), badge)
            hw = d.textlength(self.s["handle"], font=f_handle)
            d.text(((W - hw) / 2, ny + NAME_SIZE + 12), self.s["handle"], font=f_handle, fill=tuple(self.s["handle_color"]))
        else:
            img.paste(av, (x0, top), av)
            tx = x0 + AVATAR + 22
            d.text((tx, top + 14), name, font=f_name, fill=tuple(self.s["name_color"]))
            if badge:
                img.paste(badge, (int(tx + nw + 10), top + 19), badge)
            d.text((tx, top + 66), self.s["handle"], font=f_handle, fill=tuple(self.s["handle_color"]))
        y = top + head_h + 40
        if self.s["divider"]:
            lx = W / 2 - 40 if center else x0
            d.line((lx, y, lx + 80, y), fill=acc, width=4)
            y += div_h
        last_para = max([i for i, l in enumerate(lines) if l is None], default=-1)
        for i, line in enumerate(lines):
            if line is None:
                y += pgap
                continue
            col = acc if (self.s["punch_accent"] and i > last_para and last_para >= 0) else tuple(self.s["text_color"])
            lx = (W - d.textlength(line, font=f_text)) / 2 if center else x0
            d.text((lx, y), line, font=f_text, fill=col)
            y += gap
        return img

    def photo(self, quote, out_path):
        self.draw(quote, tuple(self.s["photo_size"])).save(out_path, "JPEG", quality=95)
        return Path(out_path)

    def next_track(self):
        """Tracks in turn (1, 2, 3, 1, 2 ...) so every track is used equally."""
        tracks = sorted(self.music.glob("*.mp3")) + sorted(self.music.glob("*.m4a")) + sorted(self.music.glob("*.wav"))
        if not tracks:
            return None
        try:
            last = int(self.music_state.read_text().strip())
        except (OSError, ValueError):
            last = -1
        i = (last + 1) % len(tracks)
        self.music_state.write_text(str(i))
        return tracks[i]

    @staticmethod
    def _seamless(ff, track, need, out_wav):
        """Clean audio at least `need` seconds long: silence trimmed from both ends of the track, and a
        short track repeated with small crossfades, so there is no gap or click where it loops."""
        clean = Path(out_wav).with_name("clean.wav")
        trim = ("silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                "silenceremove=start_periods=1:start_threshold=-45dB,areverse")
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(track), "-af", trim, "-ar", "44100", "-ac", "2",
                        str(clean)], check=True)
        try:
            import wave
            with wave.open(str(clean)) as w:
                dur = w.getnframes() / w.getframerate()
        except Exception:
            dur = 0
        if dur <= 0.5:
            return track
        if dur >= need:
            return clean
        xf = 0.25
        n = 2
        while n * dur - (n - 1) * xf < need:
            n += 1
        cmd = [ff, "-y", "-loglevel", "error"]
        for _ in range(n):
            cmd += ["-i", str(clean)]
        chain, last = [], "[0:a]"
        for i in range(1, n):
            lab = f"[a{i}]"
            chain.append(f"{last}[{i}:a]acrossfade=d={xf}:c1=tri:c2=tri{lab}")
            last = lab
        cmd += ["-filter_complex", ";".join(chain), "-map", last, str(out_wav)]
        subprocess.run(cmd, check=True)
        return Path(out_wav)

    def reel(self, quote, out_path):
        out_path = Path(out_path)
        frame = out_path.with_suffix(".jpg")
        self.draw(quote, tuple(self.s["reel_size"])).save(frame, "JPEG", quality=95)
        secs = self.s["reel_seconds"]
        track = self.next_track()
        try:
            import imageio_ffmpeg
            ff = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            ff = "ffmpeg"
        if track:
            track = self._seamless(ff, track, secs + 1, out_path.with_suffix(".wav"))
        cmd = [ff, "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-i", str(frame)]
        if track:
            cmd += ["-i", str(track), "-map", "0:v", "-map", "1:a",
                    "-af", f"afade=t=in:d=0.15,afade=t=out:st={secs - 0.3}:d=0.3", "-c:a", "aac", "-b:a", "160k"]
        cmd += ["-t", str(secs), "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
                "-pix_fmt", "yuv420p", "-r", "30", "-movflags", "+faststart", str(out_path)]
        subprocess.run(cmd, check=True)
        return out_path
