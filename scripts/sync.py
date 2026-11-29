"""Sync the trip's shared iCloud albums into the static diary site.

Reads albums.json, overrides.json and data/stories.json; writes web-sized photos
to site/p (large) and site/t (thumbnails), keeps state in data/photos.json and
writes site/trip.json, which the page renders.
"""
import base64, hashlib, io, json, math, os, plistlib, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

from PIL import Image, ImageOps
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = lambda *a: os.path.join(ROOT, *a)
C = "com.apple.photos.cloud"
H = {"Origin": "https://photos.icloud.com", "Referer": "https://photos.icloud.com/",
     "Content-Type": "text/plain", "User-Agent": "denik-maroko/1.0 (github.com/ptracek/denik-maroko)"}
LARGE, THUMB = 1600, 480
MAX_INTERP_GAP = 2 * 3600 * 1000   # interpolate camera photos only between GPS points this close
NEAR = 3 * 3600 * 1000             # nearest GPS point within this counts as "close"


def load(path, default):
    try:
        with open(P(path), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(P(path)), exist_ok=True)
    tmp = P(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, P(path))


def post(url, params, body):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), data=json.dumps(body).encode(), headers=H)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def val(rec, k):
    return ((rec or {}).get("fields", {}).get(k) or {}).get("value")


def b64text(v):
    if not v:
        return ""
    try:
        return base64.b64decode(v).decode("utf-8")
    except Exception:
        return ""


def list_album(token):
    r = post(f"https://ckdatabasews.icloud.com/database/1/{C}/production/public/records/resolve",
             {"remapEnums": "true", "sharing_url_key": token}, {"shortGUIDs": [{"value": token}]})["results"][0]
    if "anonymousPublicAccess" not in r:
        raise RuntimeError(f"album {token} není veřejné: {r.get('reason')}")
    acc = r["anonymousPublicAccess"]
    part = acc["databasePartition"].replace(":443", "")
    recs, marker = [], None
    while True:
        body = {"query": {"recordType": "CPLAssetAndMasterByAssetDateWithoutHiddenOrDeleted", "filterBy": [
            {"fieldName": "startRank", "comparator": "EQUALS", "fieldValue": {"type": "INT64", "value": 0}},
            {"fieldName": "direction", "comparator": "EQUALS", "fieldValue": {"type": "STRING", "value": "ASCENDING"}}]},
            "zoneID": r["zoneID"], "resultsLimit": 200}
        if marker:
            body["continuationMarker"] = marker
        d = post(part + f"/database/1/{C}/production/shared/records/query",
                 {"remapEnums": "true", "sharing_url_key": token, "publicAccessAuthToken": acc["token"]}, body)
        recs += d.get("records", [])
        marker = d.get("continuationMarker")
        if not marker:
            break
    masters = {x["recordName"]: x for x in recs if x.get("recordType") == "CPLMaster"}
    out = []
    for a in recs:
        if a.get("recordType") != "CPLAsset" or a.get("deleted") or val(a, "isHidden"):
            continue
        m = masters.get((val(a, "masterRef") or {}).get("recordName"))
        if not m or str(val(m, "itemType") or "").startswith(("com.apple.quicktime", "public.mpeg", "public.movie", "public.avi")):
            continue
        res = None
        for rec, key in ((a, "resJPEGMedRes"), (m, "resJPEGMedRes"), (a, "resJPEGFullRes"), (m, "resOriginalRes")):
            v = val(rec, key)
            if v and v.get("downloadURL"):
                res = v
                break
        if not res:
            continue
        lat = lng = None
        if val(a, "locationEnc"):
            try:
                loc = plistlib.loads(base64.b64decode(val(a, "locationEnc")))
                lat, lng = float(loc["lat"]), float(loc["lon"])
            except Exception:
                pass
        taken = val(a, "assetDate") or val(m, "originalCreationDate")
        if not taken:
            continue
        out.append({
            "rid": a["recordName"], "url": res["downloadURL"].replace("${f}", "image"),
            "checksum": res.get("fileChecksum", ""), "t": int(taken), "tz": int(val(a, "timeZoneOffset") or 0),
            "lat": lat, "lng": lng, "file": b64text(val(m, "filenameEnc")),
            "caption": b64text(val(a, "captionEnc")),
        })
    return out


def make_images(url, pid):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": H["User-Agent"]}), timeout=120) as r:
        raw = r.read()
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    w, h = im.size
    for folder, size, q in (("p", LARGE, 82), ("t", THUMB, 78)):
        c = im.copy()
        c.thumbnail((size, size), Image.LANCZOS)
        os.makedirs(P("site", folder), exist_ok=True)
        c.save(P("site", folder, pid + ".jpg"), "JPEG", quality=q, optimize=True, progressive=True)  # no EXIF kept
    return w, h


def day_key(t_ms, tz_s, start_hour):
    local = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc) + timedelta(seconds=tz_s) - timedelta(hours=start_hour)
    return local.date().isoformat()


def dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    x = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(x))


def geotag(photos):
    """Give photos without GPS a position from GPS photos taken around the same time."""
    anchors = sorted((p["t"], p["lat"], p["lng"]) for p in photos.values() if p.get("gps"))
    ts = [a[0] for a in anchors]
    import bisect
    for p in photos.values():
        if p.get("gps"):
            p["loc"] = "gps"
            continue
        p["lat"] = p["lng"] = None
        p["loc"] = "none"
        if not anchors:
            continue
        t = p["t"] + p.get("offset_ms", 0)
        i = bisect.bisect_left(ts, t)
        before = anchors[i - 1] if i > 0 else None
        after = anchors[i] if i < len(anchors) else None
        if before and after and after[0] - before[0] <= MAX_INTERP_GAP:
            f = 0 if after[0] == before[0] else (t - before[0]) / (after[0] - before[0])
            p["lat"] = before[1] + (after[1] - before[1]) * f
            p["lng"] = before[2] + (after[2] - before[2]) * f
            p["loc"] = "time"
        else:
            near = min((a for a in (before, after) if a), key=lambda a: abs(a[0] - t))
            p["lat"], p["lng"] = near[1], near[2]
            p["loc"] = "time" if abs(near[0] - t) <= NEAR else "approx"


def clean_name(s):
    """Drop Arabic and Tifinagh spellings Nominatim adds next to the Latin name."""
    import re
    s = re.sub(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u2D30-\u2D7F]+", " ", s or "")
    s = re.sub(r"\s+", " ", s).strip(" ,")
    return re.sub(r"\s+,", ",", s)


def reverse_geocode(lat, lng, cache):
    key = f"{lat:.3f},{lng:.3f}"
    if key in cache:
        return cache[key]
    name = ""
    try:
        url = "https://nominatim.openstreetmap.org/reverse?" + urllib.parse.urlencode(
            {"lat": lat, "lon": lng, "format": "jsonv2", "zoom": 14, "accept-language": "cs"})
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": H["User-Agent"]}), timeout=30) as r:
            d = json.loads(r.read())
        a = d.get("address", {})
        name = a.get("village") or a.get("town") or a.get("city") or a.get("hamlet") or a.get("suburb") or a.get("municipality") or a.get("county") or a.get("state") or ""
        country = a.get("country")
        if name and country:
            name = f"{name}, {country}"
        time.sleep(1.1)
    except Exception as e:
        print("reverse geocode failed", key, e)
        return ""
    cache[key] = name
    return name


def parse_wakes(cfg, places):
    """Read spani.txt: one line per day, "29.11. <park4night link or text>" = where we woke up that day."""
    import re
    start = date.fromisoformat(cfg["start"])
    out = {}
    try:
        lines = open(P("spani.txt"), encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return out
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(.+)$", line) or re.match(r"(\d{1,2})\.\s*(\d{1,2})\.?(?:\s*(\d{4}))?\s+(.+)$", line)
        if not m:
            print("spani.txt: nerozumím řádku:", line)
            continue
        if "-" in line.split()[0]:
            y, mo, d, rest = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
        else:
            d, mo, rest = int(m.group(1)), int(m.group(2)), m.group(4)
            y = int(m.group(3)) if m.group(3) else start.year + (1 if mo < 6 <= start.month else 0)
        try:
            k = date(y, mo, d).isoformat()
        except ValueError:
            print("spani.txt: špatné datum:", line)
            continue
        rest = rest.strip()
        url = re.search(r"https?://\S+", rest)
        if url and "park4night" in url.group(0):
            out[k] = park4night(url.group(0), places)
        elif url:
            out[k] = {"name": rest.replace(url.group(0), "").strip() or "odkaz", "url": url.group(0)}
        else:
            out[k] = {"name": rest}
    return out


def p4n_name(name):
    import re
    name = re.sub(r"^\s*park4night\s*[-–|·:]\s*", "", name or "", flags=re.I)
    name = re.split(r"\s+[-–|·]\s+park4night", name, flags=re.I)[0]
    return re.sub(r"^\(\d+\)\s*", "", name).strip()


def park4night(url, places):
    import re
    m = re.search(r"/(?:lieu|place)/(\d+)", url)
    pid = m.group(1) if m else url
    key = "p4n:" + pid
    if key in places and isinstance(places[key], dict) and places[key].get("lat") is not None:
        info = dict(places[key])
        info["name"] = p4n_name(info.get("name", ""))
        return info
    info = {"name": "park4night #" + pid, "url": f"https://park4night.com/lieu/{pid}/" if m else url}
    try:
        req = urllib.request.Request(info["url"], headers={"User-Agent": "Mozilla/5.0 (Macintosh) denik-maroko/1.0", "Accept-Language": "cs,en"})
        html = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
        c = re.search(r"destination=(-?\d+\.\d+),(-?\d+\.\d+)", html) or re.search(r"(-?\d{1,2}\.\d{3,}),\s*(-?\d{1,3}\.\d{3,})\s*\(lat", html)
        if c:
            info["lat"], info["lng"] = float(c.group(1)), float(c.group(2))
        t = re.search(r'<meta property="og:title" content="([^"]+)"', html) or re.search(r"<title>([^<]+)</title>", html)
        if t:
            import html as H_
            name = H_.unescape(t.group(1)).strip()
            name = p4n_name(name)
            if name:
                info["name"] = name
    except Exception as e:
        print("park4night failed", url, e)
    if info.get("lat") is not None:
        places[key] = info
    return info


def parse_notes(cfg):
    """Read zapisky.md: "## 29.11. Optional title" followed by free text."""
    import re
    start = date.fromisoformat(cfg["start"])
    out, cur = {}, None
    try:
        lines = open(P("zapisky.md"), encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        m = re.match(r"^##\s*(?:(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})\.\s*(\d{1,2})\.?(?:\s*(\d{4}))?)\s*(.*)$", line)
        if m:
            if m.group(1):
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            else:
                d, mo = int(m.group(4)), int(m.group(5))
                y = int(m.group(6)) if m.group(6) else start.year + (1 if mo < 6 <= start.month else 0)
            try:
                cur = date(y, mo, d).isoformat()
            except ValueError:
                cur = None
                continue
            out[cur] = {"title": m.group(7).strip(), "lines": []}
        elif line.startswith("#"):
            continue
        elif cur:
            out[cur]["lines"].append(line)
    return {k: {"title": v["title"], "text": "\n".join(v["lines"]).strip()} for k, v in out.items()}


def build(cfg, photos, overrides, stories, places):
    start = date.fromisoformat(cfg["start"])
    wakes = parse_wakes(cfg, places)
    notes = parse_notes(cfg)
    by_day = {}
    for pid, p in photos.items():
        by_day.setdefault(p["day"], []).append(pid)
    known = sorted(set(by_day) | set(wakes) | set(notes))
    pre = [k for k in known if k < cfg["start"]]
    keys = pre
    post = [k for k in known if k >= cfg["start"]]
    if post:
        last = date.fromisoformat(post[-1])
        keys = pre + [(start + timedelta(days=i)).isoformat() for i in range((last - start).days + 1)]

    def num(k):
        diff = (date.fromisoformat(k) - start).days
        return diff + 1 if diff >= 0 else diff

    def wake_pt(k):
        w = wakes.get(k)
        return (w["lat"], w["lng"]) if w and w.get("lat") is not None else None

    days = []
    for k in keys:
        ids = sorted(by_day.get(k, []), key=lambda i: photos[i]["t"])
        ov = overrides.get("days", {}).get(k, {})
        gps_pts = [(photos[i]["lat"], photos[i]["lng"]) for i in ids if photos[i]["loc"] == "gps"]
        nxt = (date.fromisoformat(k) + timedelta(days=1)).isoformat()
        a, b = wake_pt(k), wake_pt(nxt)
        route = ([a] if a else []) + gps_pts + ([b] if b else [])
        slim = []
        for pt in route:
            if not slim or dist_m(slim[-1], pt) > 150:
                slim.append(pt)
        if b and slim and slim[-1] != b:
            slim.append(b)
        w = wakes.get(k)
        wake = None
        if w:
            wake = {"name": w.get("name", ""), "url": w.get("url"), "lat": w.get("lat"), "lng": w.get("lng")}
        st = stories.get(k, {})
        nt = notes.get(k, {})
        days.append({"key": k, "n": num(k), "photos": ids,
                     "route": [[round(x, 5), round(y, 5)] for x, y in slim], "wake": wake,
                     "title": ov.get("title") or nt.get("title") or st.get("title", ""),
                     "story": ov.get("story") or st.get("text") or nt.get("text", ""),
                     "draft": not (ov.get("story") or st.get("text")) and bool(nt.get("text"))})
    out_photos = {pid: {"a": p["album"], "t": p["t"], "tz": p["tz"], "lat": None if p["lat"] is None else round(p["lat"], 5),
                        "lng": None if p["lng"] is None else round(p["lng"], 5), "loc": p["loc"], "w": p["w"], "h": p["h"],
                        "c": p.get("caption", "")} for pid, p in photos.items()}
    return {"title": cfg.get("title", "Cestovní deník"), "start": cfg["start"], "updated": int(time.time() * 1000),
            "albums": [{"key": a["key"], "name": a["name"], "color": a["color"]} for a in cfg["albums"]],
            "days": days, "photos": out_photos}


def main():
    cfg = load("albums.json", {})
    overrides = load("overrides.json", {})
    stories = load("data/stories.json", {})
    places = load("data/places.json", {})
    photos = load("data/photos.json", {})
    seen, failed_albums = set(), set()
    for alb in cfg["albums"]:
        if not alb.get("token"):
            continue
        try:
            items = list_album(alb["token"])
        except Exception as e:
            print("ALBUM FAILED", alb["key"], e)
            failed_albums.add(alb["key"])
            continue
        print(alb["key"], len(items), "photos")
        for it in items:
            pid = hashlib.sha1((alb["key"] + ":" + it["rid"]).encode()).hexdigest()[:16]
            seen.add(pid)
            old = photos.get(pid)
            fresh = not old or old.get("checksum") != it["checksum"] or not os.path.exists(P("site", "p", pid + ".jpg"))
            if fresh:
                try:
                    w, h = make_images(it["url"], pid)
                except Exception as e:
                    print("download failed", pid, e)
                    if not old:
                        seen.discard(pid)
                    continue
            else:
                w, h = old["w"], old["h"]
            gps = it["lat"] is not None
            photos[pid] = {"album": alb["key"], "rid": it["rid"], "checksum": it["checksum"], "t": it["t"], "tz": it["tz"],
                           "gps": gps, "lat": it["lat"], "lng": it["lng"], "w": w, "h": h, "file": it["file"],
                           "caption": it["caption"], "offset_ms": int(alb.get("clock_offset_min", 0)) * 60000,
                           "day": day_key(it["t"] + int(alb.get("clock_offset_min", 0)) * 60000, it["tz"], cfg.get("day_starts_hour", 4))}
    for pid in list(photos):
        if pid not in seen and photos[pid]["album"] not in failed_albums:
            for folder in ("p", "t"):
                try:
                    os.remove(P("site", folder, pid + ".jpg"))
                except FileNotFoundError:
                    pass
            del photos[pid]
    geotag(photos)
    save("data/photos.json", photos)
    trip = build(cfg, photos, overrides, stories, places)
    save("data/places.json", places)
    save("site/trip.json", trip)
    print("days", len(trip["days"]), "photos", len(photos))


if __name__ == "__main__":
    main()
