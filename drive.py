"""Read link-shared Google Drive folders with a free API key (GOOGLE_API_KEY)."""
import os
import time
from pathlib import Path

import requests

API = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"


class Blocked(RuntimeError):
    """Google's anti-bot page ("Sorry...") - stop for now and try again next run."""


_creds = None


def _auth():
    """Signed-in access with the service account (GOOGLE_SERVICE_ACCOUNT secret) when it is set,
    otherwise the plain API key. Signed-in downloads are not hit by Google's anti-bot block."""
    global _creds
    sa = os.environ.get("GOOGLE_SERVICE_ACCOUNT", "").strip()
    if sa:
        if _creds is None:
            import json
            from google.oauth2 import service_account
            _creds = service_account.Credentials.from_service_account_info(
                json.loads(sa), scopes=["https://www.googleapis.com/auth/drive.readonly"])
        if not _creds.valid:
            from google.auth.transport.requests import Request
            _creds.refresh(Request())
        return {"Authorization": f"Bearer {_creds.token}"}, {}
    key = os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError("Neither GOOGLE_SERVICE_ACCOUNT nor GOOGLE_API_KEY secret is set")
    return {}, {"key": key}


def list_folder(folder_id, recursive=True, path=""):
    """Every file under a folder: dicts with id, name, mimeType, size, createdTime, folder (sub-path)."""
    out, token = [], None
    while True:
        hdr, auth = _auth()
        params = {"q": f"'{folder_id}' in parents and trashed=false", "pageSize": 1000, **auth,
                  "fields": "nextPageToken,files(id,name,mimeType,size,createdTime,modifiedTime)",
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if token:
            params["pageToken"] = token
        for attempt in range(4):
            r = requests.get(API, params=params, headers=hdr, timeout=60)
            if r.status_code == 200:
                break
            print(f"Drive list error {r.status_code}: {r.text[:200]}")
            time.sleep(5 * (attempt + 1))
        r.raise_for_status()
        data = r.json()
        for f in data.get("files", []):
            if f["mimeType"] == FOLDER:
                if recursive:
                    out += list_folder(f["id"], True, f"{path}/{f['name']}".strip("/"))
            else:
                f["folder"] = path
                out.append(f)
        token = data.get("nextPageToken")
        if not token:
            return out


def subfolders(folder_id):
    hdr, auth = _auth()
    params = {"q": f"'{folder_id}' in parents and trashed=false and mimeType='{FOLDER}'",
              "fields": "files(id,name)", "pageSize": 100, **auth}
    r = requests.get(API, params=params, headers=hdr, timeout=60)
    r.raise_for_status()
    return {f["name"].strip().lower(): f["id"] for f in r.json().get("files", [])}


def download(file_id, dest):
    dest = Path(dest)
    last = ""
    for attempt in range(4):
        try:
            hdr, auth = _auth()
            with requests.get(f"{API}/{file_id}", params={"alt": "media", **auth}, headers=hdr,
                              stream=True, timeout=300) as r:
                if r.status_code != 200:
                    body = r.text[:300]
                    if r.status_code == 403 and "<html" in body.lower():
                        raise Blocked("Google's anti-bot block (403 Sorry page)")
                    raise RuntimeError(f"Drive download {r.status_code}: {body[:200]}")
                with open(dest, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            return dest
        except Blocked:
            raise                                   # no point retrying now - the next run tries again
        except Exception as e:
            print(f"Download failed ({attempt + 1}/4): {e}")
            last = str(e)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"Could not download {file_id}: {last[:250]}")
