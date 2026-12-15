"""Collect fresh raw family/couple clips. Every clip is used ONCE (ledger: config/family_used.json, by source id + frame hash).
Sources (config/family_sources.json): telegram channels (via userbot), direct urls inbox, reddit subs. Coded logs only.
usage: family_fetch.py N outdir"""
import random, asyncio, hashlib, json, os, re, subprocess, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tg_common import log
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "config", "family_sources.json")
USED = os.path.join(ROOT, "config", "family_used.json")
MIN_D, MAX_D = 8, 75

def jl(p, d):
    try: return json.load(open(p))
    except Exception: return d

def dur(p):
    try: return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).strip())
    except Exception: return 0

def vhash(p):
    """tiny perceptual hash of 3 frames -> catches the same clip re-uploaded elsewhere"""
    d = dur(p); out = ""
    for f in (0.2, 0.5, 0.8):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{d*f:.2f}", "-i", p, "-frames:v", "1", "-vf", "scale=9:8,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
        if len(raw) < 72: return ""
        out += "".join("1" if raw[r*9+c] > raw[r*9+c+1] else "0" for r in range(8) for c in range(8))
    return out

def near(h, seen):
    for s in seen:
        if len(s) == len(h) and sum(a != b for a, b in zip(h, s)) <= 18: return True
    return False

def accept(path, sid, used, src=None):
    ok = _accept(path, sid, used)
    if ok:
        import drive_scripts
        drive_scripts.request(os.path.splitext(os.path.basename(path))[0], {"source": src or sid, "seconds": round(dur(path), 1)})
    return ok

def _accept(path, sid, used):
    d = dur(path)
    if not (MIN_D <= d <= MAX_D): log("F:len"); return False
    h = vhash(path)
    if not h or near(h, used["hashes"]): log("F:dup"); return False
    used["ids"].append(sid); used["hashes"].append(h); return True

async def from_telegram(chans, need, out, used):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    c = TelegramClient(StringSession(os.environ["TG_SESSION"]), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await c.connect(); got = []
    for ch in chans:
        if len(got) >= need: break
        try: ent = await c.get_entity(ch)
        except Exception: log("F:tgch"); continue
        async for m in c.iter_messages(ent, limit=300):
            if len(got) >= need: break
            if not (m.video and m.file and m.file.size and m.file.size < 200e6): continue
            sid = f"tg:{ent.id}:{m.id}"
            if sid in used["ids"]: continue
            p = os.path.join(out, hashlib.md5(sid.encode()).hexdigest()[:10] + ".mp4")
            await c.download_media(m, p)
            if accept(p, sid, used): got.append(p); log("F:tg+")
            else: os.remove(p); used["ids"].append(sid)
            await asyncio.sleep(3)
    await c.disconnect(); return got

async def from_tg_search(queries, need, out, used):
    """Global search of public Telegram channels for short family/couple/kid videos (Reddit blocks GitHub IPs)."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.messages import SearchGlobalRequest
    from telethon.tl.types import InputMessagesFilterVideo, InputPeerEmpty
    c = TelegramClient(StringSession(os.environ["TG_SESSION"]), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await c.connect(); got = []; calls = 0
    qs = list(queries); random.shuffle(qs)
    for q in qs:
        if len(got) >= need or calls >= 12: break
        try:
            calls += 1
            r = await c(SearchGlobalRequest(q=q, filter=InputMessagesFilterVideo(), min_date=None, max_date=None,
                                            offset_rate=0, offset_peer=InputPeerEmpty(), offset_id=0, limit=50))
        except Exception: log("F:tgs-x"); await asyncio.sleep(5); continue
        for m in r.messages:
            if len(got) >= need: break
            f = getattr(m, "file", None)
            if not (getattr(m, "video", None) and f and f.size and f.size < 150e6 and (f.duration or 0) <= MAX_D and (f.duration or 0) >= MIN_D): continue
            sid = f"tg:{m.peer_id.channel_id if hasattr(m.peer_id,'channel_id') else 0}:{m.id}"
            if sid in used["ids"]: continue
            p = os.path.join(out, hashlib.md5(sid.encode()).hexdigest()[:10] + ".mp4")
            try: await c.download_media(m, p)
            except Exception: log("F:tgd-x"); used["ids"].append(sid); continue
            if os.path.exists(p) and accept(p, sid, used): got.append(p); log("F:tgs+")
            else:
                if os.path.exists(p): os.remove(p)
                used["ids"].append(sid)
            await asyncio.sleep(3)
        await asyncio.sleep(4)
    await c.disconnect(); return got

def yt_urls(src):
    """YouTube Shorts with English subtitles (search queries + channels). Returned urls get a .mute marker on download."""
    urls = []
    lists = [f"ytsearch20:{q} #shorts" for q in src.get("yt_search", [])] + [f"https://www.youtube.com/@{c}/shorts" for c in src.get("yt_channels", [])]
    random.shuffle(lists)
    for L in lists[:8]:
        r = subprocess.run(["yt-dlp", "--flat-playlist", "-I", "1:25", "--print", "%(id)s %(duration)s", L], capture_output=True, text=True, timeout=120)
        if r.returncode and not r.stdout: log("F:yt-x"); continue
        for ln in r.stdout.split("\n"):
            parts = ln.split()
            if not parts: continue
            d = parts[1] if len(parts) > 1 else "NA"
            if d != "NA" and not (MIN_D <= float(d) <= MAX_D): continue
            urls.append("https://www.youtube.com/shorts/" + parts[0])
    random.shuffle(urls); return urls

def from_urls(urls, need, out, used, n0, mute=False):
    got = []
    for u in urls:
        if len(got) >= need: break
        sid = "u:" + hashlib.md5(u.encode()).hexdigest()
        if sid in used["ids"]: continue
        p = os.path.join(out, hashlib.md5(sid.encode()).hexdigest()[:10] + ".mp4")
        r = subprocess.run(["yt-dlp", "-q", "-f", "bv*[height<=1920]+ba/b", "--merge-output-format", "mp4", "-o", p, u], capture_output=True)
        if r.returncode or not os.path.exists(p): log("F:url-x"); used["ids"].append(sid); continue
        if accept(p, sid, used, u):
            got.append(p); log("F:url+")
            if mute: open(p + ".mute", "w").close()
        else: os.remove(p); used["ids"].append(sid)
    return got

def reddit_urls(subs):
    urls = []
    for s in subs:
        try:
            req = urllib.request.Request(f"https://www.reddit.com/r/{s}/top.json?t=week&limit=50", headers={"User-Agent": "fc-bot/1.0"})
            for ch in json.loads(urllib.request.urlopen(req, timeout=30).read())["data"]["children"]:
                d = ch["data"]
                if d.get("is_video") and not d.get("over_18"): urls.append("https://www.reddit.com" + d["permalink"])
        except Exception: log("F:rd-x")
    return urls

def from_plans(out):
    """Drive plan files (Gemini/Grok app): {"url", "title", "narration", "tags", "mute"}. Clip + its ready script go to raw/."""
    import drive_plans as DP
    used = jl(USED, {"ids": [], "hashes": []}); os.makedirs(out, exist_ok=True); got = 0
    def ok(p):
        if not re.match(r"https?://", str(p.get("url", ""))): return "url"
        if len(str(p.get("narration", "")).split()) < 8 or not str(p.get("title", "")).strip(): return "text"
        return ""
    for p in DP.pending(ok):
        sid = "u:" + hashlib.md5(p["url"].encode()).hexdigest()
        if sid in used["ids"]: DP.mark(p["_id"], "bad", "dup"); log("P:dup"); continue
        f = os.path.join(out, "00p_" + p["_id"][:12] + ".mp4")
        r = subprocess.run(["yt-dlp", "-q", "-f", "bv*[height<=1920]+ba/b", "--merge-output-format", "mp4", "-o", f, p["url"]], capture_output=True)
        if r.returncode or not os.path.exists(f): DP.mark(p["_id"], "fail"); log("P:dlx"); continue
        if not _accept(f, sid, used): os.remove(f); DP.mark(p["_id"], "bad", "clip"); continue
        json.dump({"ok": True, "title": p["title"], "narration": p["narration"], "tags": p.get("tags") or ["family"], "plan_id": p["_id"]},
                  open(f[:-4] + ".plan.json", "w"), indent=1)
        if p.get("mute", True): open(f + ".mute", "w").close()
        DP.mark(p["_id"], "done"); got += 1
    json.dump(used, open(USED, "w")); log(f"P:got{got}")

def main(n, out):
    n = int(n); os.makedirs(out, exist_ok=True)
    src = jl(SRC, {}); used = jl(USED, {"ids": [], "hashes": []})
    got = []
    inbox = src.get("urls", [])
    got += from_urls(inbox, n, out, used, 0)
    if len(got) < n and src.get("telegram") and os.environ.get("TG_SESSION"):
        got += asyncio.run(from_telegram(src["telegram"], n - len(got), out, used))
    if len(got) < n and src.get("tg_search") and os.environ.get("TG_SESSION"):
        got += asyncio.run(from_tg_search(src["tg_search"], n - len(got), out, used))
    if len(got) < n and (src.get("yt_search") or src.get("yt_channels")):
        got += from_urls(yt_urls(src), n - len(got), out, used, len(got), mute=True)
    if len(got) < n and src.get("reddit"):
        got += from_urls(reddit_urls(src["reddit"]), n - len(got), out, used, len(got))
    json.dump(used, open(USED, "w"))
    log(f"F:got{len(got)}")
    if len(got) < n: log("F:SHORT")   # alert: sources need refill
if __name__ == "__main__":
    from_plans(sys.argv[2]) if sys.argv[1] == "plans" else main(sys.argv[1], sys.argv[2])
