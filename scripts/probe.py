"""Probe an iCloud shared album: list photos, download a few, report EXIF date + GPS."""
import json, sys, io, urllib.request, urllib.error
from PIL import Image
from PIL.ExifTags import IFD

def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "text/plain", "Origin": "https://www.icloud.com"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()

def stream(token, host="p23-sharedstreams.icloud.com"):
    out = {"tries": []}
    for _ in range(3):
        url = f"https://{host}/{token}/sharedstreams/webstream"
        st, hd, body = post(url, {"streamCtag": None})
        out["tries"].append({"url": url, "status": st, "body": body[:300].decode("utf8", "replace")})
        if st == 330:
            host = json.loads(body).get("X-Apple-MMe-Host") or hd.get("X-Apple-MMe-Host")
            continue
        if st == 200:
            return host, json.loads(body), out
        break
    return host, None, out

def exif_info(b):
    im = Image.open(io.BytesIO(b))
    ex = im.getexif()
    info = {"size": im.size, "format": im.format, "tags": len(ex)}
    sub = ex.get_ifd(IFD.Exif)
    info["DateTimeOriginal"] = sub.get(36867) or ex.get(306)
    info["Make"] = ex.get(271); info["Model"] = ex.get(272)
    gps = ex.get_ifd(IFD.GPSInfo)
    info["gps"] = {str(k): str(v) for k, v in gps.items()} if gps else None
    return info

def main(token):
    res = {"token": token}
    host, data, log = stream(token)
    res["log"] = log
    if not data:
        return res
    photos = data.get("photos", [])
    res["streamName"] = data.get("streamName")
    res["count"] = len(photos)
    res["sample_photo_keys"] = sorted(photos[0].keys()) if photos else []
    res["sample_meta"] = [{k: p.get(k) for k in ("dateCreated", "batchDateCreated", "caption", "width", "height", "mediaAssetType")} for p in photos[:5]]
    guids = [p["photoGuid"] for p in photos[:4]]
    st, hd, body = post(f"https://{host}/{token}/sharedstreams/webasseturls", {"photoGuids": guids})
    res["asseturls_status"] = st
    if st != 200:
        res["asseturls_body"] = body[:300].decode("utf8", "replace"); return res
    items = json.loads(body).get("items", {})
    res["exif"] = []
    for p in photos[:4]:
        ders = p.get("derivatives", {})
        best = max(ders.values(), key=lambda d: int(d.get("fileSize", 0) or 0))
        it = items.get(best.get("checksum"))
        if not it: continue
        url = "https://" + it["url_location"] + it["url_path"]
        try:
            b = urllib.request.urlopen(url, timeout=60).read()
            res["exif"].append({"derivatives": {k: [v.get("width"), v.get("height"), v.get("fileSize")] for k, v in ders.items()}, **exif_info(b)})
        except Exception as e:
            res["exif"].append({"error": repr(e)})
    return res

if __name__ == "__main__":
    import os; os.makedirs("data", exist_ok=True)
    out = [main(t) for t in sys.argv[1:]]
    json.dump(out, open("data/probe.json", "w"), indent=1, default=str, ensure_ascii=False)
    print(json.dumps(out, indent=1, default=str, ensure_ascii=False)[:4000])
