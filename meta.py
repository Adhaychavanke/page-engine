"""Facebook/Instagram access for a Page: from the Meta System User token (META_TOKEN, preferred)
or from a Page token secret (FB_PAGE_TOKEN, plus optional IG_TOKEN)."""
import os

import requests

from common import GRAPH


def resolve_tokens(cfg):
    """Sets FB_PAGE_ID, FB_PAGE_TOKEN and IG_TOKEN for the posting functions in common.py."""
    os.environ["FB_PAGE_ID"] = os.environ.get("FB_PAGE_ID") or str(cfg["page_id"])
    meta = os.environ.get("META_TOKEN", "").strip()
    if not os.environ.get("FB_PAGE_TOKEN", "").strip():
        if not meta:
            raise RuntimeError("No META_TOKEN or FB_PAGE_TOKEN secret available")
        r = requests.get(f"{GRAPH}/{os.environ['FB_PAGE_ID']}", timeout=60,
                         params={"fields": "access_token,instagram_business_account", "access_token": meta})
        d = r.json()
        if "access_token" not in d:
            raise RuntimeError(f"META_TOKEN can't open this Page (is it assigned to the System User?): {r.text[:300]}")
        os.environ["FB_PAGE_TOKEN"] = d["access_token"]
        if d.get("instagram_business_account") and not os.environ.get("IG_TOKEN", "").strip():
            os.environ["IG_TOKEN"] = d["access_token"]
    if not cfg.get("instagram", True):
        os.environ["IG_TOKEN"] = ""
