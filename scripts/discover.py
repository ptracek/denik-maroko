import re, json, os, urllib.request
os.makedirs("data", exist_ok=True)
T = "03czboPiNd-tR3t5gOkZZbe5w"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15"}
def get(u):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30); return r.status, r.geturl(), r.read().decode("utf8", "replace")
    except urllib.error.HTTPError as e: return e.code, u, e.read().decode("utf8", "replace")
out = {}
st, final, html = get(f"https://photos.icloud.com/shared/album/{T}")
out["page"] = {"status": st, "final": final, "len": len(html), "head": html[:3000]}
scripts = re.findall(r'src="([^"]+\.js[^"]*)"', html)
out["scripts"] = scripts
hits = {}
for s in scripts[:15]:
    u = s if s.startswith("http") else "https://photos.icloud.com" + (s if s.startswith("/") else "/" + s)
    st2, _, js = get(u)
    found = set()
    for pat in [r'https?://[a-z0-9.\-{}$]*icloud\.com[^"\'`\s]*', r'["\'`]/[a-zA-Z0-9_\-/{}$.]*(?:shared|stream|album|asset|webstream)[a-zA-Z0-9_\-/{}$.]*["\'`]', r'sharedstreams[^"\'`]{0,80}', r'webasseturls|webstream|getSharedAlbum|sharedalbum[^"\'`]{0,60}']:
        found.update(m[:200] for m in re.findall(pat, js))
    hits[u] = {"status": st2, "len": len(js), "found": sorted(found)[:120]}
out["hits"] = hits
json.dump(out, open("data/discover.json", "w"), indent=1, ensure_ascii=False)
