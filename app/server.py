"""TV photo audio app - small web server for a random photo slideshow with radio.

Runs on the QNAP NAS in Container Station. Python standard library only;
Pillow is optional (used to shrink big photos for the TV, otherwise originals are sent).

Access: the app is open to everyone on the home network and shows only the public
shared folders (PUBLIC_SHARES). Anyone may optionally log in with their own NAS account;
the NAS itself checks the password and tells which shared folders that user may see.
The password is never stored.
"""
import base64
import hashlib
import io
import json
import os
import random
import re
import secrets
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dates  # noqa: E402  (dates.py next to this file)

try:
    from PIL import Image, ImageOps
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

PHOTO_ROOT = os.path.realpath(os.environ.get("PHOTO_ROOT", "/shares"))
DATA_DIR = os.environ.get("DATA_DIR", "/data")
PORT = int(os.environ.get("PORT", "8090"))
PUBLIC_SHARES = [x.strip() for x in os.environ.get("PUBLIC_SHARES", "Multimedia").split(",") if x.strip()]
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
SESSIONS_FILE = os.path.join(DATA_DIR, "sessions.json")
SESSION_DAYS = 365
CACHE_MAX_FILES = 400            # 200 photos + their tiny blur copies: ~100 MB in Full HD, ~300 MB in 4K
# Photo quality chosen in the settings: target size, and photos up to (long, short, bytes),
# upright, are sent unchanged. "original" = always the file as it is (not even rotated).
QUALITY = {
    "fhd": {"size": (1920, 1080), "pass": (2560, 1440, 3 * 1024 * 1024)},
    "4k": {"size": (3840, 2160), "pass": (3840, 2160, 8 * 1024 * 1024)},
    "original": None,
}
BLUR_SIZE = (48, 48)             # tiny copy; the TV stretches it into a soft blurred background
PHOTO_EXT = (".jpg", ".jpeg")
RESCAN_CHOICES = (15, 60, 360, 1440, 10080)   # minutes: 15 min, 1 h, 6 h, 1 day, 1 week
SPOTIFY_IDLE_CHOICES = (5, 15, 60, 0)          # disconnect Spotify when nobody listens (minutes, 0 = never)
DATE_SOURCES = ("folders", "exif")
CAPTIONS = ("date", "folder", "both", "none")
NO_MUSIC = {"name": "", "url": "", "none": True}   # fixed "No music" item in the music list
RADIO_API = "https://all.api.radio-browser.info"
USER_AGENT = "tv-photo-audio-app/1.10"
COOKIE = "tvpa"

# starting photo folder (relative to PHOTO_ROOT) and language; both can be changed in the app
DEFAULT_PROFILE = {"photo_dir": os.environ.get("PHOTO_DIR", "Multimedia/photo").strip("/"), "recursive": True}
DEFAULT_SETTINGS = {
    "lang": os.environ.get("DEFAULT_LANG", "cs") if os.environ.get("DEFAULT_LANG") in ("cs", "en") else "cs",
    "interval": 10,
    "rescan_minutes": 60,
    "caption": "date",            # under the photo: date / folder / both / none
    "date_source": "folders",     # photo dates from folder names, or from the photos (EXIF)
    "quality": "fhd",             # fhd / 4k / original
    "blur_bg": True,              # blurred copy of the photo behind photos that do not fill the screen
    "spotify_name": "TV Photos",
    "spotify_idle_minutes": 5,    # read by spotify.py: nobody listens this long -> disconnect Spotify
    # photo folder per user; "" = not logged in
    "profiles": {"": dict(DEFAULT_PROFILE)},
    # Preset station for new installations (more can be found in the settings):
    # Expres FM = expresfm.cz (stream address checked 2026-12-20)
    "radios": [
        {"name": "Expres FM", "url": "http://icecast8.play.cz/expres128mp3"},
        dict(NO_MUSIC),
    ],
}

lock = threading.Lock()
indexes = {}      # (photo_dir, recursive) -> {"photos", "decks", "scanned_at", "scanning", ...}
exif = dates.ExifStore(os.path.join(DATA_DIR, "exif-dates.json"))
sessions = {}     # cookie token -> {"user", "shares", "expires"}


# ---------- NAS address ----------

def default_gateway():
    """Inside the container the default gateway is the NAS itself."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if parts[1] == "00000000":
                    return socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
    except (OSError, IndexError, ValueError):
        pass
    return "127.0.0.1"


def find_nas_url():
    """The container uses the NAS network (host mode), so the NAS is 127.0.0.1;
    in a bridge network it is the default gateway."""
    for host in ("127.0.0.1", default_gateway()):
        try:
            socket.create_connection((host, 8080), timeout=2).close()
            return "http://%s:8080" % host
        except OSError:
            pass
    return "http://127.0.0.1:8080"


NAS_URL = os.environ.get("NAS_URL", "").rstrip("/") or find_nas_url()


# ---------- settings ----------

def load_settings():
    s = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        # settings from version 1.0/1.1 had one folder for everybody
        if "photo_dir" in saved and "profiles" not in saved:
            saved["profiles"] = {"": {"photo_dir": saved["photo_dir"], "recursive": saved.get("recursive", True)}}
        # up to version 1.9 the caption was on/off and showed the folder
        if "show_caption" in saved and "caption" not in saved:
            saved["caption"] = "folder" if saved["show_caption"] else "none"
        for old in ("photo_dir", "recursive", "auth_user", "auth_hash", "show_caption"):
            saved.pop(old, None)
        s.update(saved)
    except (OSError, ValueError):
        pass
    s["radios"] = fix_music(s["radios"])
    try:   # e.g. "every 3 hours" from older versions -> the nearest choice offered now
        m = int(s.get("rescan_minutes") or 60)
    except (TypeError, ValueError):
        m = 60
    s["rescan_minutes"] = min(RESCAN_CHOICES, key=lambda c: abs(c - m))
    return s


def fix_music(items):
    """Radios plus exactly one fixed "No music" item (it cannot be deleted, only moved)."""
    out, have_none = [], False
    for r in items:
        if r.get("none"):
            if not have_none:
                out.append(dict(NO_MUSIC))
                have_none = True
        else:
            out.append(r)
    if not have_none:
        out.append(dict(NO_MUSIC))
    return out


def save_settings(s):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def profile(s, user):
    p = dict(DEFAULT_PROFILE)
    p.update(s["profiles"].get(user) or s["profiles"].get("") or {})
    return p


def apply_settings(s, new, user, shares):
    """Merge changes from the settings page. Returns an error code or None."""
    if new.get("lang") in ("cs", "en"):
        s["lang"] = new["lang"]
    if new.get("caption") in CAPTIONS:
        s["caption"] = new["caption"]
    if new.get("quality") in QUALITY:
        s["quality"] = new["quality"]
    if "blur_bg" in new:
        s["blur_bg"] = bool(new["blur_bg"])
    if new.get("date_source") in DATE_SOURCES:
        s["date_source"] = new["date_source"]
    if "interval" in new:
        try:
            s["interval"] = max(3, min(600, int(new["interval"])))
        except (TypeError, ValueError):
            pass
    if "rescan_minutes" in new:
        try:
            m = int(new["rescan_minutes"])
            if m in RESCAN_CHOICES:
                s["rescan_minutes"] = m
        except (TypeError, ValueError):
            pass
    if "spotify_idle_minutes" in new:
        try:
            m = int(new["spotify_idle_minutes"])
            if m in SPOTIFY_IDLE_CHOICES:
                s["spotify_idle_minutes"] = m
        except (TypeError, ValueError):
            pass
    if "spotify_name" in new:
        s["spotify_name"] = str(new["spotify_name"]).strip()[:60] or "TV Photos"
    if "radios" in new and isinstance(new["radios"], list):
        radios = []
        for r in new["radios"][:30]:
            if r.get("none"):
                radios.append(dict(NO_MUSIC))
                continue
            name = str(r.get("name", "")).strip()[:80]
            url = str(r.get("url", "")).strip()
            if name and url.startswith(("http://", "https://")):
                radios.append({"name": name, "url": url})
        s["radios"] = fix_music(radios)
    p = profile(s, user)
    if "photo_dir" in new:
        d = str(new["photo_dir"]).strip().strip("/\\").replace("\\", "/")
        if not allowed(d, shares):
            return "folder not allowed"
        p["photo_dir"] = d
    if "recursive" in new:
        p["recursive"] = bool(new["recursive"])
    s["profiles"][user] = p
    return None


# ---------- sessions (NAS login) ----------

def load_sessions():
    try:
        with open(SESSIONS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        sessions.update({k: v for k, v in data.items() if v.get("expires", 0) > now})
    except (OSError, ValueError):
        pass


def save_sessions():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SESSIONS_FILE + ".tmp"
    with lock:
        data = dict(sessions)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, SESSIONS_FILE)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None   # handled in nas_request, so the form data is not lost


# Only for talking to our own NAS: it uses its own (self-signed) certificate.
_nas_opener = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=ssl._create_unverified_context()), _NoRedirect())
nas_base = [NAS_URL]


def nas_request(path, params):
    data = urllib.parse.urlencode(params).encode("utf-8")
    for _ in range(3):
        req = urllib.request.Request(nas_base[0] + path, data=data, headers={"User-Agent": USER_AGENT})
        try:
            with _nas_opener.open(req, timeout=15) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            if not loc:
                raise
            # e.g. "force secure connection": http://nas:8080 -> https://nas:443
            u = urllib.parse.urlparse(urllib.parse.urljoin(nas_base[0] + path, loc))
            new_base = "%s://%s" % (u.scheme, u.netloc)
            if new_base == nas_base[0]:
                raise
            print("NAS login: NAS redirects to %s, using it from now on" % new_base, flush=True)
            nas_base[0] = new_base
    raise OSError("too many redirects")


def xml_value(xml, tag):
    m = re.search(r"<%s>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (tag, tag), xml, re.S)
    return m.group(1).strip() if m else ""


def nas_login(user, password):
    """Ask the NAS whether the password is right and which shared folders the user may see.
    Returns (shares, error). The password is only passed on to the NAS, never stored."""
    try:
        xml = nas_request("/cgi-bin/authLogin.cgi", {
            "user": user, "pwd": base64.b64encode(password.encode("utf-8")).decode("ascii"),
            "serviceKey": "1", "client_app": "tv-photo-audio-app"})
    except Exception as e:
        print("NAS login: cannot reach %s: %s" % (nas_base[0], e), flush=True)
        return None, "nas unreachable"
    if xml_value(xml, "authPassed") != "1":
        if xml_value(xml, "need_2sv") == "1" or "2sv" in xml_value(xml, "errorValue").lower():
            return None, "2fa"
        return None, "wrong"
    sid = xml_value(xml, "authSid")
    try:
        tree = json.loads(nas_request("/cgi-bin/filemanager/utilRequest.cgi", {
            "func": "get_tree", "sid": sid, "is_iso": "0", "node": "share_root"}))
        shares = []
        for item in tree if isinstance(tree, list) else tree.get("datas", []):
            name = (item.get("text") or item.get("id", "").strip("/")).strip()
            if name and "/" not in name:
                shares.append(name)
    except Exception as e:
        print("NAS login: cannot list shared folders: %s" % e, flush=True)
        return None, "nas unreachable"
    finally:
        try:
            nas_request("/cgi-bin/authLogout.cgi", {"sid": sid})
        except Exception:
            pass
    print("NAS login ok for %s, shared folders: %s" % (user, ", ".join(shares)), flush=True)
    return shares, None


# ---------- paths and permissions ----------

def safe_path(rel):
    """Map a path relative to PHOTO_ROOT to a real path, refusing anything outside it."""
    rel = (rel or "").replace("\\", "/").strip("/")
    full = os.path.realpath(os.path.join(PHOTO_ROOT, rel))
    if full != PHOTO_ROOT and not full.startswith(PHOTO_ROOT + os.sep):
        return None
    return full


def allowed(rel, shares):
    """A path is allowed when its first part is one of the user's shared folders."""
    full = safe_path(rel)
    if not full or full == PHOTO_ROOT:
        return False
    top = os.path.relpath(full, PHOTO_ROOT).replace("\\", "/").split("/")[0]
    return top in shares


def hidden(name):
    # QNAP keeps thumbnails and recycle bins in .@__thumb, @Recycle, .streams ...
    return name.startswith(".") or name.startswith("@") or name.startswith("#")


# ---------- photo index ----------

def scan(photo_dir, recursive):
    base = safe_path(photo_dir)
    found = []
    if base and os.path.isdir(base):
        if recursive:
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if not hidden(d)]
                for f in files:
                    if f.lower().endswith(PHOTO_EXT) and not hidden(f):
                        found.append(os.path.relpath(os.path.join(root, f), PHOTO_ROOT).replace("\\", "/"))
        else:
            for f in os.listdir(base):
                p = os.path.join(base, f)
                if f.lower().endswith(PHOTO_EXT) and not hidden(f) and os.path.isfile(p):
                    found.append(os.path.relpath(p, PHOTO_ROOT).replace("\\", "/"))
    return found


def get_index(photo_dir, recursive, force=False):
    s = load_settings()
    key = (photo_dir, bool(recursive))
    max_age = int(s.get("rescan_minutes") or 60) * 60
    with lock:
        idx = indexes.setdefault(key, {"photos": [], "folders": 0, "decks": {}, "scanned_at": 0, "scanning": False})
        fresh = idx["scanned_at"] and time.time() - idx["scanned_at"] < max_age
        if (fresh and not force) or idx["scanning"]:
            return idx
        idx["scanning"] = True
    try:
        photos = scan(photo_dir, recursive)
    finally:
        with lock:
            idx["scanning"] = False
    with lock:
        idx.update(photos=photos, folders=len({os.path.dirname(x) for x in photos}), decks={},
                   scanned_at=time.time(), dates=None, dates_key=None, stats=None, today={})
        if len(indexes) > 6:   # forget folders nobody uses any more
            for k in sorted(indexes, key=lambda k: indexes[k]["scanned_at"])[:-6]:
                indexes.pop(k, None)
    print("indexed %d photos in %s (recursive=%s)" % (len(photos), photo_dir, recursive), flush=True)
    if s.get("date_source") == "exif":
        exif.read_missing(photos, PHOTO_ROOT)
    return idx


def index_dates(idx, source):
    """Date of every photo in the index (recomputed when new EXIF dates arrive)."""
    key = (source, exif.version if source == "exif" else 0, idx["scanned_at"])
    with lock:
        if idx.get("dates_key") == key and idx.get("dates") is not None:
            return idx["dates"]
        photos = list(idx["photos"])
    d = dates.photo_dates(photos, source, exif)
    with lock:
        if idx["scanned_at"] == key[2]:
            idx.update(dates=d, dates_key=key, decks={}, today={})
    return d


def today_pool(idx, source, md):
    """Photos taken on this day (month, day) in earlier years: (indexes, window in days)."""
    d = index_dates(idx, source)
    with lock:
        key = (idx.get("dates_key"), md)
        hit = idx.setdefault("today", {}).get(key)
    if hit is None:
        hit = dates.on_this_day(d, md)
        with lock:
            idx["today"][key] = hit
    return hit


def parse_md(text):
    """'12-21' -> (12, 21). The TV sends its own date, so "today" follows the TV's clock."""
    try:
        m, d = (int(x) for x in str(text).split("-")[:2])
        if dates._date(2000, m, d):
            return m, d
    except ValueError:
        pass
    t = time.localtime()
    return t.tm_mon, t.tm_mday


def next_photo(photo_dir, recursive, sel, source):
    """sel: ("random",), ("today", (month, day)) or ("year", 2019). Returns (path, date label)."""
    idx = get_index(photo_dir, recursive)
    if not idx["photos"]:
        return None
    d = index_dates(idx, source)
    with lock:
        deck = idx["decks"].get(sel)
    if not deck:
        if sel[0] == "today":
            pool = today_pool(idx, source, sel[1])[0]
        elif sel[0] == "year":
            pool = dates.of_year(d, sel[1])
        else:
            pool = list(range(len(d)))
        if not pool:
            return None
        deck = list(pool)
        random.shuffle(deck)
    with lock:
        i = deck.pop()
        idx["decks"][sel] = deck
        if i >= len(idx["photos"]) or i >= len(d):
            return None
        return idx["photos"][i], dates.label(d[i])


def date_info(idx, source, md, base):
    """For the menu and the settings: years, "on this day", folder recognition, EXIF progress."""
    d = index_dates(idx, source)
    pool, window = today_pool(idx, source, md)
    with lock:
        stats = idx.get("stats")
        photos = idx["photos"]
    if stats is None:
        stats = dates.folder_stats(photos, base)
        with lock:
            idx["stats"] = stats
    return {"years": dates.years(d), "today_count": len(pool), "today_window": window,
            "folder_stats": stats,
            "exif": {"known": exif.known(photos), "total": len(photos), "running": exif.running}}


# ---------- photo delivery ----------

def prune_cache():
    try:
        files = [os.path.join(CACHE_DIR, f) for f in os.listdir(CACHE_DIR)]
    except OSError:
        return
    if len(files) <= CACHE_MAX_FILES:
        return
    files.sort(key=lambda p: os.path.getmtime(p))
    for p in files[: len(files) - CACHE_MAX_FILES]:
        try:
            os.remove(p)
        except OSError:
            pass


def read_file(full):
    with open(full, "rb") as f:
        return f.read()


def photo_bytes(full, quality="fhd", blur=False):
    """Small upright photos go out unchanged; big or rotated ones are shrunk and cached.
    blur=True: a tiny copy for the blurred background. None when it cannot be made."""
    q = QUALITY.get(quality, QUALITY["fhd"])
    if not HAVE_PIL:
        return None if blur else read_file(full)
    if q is None and not blur:
        return read_file(full)      # "original": the file exactly as it is
    st = os.stat(full)
    variant = "blur" if blur else quality
    key = hashlib.sha1(("%s|%d|%d|%s" % (full, st.st_size, int(st.st_mtime), variant)).encode("utf-8")).hexdigest()
    cached = os.path.join(CACHE_DIR, key + ".jpg")
    if os.path.exists(cached):
        os.utime(cached)
        return read_file(cached)
    with Image.open(full) as im:   # reads only the header so far
        w, h = im.size
        try:
            orientation = im.getexif().get(0x0112, 1)
        except Exception:
            orientation = 1
        size = BLUR_SIZE if blur else q["size"]
        if not blur:
            plong, pshort, pbytes = q["pass"]
            if orientation in (0, 1) and max(w, h) <= plong and min(w, h) <= pshort and st.st_size <= pbytes:
                return read_file(full)
        im.draft("RGB", size)   # fast JPEG downscale while decoding
        im = ImageOps.exif_transpose(im)  # the old TV browser ignores the EXIF rotation flag
        im = im.convert("RGB")
        im.thumbnail(size)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=70 if blur else 85)
    data = buf.getvalue()
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(cached + ".tmp", "wb") as f:
        f.write(data)
    os.replace(cached + ".tmp", cached)
    if random.random() < 0.1:
        prune_cache()
    return data


# ---------- radio-browser ----------

def radio_search(q, limit=15):
    params = {"name": q, "limit": 40, "hidebroken": "true", "order": "votes", "reverse": "true"}
    url = RADIO_API + "/json/stations/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=10) as r:
        rows = json.load(r)
    out = []
    for st in rows:
        if st.get("hls") in (1, "1"):
            continue  # the TV browser plays plain streams more reliably
        u = st.get("url_resolved") or st.get("url")
        if not u:
            continue
        out.append({"name": st.get("name", "").strip(), "url": u, "country": st.get("countrycode", ""),
                    "codec": st.get("codec", ""), "bitrate": st.get("bitrate", 0)})
        if len(out) >= limit:
            break
    return out


# ---------- HTTP ----------

MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
        ".ico": "image/x-icon"}


class Handler(BaseHTTPRequestHandler):
    server_version = "tv-photo-audio-app"

    def log_message(self, fmt, *args):
        pass  # keep the container log quiet

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if not ctype.startswith("image/") else "private, max-age=3600")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def token(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        return c[COOKIE].value if COOKIE in c else None

    def who(self):
        """Returns (user, shares). Not logged in = ("", public shares)."""
        t = self.token()
        with lock:
            sess = sessions.get(t) if t else None
        if sess and sess.get("expires", 0) > time.time():
            shares = list(dict.fromkeys(list(sess["shares"]) + PUBLIC_SHARES))
            return sess["user"], shares
        return "", list(PUBLIC_SHARES)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = u.path
        try:
            if path == "/":
                path = "/index.html"
            user, shares = self.who()
            s = load_settings()
            if path == "/api/lang":
                return self.send(200, {"lang": s.get("lang", "cs")})
            if path == "/api/settings":
                p = profile(s, user)
                out = {k: v for k, v in s.items() if k != "profiles"}
                out.update(p)
                out.update(user=user, shares=[x for x in shares if os.path.isdir(os.path.join(PHOTO_ROOT, x))])
                if allowed(p["photo_dir"], shares):
                    idx = get_index(p["photo_dir"], p["recursive"])
                    out["photo_count"] = len(idx["photos"])
                    out["folder_count"] = idx.get("folders", 0)
                    out["scanned_at"] = idx.get("scanned_at", 0)   # for "last / next search for new photos"
                    out["scanning"] = bool(idx.get("scanning"))
                    out.update(date_info(idx, s.get("date_source", "folders"), parse_md(q.get("md", [""])[0]), p["photo_dir"]))
                else:
                    out["photo_count"] = 0
                    out["folder_count"] = 0
                    out["folder_not_allowed"] = True
                return self.send(200, out)
            if path == "/api/next":
                p = profile(s, user)
                mode = q.get("mode", ["random"])[0]
                sel = ("random",)
                if mode == "today":
                    sel = ("today", parse_md(q.get("md", [""])[0]))
                elif mode == "year":
                    try:
                        sel = ("year", int(q.get("year", ["0"])[0]))
                    except ValueError:
                        pass
                got = (next_photo(p["photo_dir"], p["recursive"], sel, s.get("date_source", "folders"))
                       if allowed(p["photo_dir"], shares) else None)
                if not got:
                    return self.send(404, {"error": "no photos"})
                item, when = got
                return self.send(200, {"path": item, "folder": os.path.basename(os.path.dirname(item)), "date": when})
            if path == "/api/folders":
                rel = q.get("path", [""])[0].strip("/")
                if not rel:   # top level: only the shared folders this user may see
                    names = sorted(x for x in shares if os.path.isdir(os.path.join(PHOTO_ROOT, x)))
                    return self.send(200, {"path": "", "folders": names})
                full = safe_path(rel)
                if not allowed(rel, shares) or not os.path.isdir(full):
                    return self.send(404, {"error": "folder not found"})
                dirs = sorted(d for d in os.listdir(full) if not hidden(d) and os.path.isdir(os.path.join(full, d)))
                return self.send(200, {"path": os.path.relpath(full, PHOTO_ROOT).replace("\\", "/"), "folders": dirs})
            if path == "/api/radio/search":
                term = q.get("q", [""])[0].strip()
                if len(term) < 2:
                    return self.send(200, [])
                try:
                    return self.send(200, radio_search(term))
                except Exception as e:
                    return self.send(502, {"error": "radio database unavailable", "detail": str(e)})
            if path == "/photo":
                rel = q.get("p", [""])[0]
                full = safe_path(rel)
                if (not full or not allowed(rel, shares) or not os.path.isfile(full)
                        or not full.lower().endswith(PHOTO_EXT)):
                    return self.send(404, {"error": "photo not found"})
                quality = q.get("q", [s.get("quality", "fhd")])[0]
                data = photo_bytes(full, quality, blur=q.get("blur", [""])[0] == "1")
                if data is None:
                    return self.send(404, {"error": "no blurred copy (Pillow missing)"})
                return self.send(200, data, "image/jpeg")
            # static files
            fname = os.path.normpath(os.path.join(STATIC_DIR, path.lstrip("/")))
            if fname.startswith(STATIC_DIR + os.sep) and os.path.isfile(fname):
                return self.send(200, read_file(fname), MIME.get(os.path.splitext(fname)[1], "application/octet-stream"))
            return self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            print("error on %s: %s" % (self.path, e), flush=True)
            try:
                self.send(500, {"error": str(e)})
            except Exception:
                pass

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/login":
                data = self.read_json()
                user = str(data.get("user", "")).strip()
                if not user:
                    return self.send(400, {"error": "wrong"})
                shares, err = nas_login(user, str(data.get("password", "")))
                if err:
                    if err == "wrong":
                        time.sleep(1.5)   # slow down password guessing
                    return self.send(401, {"error": err})
                t = secrets.token_hex(24)
                with lock:
                    sessions[t] = {"user": user, "shares": shares, "expires": time.time() + SESSION_DAYS * 86400}
                save_sessions()
                cookie = "%s=%s; Max-Age=%d; Path=/; HttpOnly; SameSite=Lax" % (COOKIE, t, SESSION_DAYS * 86400)
                return self.send(200, {"ok": True, "user": user}, extra={"Set-Cookie": cookie})
            if path == "/api/logout":
                t = self.token()
                with lock:
                    sessions.pop(t, None)
                save_sessions()
                return self.send(200, {"ok": True}, extra={"Set-Cookie": "%s=; Max-Age=0; Path=/" % COOKIE})
            if path == "/api/settings":
                user, shares = self.who()
                s = load_settings()
                old = profile(s, user)
                err = apply_settings(s, self.read_json(), user, shares)
                if err:
                    return self.send(403, {"error": err})
                save_settings(s)
                new = profile(s, user)
                if s.get("date_source") == "exif":   # read photo dates that are still missing
                    idx = indexes.get((new["photo_dir"], bool(new["recursive"])))
                    if idx and idx["photos"]:
                        exif.read_missing(idx["photos"], PHOTO_ROOT)
                if (new["photo_dir"], new["recursive"]) != (old["photo_dir"], old["recursive"]):
                    threading.Thread(target=get_index, args=(new["photo_dir"], new["recursive"]),
                                     kwargs={"force": True}, daemon=True).start()
                return self.send(200, {"ok": True})
            if path == "/api/rescan":          # "Search for new photos now" in the settings
                user, shares = self.who()
                p = profile(load_settings(), user)
                if not allowed(p["photo_dir"], shares):
                    return self.send(403, {"error": "folder not allowed"})
                threading.Thread(target=get_index, args=(p["photo_dir"], p["recursive"]),
                                 kwargs={"force": True}, daemon=True).start()
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "not found"})
        except ValueError:
            return self.send(400, {"error": "bad request"})


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    os.makedirs(CACHE_DIR, exist_ok=True)
    prune_cache()
    load_sessions()
    print("tv-photo-audio-app on port %d, photos root %s, public: %s, NAS login via %s, Pillow=%s"
          % (PORT, PHOTO_ROOT, ", ".join(PUBLIC_SHARES), NAS_URL, HAVE_PIL), flush=True)
    s = load_settings()
    p = profile(s, "")
    threading.Thread(target=get_index, args=(p["photo_dir"], p["recursive"]), daemon=True).start()
    if os.environ.get("SPOTIFY", "1") != "0":
        threading.Thread(target=run_spotify, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


def run_spotify():
    """Spotify receiver (spotify.py) runs next to the photo server in the same container."""
    import subprocess
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spotify.py")
    while True:
        code = subprocess.call([sys.executable, "-u", script])
        print("Spotify receiver stopped (code %s), restarting in 30 s" % code, flush=True)
        time.sleep(30)


if __name__ == "__main__":
    main()
