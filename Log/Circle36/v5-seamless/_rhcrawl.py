import json, re, subprocess, tempfile, os, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://www.runninghub.cn"
KEY = None


def api_key():
    global KEY
    if KEY:
        return KEY
    cfg = json.loads((Path.home() / ".openclaw" / "openclaw.json").read_text(encoding="utf-8"))
    entry = cfg["skills"]["entries"]["runninghub"]
    KEY = (entry.get("apiKey") or entry["env"]["RUNNINGHUB_API_KEY"]).strip()
    return KEY


def curl_post_json(url, payload, timeout=20):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(payload, f)
        p = f.name
    try:
        return subprocess.run(
            ["curl", "-s", "-S", "--max-time", str(timeout), "-X", "POST", url,
             "-H", "Content-Type: application/json", "-H", f"Authorization: {api_key()}", "-d", f"@{p}"],
            capture_output=True)
    finally:
        os.unlink(p)


def list_page(cur, size=50):
    r = curl_post_json(f"{API}/openapi/v2/aiapp/list", {"current": cur, "size": size, "sort": "RECOMMEND"})
    try:
        d = json.loads(r.stdout.decode("utf-8"))
        if d.get("code") == 0:
            return d["data"].get("records") or []
    except Exception:
        pass
    return []


def extract_id(invoke):
    m = re.search(r"/run/ai-app/(\d+)", invoke or "")
    return m.group(1) if m else None


def fetch_nodes(wid):
    r = subprocess.run(["curl", "-s", "-S", "--max-time", "25",
                        f"{API}/api/webapp/apiCallDemo?apiKey={api_key()}&webappId={wid}"], capture_output=True)
    try:
        d = json.loads(r.stdout.decode("utf-8"))
        return d.get("data", {}).get("nodeInfoList", []) if d.get("code") == 0 else []
    except Exception:
        return []


FRAME_PAT = re.compile(r"首帧|尾帧|首图|尾图|起始帧|结束帧|结束图|头帧|first.?frame|last.?frame|start.?frame|end.?frame|start.?image|end.?image|first_img|last_img|firstlast", re.I)
TIME_PAT = re.compile(r"时长|秒数|分钟|开始时间|结束时间|起始时间|无限|分段|帧数|duration|time", re.I)


def main():
    t0 = time.time()
    print(f"[{time.strftime('%H:%M:%S')}] phase1: crawl full catalog", flush=True)
    first = list_page(1)
    d = json.loads(curl_post_json(f"{API}/openapi/v2/aiapp/list", {"current": 1, "size": 1, "sort": "RECOMMEND"}).stdout.decode("utf-8"))
    total = int(d["data"]["total"])
    pages = (total + 49) // 50
    print(f"[{time.strftime('%H:%M:%S')}] total={total} pages={pages}", flush=True)

    catalog = {}
    done = [0]

    def crawl(cur):
        recs = list_page(cur)
        out = []
        for r in recs:
            wid = extract_id(r.get("invokeExample"))
            if wid:
                out.append((wid, (r.get("title") or "").strip(), (r.get("description") or "").strip()))
        done[0] += 1
        if done[0] % 200 == 0:
            print(f"[{time.strftime('%H:%M:%S')}] crawled {done[0]}/{pages} pages, apps={len(catalog)}", flush=True)
        return out

    with ThreadPoolExecutor(max_workers=12) as ex:
        for batch in ex.map(crawl, range(1, pages + 1)):
            for wid, t, desc in batch:
                catalog[wid] = (t, desc)

    print(f"[{time.strftime('%H:%M:%S')}] catalog done: {len(catalog)} apps, {time.time()-t0:.0f}s", flush=True)
    Path("Workspace/_apps_full_crawl.json").write_text(
        json.dumps([{"id": k, "title": v[0], "desc": v[1]} for k, v in catalog.items()], ensure_ascii=False),
        encoding="utf-8")

    # phase2: candidates
    frame_re = re.compile(r"首尾帧|尾帧|首尾|头尾|first.?last|firstlast", re.I)
    long_re = re.compile(r"长视频|长时间|无限|分段|超长|小时|直播|循环", re.I)
    h3_re = re.compile(r"minimax|h3|hailuo|海螺", re.I)
    cands = {}
    for wid, (t, desc) in catalog.items():
        full = t + " " + desc
        if frame_re.search(full) or (long_re.search(full) and h3_re.search(full)) or (long_re.search(t) and not h3_re.search(full)):
            cands[wid] = (t, desc)
    print(f"[{time.strftime('%H:%M:%S')}] candidates={len(cands)}", flush=True)

    # write candidate list for next phase
    Path("Workspace/_candidates.json").write_text(
        json.dumps([{"id": k, "title": v[0], "desc": v[1][:200]} for k, v in cands.items()], ensure_ascii=False, indent=0),
        encoding="utf-8")
    print(f"[{time.strftime('%H:%M:%S')}] phase1+2 done in {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
