# page-engine

Shared code for every Page. Page repos load this repo on every run, so a change here reaches all
Pages using that style at once. Test changes on one Page (Run workflow, mode test) before relying on them.

Two reel styles; each Page picks one with "style" in its page.json:
- montage (default): old-money beat-cut reels from Drive clips  -> reel_bot.py, make_reel.py, drive.py
- card: tweet-style quote cards as photos and short reels      -> card_bot.py, card_render.py

Shared: due.py (quick "is a post due?" check, no packages), common.py (posting, time slots),
meta.py (tokens: META_TOKEN preferred, or FB_PAGE_TOKEN + IG_TOKEN), fonts/.
Templates: montage-template and card-template.
