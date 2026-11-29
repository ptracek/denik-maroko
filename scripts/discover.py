import re, json, os, urllib.request
os.makedirs("data", exist_ok=True)
T = "03czboPiNd-tR3t5gOkZZbe5w"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15", "Origin": "https://photos.icloud.com", "Content-Type": "text/plain"}
out = {}
js = urllib.request.urlopen(urllib.request.Request("https://photos.icloud.com/applications/photos3/2642Build18/en-us/main.js", headers=UA), timeout=60).read().decode("utf8", "replace")
ctx = []
for kw in ["sharedstreams", "webstream", "webasseturls", "getSharedAlbum", "/shared/album/", "photosshared", "ckshare"]:
    for m in list(re.finditer(re.escape(kw), js))[:6]:
        ctx.append({"kw": kw, "ctx": js[max(0, m.start()-700): m.end()+700]})
out["ctx"] = ctx
def post(u, body):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, data=json.dumps(body).encode(), headers=UA), timeout=15); return r.status, r.read()[:400].decode("utf8","replace")
    except urllib.error.HTTPError as e: return e.code, e.read()[:400].decode("utf8","replace")
    except Exception as e: return -1, repr(e)
res = []
for n in range(1, 61):
    st, b = post(f"https://p{n:02d}-sharedstreams.icloud.com/{T}/sharedstreams/webstream", {"streamCtag": None})
    if st != 404: res.append([n, st, b])
out["partitions"] = res
json.dump(out, open("data/discover.json", "w"), indent=1, ensure_ascii=False)
