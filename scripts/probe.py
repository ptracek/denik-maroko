"""Probe a new-style iCloud shared album (photos.icloud.com/shared/album/<token>)."""
import base64, json, os, plistlib, sys, urllib.request, urllib.parse
C = "com.apple.photos.cloud"
H = {"Origin": "https://photos.icloud.com", "Referer": "https://photos.icloud.com/", "Content-Type": "text/plain", "User-Agent": "denik-maroko/1.0"}
def post(url, params, body):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), data=json.dumps(body).encode(), headers=H)
    with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
def val(rec, k): return (rec.get("fields", {}).get(k) or {}).get("value")
def probe(tok):
    r = post(f"https://ckdatabasews.icloud.com/database/1/{C}/production/public/records/resolve", {"remapEnums": "true", "sharing_url_key": tok}, {"shortGUIDs": [{"value": tok}]})["results"][0]
    if "anonymousPublicAccess" not in r: return {"resolve": r}
    acc = r["anonymousPublicAccess"]; part = acc["databasePartition"].replace(":443", "")
    title = ((r.get("share", {}).get("fields", {}).get("cloudkit.title") or {}).get("value"))
    recs, mk = [], None
    while True:
        body = {"query": {"recordType": "CPLAssetAndMasterByAssetDateWithoutHiddenOrDeleted", "filterBy": [
            {"fieldName": "startRank", "comparator": "EQUALS", "fieldValue": {"type": "INT64", "value": 0}},
            {"fieldName": "direction", "comparator": "EQUALS", "fieldValue": {"type": "STRING", "value": "ASCENDING"}}]},
            "zoneID": r["zoneID"], "resultsLimit": 200}
        if mk: body["continuationMarker"] = mk
        d = post(part + f"/database/1/{C}/production/shared/records/query", {"remapEnums": "true", "sharing_url_key": tok, "publicAccessAuthToken": acc["token"]}, body)
        recs += d.get("records", []); mk = d.get("continuationMarker")
        if not mk: break
    assets = [x for x in recs if x.get("recordType") == "CPLAsset"]
    masters = {x["recordName"]: x for x in recs if x.get("recordType") == "CPLMaster"}
    out = {"title": title, "assets": len(assets), "masters": len(masters), "asset_fields": sorted(assets[0]["fields"]) if assets else [], "master_fields": sorted(next(iter(masters.values()))["fields"]) if masters else [], "samples": []}
    for a in assets[:8]:
        m = masters.get((val(a, "masterRef") or {}).get("recordName"), {})
        loc = None
        if val(a, "locationEnc"):
            try: loc = plistlib.loads(base64.b64decode(val(a, "locationEnc")))
            except Exception as e: loc = repr(e)
        fn = val(m, "filenameEnc")
        out["samples"].append({"file": base64.b64decode(fn).decode() if fn else None, "assetDate": val(a, "assetDate"), "tz": val(a, "timeZoneOffset"), "loc": loc, "captionEnc": val(a, "captionEnc"), "itemType": val(m, "itemType"),
            "contributors": a.get("fields", {}).get("contributors"), "sizes": {k: [v.get("value", {}).get("size") if isinstance(v.get("value"), dict) else None] for k, v in a["fields"].items() if k.startswith("res")}})
    return out
os.makedirs("data", exist_ok=True)
res = {}
for t in sys.argv[1:]:
    try: res[t] = probe(t)
    except Exception as e: res[t] = {"error": repr(e)}
json.dump(res, open("data/probe.json", "w"), indent=1, default=str, ensure_ascii=False)
