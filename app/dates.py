"""TV photo audio app - when was a photo taken.

Two sources (chosen in the settings, section "Photo dates"):
  folders  the date is guessed from the folder names (fast, works at once)
  exif     the date stored in the photo itself (DateTimeOriginal); read once for every photo
           and kept in data/exif-dates.json. A photo without one uses its folder date.

Folder names: year = 4 digits 1900-2099, month = 1-12 or a Czech/English name, day = 1-31.
The order of month and day is learned from the folders where it is clear (a number above 12
must be a day). Ranges like 2019_08_15-16, 2019_08_15-09_01 or 2026_12_28-01_01 (ends next year) are understood. Subfolders take
the date of the nearest parent folder with a date. Python standard library only.
"""
import datetime
import json
import os
import re
import struct
import threading
import time
import unicodedata

# ---------- month names ----------

_MONTHS = {
    1: "leden ledna jan january januar", 2: "unor unora feb february februar",
    3: "brezen brezna mar march marz", 4: "duben dubna apr april",
    5: "kveten kvetna may mai", 6: "cerven cervna jun june juni",
    7: "cervenec cervence jul july juli", 8: "srpen srpna aug august",
    9: "zari sep sept september", 10: "rijen rijna oct october okt oktober",
    11: "listopad listopadu nov november", 12: "prosinec prosince dec december dez dezember",
}
MONTH_WORDS = {w: m for m, words in _MONTHS.items() for w in words.split()}

_TOKEN = re.compile(r"\d+|[^\W\d_]+", re.U)
_GAP_OK = re.compile(r"^[\s._,/\-]*$")


def _plain(word):
    """lowercase without diacritics: 'Srpna' -> 'srpna', 'září' -> 'zari'"""
    return "".join(c for c in unicodedata.normalize("NFD", word.lower()) if not unicodedata.combining(c))


def tokens(name):
    """The first run of date-like tokens in a folder name: ('y', 2019), ('n', 8), ('m', 8)."""
    out, last_end = [], None
    for mt in _TOKEN.finditer(name):
        txt = mt.group(0)
        if txt.isdigit():
            if len(txt) == 4 and 1900 <= int(txt) <= 2099:
                tok = ("y", int(txt))
            elif len(txt) <= 2:
                tok = ("n", int(txt))
            else:
                tok = None
        else:
            m = MONTH_WORDS.get(_plain(txt))
            tok = ("m", m) if m else None
        if tok is None:
            if out:
                break            # the date part ended (text like "Chorvatsko" follows)
            last_end = mt.end()
            continue
        if out and not _GAP_OK.match(name[last_end:mt.start()]):
            break
        out.append(tok)
        last_end = mt.end()
        if len(out) >= 8:
            break
    return out


def _md(a, b, pref):
    """Which of two tokens is the month and which the day. Returns (month, day) or None."""
    if a[0] == "m" and b[0] != "m":
        return a[1], b[1]
    if b[0] == "m" and a[0] != "m":
        return b[1], a[1]
    if a[1] > 12 and b[1] <= 12:
        return b[1], a[1]
    if b[1] > 12 and a[1] <= 12:
        return a[1], b[1]
    if a[1] > 12 and b[1] > 12:
        return None
    return (a[1], b[1]) if pref == "md" else (b[1], a[1])


def _date(y, m, d):
    try:
        return datetime.date(y, m, d)
    except (TypeError, ValueError):
        return None


def _result(y, m=None, d=None, end=None):
    """{'y','m','d','end'}: m/d None when not known; end = last day of a range (date) or None."""
    start = _date(y, m, d) if d else None
    if d and not start:
        d = None
    if m is not None and not 1 <= m <= 12:
        m, d, start = None, None, None
    if start and end and end.year == start.year and end.month < start.month:
        end = _date(end.year + 1, end.month, end.day)   # 2026_12_28-01_01: the trip ends next year
    if not (start and end and start < end <= start + datetime.timedelta(days=400)):
        end = None
    return {"y": y, "m": m, "d": d, "end": end}


def parse_name(name, ctx, prefs):
    """Date from one folder name. ctx = date of the parent folders (or None).
    Returns a new date dict, or None when the name adds nothing."""
    toks = tokens(name)
    if not toks:
        return None
    years = [i for i, t in enumerate(toks) if t[0] == "y"]
    if not years:
        # no year in this name: it can only add a month / day to the parent's date
        if not ctx or ctx["d"]:
            return None
        small = [t for t in toks if t[0] in "nm"]
        if ctx["m"] is None:
            if len(small) == 1:
                return _result(ctx["y"], small[0][1] if small[0][1] <= 12 else None)
            md = _md(small[0], small[1], prefs["first"])
            if not md:
                return None
            end = _date(ctx["y"], md[0], small[2][1]) if len(small) > 2 and small[2][0] == "n" else None
            return _result(ctx["y"], md[0], md[1], end)
        if small[0][0] == "n":
            end = _date(ctx["y"], ctx["m"], small[1][1]) if len(small) > 1 and small[1][0] == "n" else None
            return _result(ctx["y"], ctx["m"], small[0][1], end)
        return None

    y = toks[years[0]][1]
    if years[0] == 0:                      # year first: 2019_08_15, 2019_08_15-09_01, 2019 srpen
        if len(years) > 1:
            first = toks[1:years[1]]
            second = [t for t in toks[years[1] + 1:] if t[0] != "y"]
            y2 = toks[years[1]][1]
        else:
            first, second, y2 = [t for t in toks[1:] if t[0] != "y"], [], y
        pref = prefs["first"]
        if not first:
            return _result(y)
        if len(first) == 1:
            return _result(y, first[0][1] if first[0][0] == "m" or first[0][1] <= 12 else None)
        md = _md(first[0], first[1], pref)
        if not md:
            return _result(y)
        rest = first[2:] + second
        end = None
        if len(rest) == 1 and rest[0][0] == "n":
            end = _date(y2, md[0], rest[0][1])
        elif len(rest) >= 2:
            md2 = _md(rest[0], rest[1], pref)
            end = _date(y2, md2[0], md2[1]) if md2 else None
        return _result(y, md[0], md[1], end)

    # year last: 15_08_2019, 15. srpna 2019, 15-16_08_2019
    before = [t for t in toks[:years[0]] if t[0] != "y"]
    pref = prefs["last"]
    if len(before) == 1:
        return _result(y, before[0][1] if before[0][0] == "m" or before[0][1] <= 12 else None)
    if len(before) == 2:
        md = _md(before[0], before[1], pref)
        return _result(y, md[0], md[1]) if md else _result(y)
    if len(before) == 3:                   # 15-16_08_2019 (day-day-month) or 08_15-16_2019
        if pref == "dm" or before[2][0] == "m":
            m, d, d2 = before[2][1], before[0][1], before[1][1]
        else:
            m, d, d2 = before[0][1], before[1][1], before[2][1]
        return _result(y, m, d, _date(y, m, d2))
    if len(before) >= 4:
        md = _md(before[0], before[1], pref)
        md2 = _md(before[2], before[3], pref)
        if md:
            return _result(y, md[0], md[1], _date(y, md2[0], md2[1]) if md2 else None)
    return _result(y)


def learn_prefs(dirs):
    """Order of month and day, voted by the folder names where it is clear."""
    votes = {"first": {"md": 0, "dm": 0}, "last": {"md": 0, "dm": 0}}
    seen = set()
    for d in dirs:
        for part in d.split("/"):
            if part in seen:
                continue
            seen.add(part)
            toks = tokens(part)
            nums = [t[1] for t in toks if t[0] == "n"]
            if len(toks) >= 3 and toks[0][0] == "y" and toks[1][0] == toks[2][0] == "n":
                a, b = toks[1][1], toks[2][1]
                if (a > 12) != (b > 12) and max(a, b) <= 31:
                    votes["first"]["md" if b > 12 else "dm"] += 1
            elif len(toks) >= 3 and toks[2][0] == "y" and toks[0][0] == toks[1][0] == "n" and len(nums) == 2:
                a, b = toks[0][1], toks[1][1]
                if (a > 12) != (b > 12) and max(a, b) <= 31:
                    votes["last"]["dm" if a > 12 else "md"] += 1
    return {"first": "dm" if votes["first"]["dm"] > votes["first"]["md"] else "md",
            "last": "md" if votes["last"]["md"] > votes["last"]["dm"] else "dm"}


def folder_date(rel_dir, prefs, memo):
    """Date of a folder (path relative to the photo root), using the parents' dates."""
    if rel_dir in memo:
        return memo[rel_dir]
    parent, _, name = rel_dir.rpartition("/")
    ctx = folder_date(parent, prefs, memo) if parent else None
    own = parse_name(name, ctx, prefs) if name else None
    memo[rel_dir] = own or ctx
    return memo[rel_dir]


# ---------- EXIF ----------

def exif_date(path):
    """DateTimeOriginal from a JPEG ('2019-08-15'), '' when there is none. Reads 128 kB only."""
    try:
        with open(path, "rb") as f:
            data = f.read(131072)
        if data[:2] != b"\xff\xd8":
            return ""
        i = 2
        while i + 4 <= len(data):
            if data[i] != 0xFF:
                return ""
            marker = data[i + 1]
            if marker == 0xFF:
                i += 1
                continue
            if marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
                i += 2
                continue
            if marker == 0xDA:          # image data starts: no EXIF before it
                return ""
            seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
                return _tiff_date(data[i + 10:i + 2 + seglen])
            i += 2 + seglen
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return ""


def _tiff_date(t):
    if t[:2] == b"II":
        e = "<"
    elif t[:2] == b"MM":
        e = ">"
    else:
        return ""

    def entries(off):
        n = struct.unpack(e + "H", t[off:off + 2])[0]
        for k in range(min(n, 500)):
            ent = t[off + 2 + 12 * k: off + 14 + 12 * k]
            if len(ent) < 12:
                return
            tag, typ, cnt, val = struct.unpack(e + "HHII", ent)
            yield tag, typ, cnt, val

    def text(cnt, val):
        return t[val:val + cnt].split(b"\x00")[0].decode("ascii", "replace")

    found = {}
    exif_ifd = None
    for tag, typ, cnt, val in entries(struct.unpack(e + "I", t[4:8])[0]):
        if tag == 0x8769:
            exif_ifd = val
        elif tag == 0x0132 and typ == 2:
            found["dt"] = text(cnt, val)
    if exif_ifd:
        for tag, typ, cnt, val in entries(exif_ifd):
            if tag in (0x9003, 0x9004) and typ == 2:
                found.setdefault(tag, text(cnt, val))
    for key in (0x9003, 0x9004, "dt"):
        m = re.match(r"(\d{4})[:\-](\d{2})[:\-](\d{2})", found.get(key, ""))
        if m and _date(int(m.group(1)), int(m.group(2)), int(m.group(3))) and 1900 <= int(m.group(1)) <= 2099:
            return "%s-%s-%s" % m.groups()
    return ""


class ExifStore:
    """Dates read from the photos, kept in a file so each photo is read only once."""

    def __init__(self, path):
        self.path = path
        self.dates = {}
        self.lock = threading.Lock()
        self.version = 0            # grows whenever new dates arrive
        self.running = False
        self.wanted = []            # photo lists waiting to be read
        try:
            with open(path, encoding="utf-8") as f:
                self.dates = json.load(f)
        except (OSError, ValueError):
            pass

    def save(self):
        with self.lock:
            data = dict(self.dates)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, self.path)

    def known(self, photos):
        with self.lock:
            return sum(1 for p in photos if p in self.dates)

    def forget_missing(self, photos, photo_dir, recursive):
        """Drop photos of this folder that are gone (deleted, moved, renamed) since they were read."""
        keep = set(photos)
        base = photo_dir.strip("/")
        prefix = base + "/" if base else ""
        with self.lock:
            gone = [p for p in self.dates if p.startswith(prefix) and p not in keep
                    and (recursive or p.rpartition("/")[0] == base)]
            for p in gone:
                del self.dates[p]
            if gone:
                self.version += 1
        if gone:
            self.save()
            print("photo dates: forgot %d photos that are gone" % len(gone), flush=True)
        return len(gone)

    def read_missing(self, photos, root):
        """Read the dates of photos not seen yet, in the background."""
        with self.lock:
            self.wanted.append(list(photos))
            if self.running:
                return
            self.running = True
        threading.Thread(target=self._work, args=(root,), daemon=True).start()

    def _work(self, root):
        try:
            while True:
                with self.lock:
                    if not self.wanted:
                        self.running = False
                        return
                    photos = self.wanted.pop(0)
                    todo = [p for p in photos if p not in self.dates]
                if not todo:
                    continue
                print("reading photo dates (EXIF) of %d photos..." % len(todo), flush=True)
                for n, rel in enumerate(todo, 1):
                    d = exif_date(os.path.join(root, rel))
                    with self.lock:
                        self.dates[rel] = d
                    if n % 2000 == 0:
                        self.save()
                        self.version += 1
                    if n % 100 == 0:
                        time.sleep(0.05)   # stay gentle with the NAS disk
                self.save()
                self.version += 1
                print("photo dates read: %d" % len(todo), flush=True)
        except Exception as e:
            print("reading photo dates failed: %s" % e, flush=True)
            with self.lock:
                self.running = False


# ---------- photo lists by date ----------

def photo_dates(photos, source, exif):
    """For every photo: (start date or None, end date or None, year or None, level, month or None)
    level: 'd' full date, 'm' month only, 'y' year only, '' unknown."""
    dirs = sorted({p.rpartition("/")[0] for p in photos})
    prefs = learn_prefs(dirs)
    memo = {}
    out = []
    with exif.lock:
        ex = exif.dates if source == "exif" else {}
        for p in photos:
            e = ex.get(p)
            if e:
                d = datetime.date(int(e[:4]), int(e[5:7]), int(e[8:10]))
                out.append((d, d, d.year, "d", d.month))
                continue
            fd = folder_date(p.rpartition("/")[0], prefs, memo)
            if not fd:
                out.append((None, None, None, "", None))
            elif fd["d"]:
                s = datetime.date(fd["y"], fd["m"], fd["d"])
                out.append((s, fd["end"] or s, fd["y"], "d", fd["m"]))
            else:
                out.append((None, None, fd["y"], "m" if fd["m"] else "y", fd["m"]))
    return out


def folder_stats(photos, base):
    """How many photo folders have a recognised date, with a few examples that do not."""
    dirs = sorted({p.rpartition("/")[0] for p in photos})
    prefs = learn_prefs(dirs)
    memo = {}
    stats = {"folders": len(dirs), "day": 0, "month": 0, "year": 0, "none": 0, "examples": [], "order": prefs}
    for d in dirs:
        fd = folder_date(d, prefs, memo)
        if not fd:
            stats["none"] += 1
            if len(stats["examples"]) < 6:
                rel = d[len(base):].strip("/") if d.startswith(base) else d
                stats["examples"].append(rel or "/")
        elif fd["d"]:
            stats["day"] += 1
        elif fd["m"]:
            stats["month"] += 1
        else:
            stats["year"] += 1
    return stats


def _distance(today_md, start, end):
    """Days between this day of the year and a date range, in any year (0 = inside)."""
    best = 999
    m, d = today_md
    for yr in {start.year - 1, start.year, end.year, end.year + 1}:
        day = _date(yr, m, d) or _date(yr, m, d - 1)    # 29 February in other years
        if start <= day <= end:
            return 0
        best = min(best, abs((day - start).days), abs((day - end).days))
    return best


WINDOWS = (0, 3, 7, 14, 31)


def on_this_day(dates, today_md, minimum=10):
    """Indexes of photos taken on this day in earlier years. When there are fewer than
    `minimum`, a few days around it are added. Returns (indexes, window in days)."""
    dist = [(_distance(today_md, s, e) if lvl == "d" else 999) for s, e, _, lvl, _ in dates]
    chosen, used = [], 0
    for w in WINDOWS:
        chosen = [i for i, x in enumerate(dist) if x <= w]
        used = w
        if len(chosen) >= minimum:
            break
    return chosen, used


def of_year(dates, year):
    return [i for i, x in enumerate(dates) if x[2] == year]


def years(dates):
    counts = {}
    for x in dates:
        y = x[2]
        if y:
            counts[y] = counts.get(y, 0) + 1
    return [{"year": y, "count": counts[y]} for y in sorted(counts, reverse=True)]


def label(entry):
    """Date for the caption as ISO text the TV page formats:
    '2019-08-15', '2019-08-15/2019-08-16' (range), '2019-08' (month), '2019' (year), '' unknown."""
    start, end, year, level, month = entry
    if level == "d":
        return start.isoformat() + ("/" + end.isoformat() if end and end != start else "")
    if level == "m":
        return "%d-%02d" % (year, month)
    return str(year) if year else ""
