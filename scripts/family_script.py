"""Write the English story narration for one family clip from a few frames (+ original speech if any).
usage: family_script.py clip.mp4 out.json   -> {"title","narration","tags"}
Order: Gemini vision (rotating keys) -> Groq vision fallback. Coded logs only."""
import base64, json, os, re, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tg_common import gemini_json, log

PROMPT = """You write narration for a YouTube Shorts channel of real, heart-warming family / couple / kids moments (style: "Laughter and Tears").
These {n} frames are in time order from a {d:.0f}-second clip. Write what a viewer would feel watching it.
Rules:
- Natural spoken American English, simple words, present or past tense story. No Hindi, no emojis, no hashtags in narration.
- Open with a hook sentence that makes people stay ("This little girl...", "Her dad had no idea...").
- About {w} words total so it fits the clip. End with an emotional or cute payoff line.
- Never invent names or places. Don't claim things the frames can't support; keep it warm and believable.
- Wrap 4-7 emotional KEY words in *stars* (single words), e.g. *refused*, *cry*.
FIRST judge the clip: "ok" must be true ONLY if it is real camera footage of a family / parents & kids / babies / grandparents /
couple / kind people moment. ok=false for: talking-head or poetry/quote videos, slideshows, text-only or mostly-text screens,
non-English (Urdu/Hindi/Arabic etc.) text overlays covering the video, memes, animation, news, ads, violence, sad accidents,
edited intros/visual effects/smoke/glow overlays, big logos or channel names on screen, photo slideshows, very dark or blurry footage.
When in doubt, ok=false.
Return JSON: {{"ok": true/false, "why": "short", "title": "<max 70 chars, starts like 'This little ...' or similar, 1 emoji at end>", "narration": "...", "tags": ["5-8 lowercase tags"]}}"""

def frames(clip, n=5):
    d = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", clip]).strip())
    tmp = tempfile.mkdtemp(); out = []
    for i in range(n):
        p = os.path.join(tmp, f"{i}.jpg")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{d*(i+0.5)/n:.2f}", "-i", clip, "-frames:v", "1", "-vf", "scale=480:-2", p], check=True)
        out.append(p)
    return d, out

def groq_vision(prompt, imgs):
    keys = [os.environ[k] for k in sorted(os.environ) if re.fullmatch(r"GROQ_API_KEY(_\d+)?", k) and os.environ[k]]
    content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(open(p, "rb").read()).decode()}} for p in imgs[:5]]
    body = json.dumps({"model": "meta-llama/llama-4-scout-17b-16e-instruct", "messages": [{"role": "user", "content": content}],
                       "response_format": {"type": "json_object"}, "temperature": 0.6}).encode()
    for k in keys:
        try:
            req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", data=body,
                                         headers={"Authorization": f"Bearer {k}", "Content-Type": "application/json", "User-Agent": "fc/1"})
            with urllib.request.urlopen(req, timeout=90) as r: return json.loads(json.loads(r.read())["choices"][0]["message"]["content"])
        except Exception: log("Q:x")
    raise RuntimeError("groq failed")

def main(clip, out):
    pj = clip[:-4] + ".plan.json"                                        # 0) Drive plan file: script already written
    if os.path.exists(pj):
        o = json.load(open(pj)); o["narration"] = re.sub(r"\s+", " ", o["narration"]).strip()
        json.dump(o, open(out, "w"), indent=1); log("S:plan"); return
    import drive_scripts
    o = drive_scripts.get(os.path.splitext(os.path.basename(clip))[0])   # 1) script from Drive doc (Gemini/Grok app)
    if o and o.get("narration") and o.get("title"):
        o["narration"] = re.sub(r"\s+", " ", o["narration"]).strip(); o["ok"] = True
        json.dump(o, open(out, "w"), indent=1); drive_scripts.done(o["id"]); log("S:drive"); return
    log("S:noplan"); sys.exit(3)          # script only from Drive plan files (Gemini/Grok app); no API
    d, imgs = frames(clip)
    w = max(25, min(110, int((d - 1) * 2.5)))
    prompt = PROMPT.format(n=len(imgs), d=d, w=w)
    try: res = gemini_json(prompt, temperature=0.7, images=imgs)
    except Exception: res = groq_vision(prompt, imgs)
    if res.get("ok") is not True: log("S:reject"); sys.exit(3)
    if not res.get("narration") or not res.get("title"): raise SystemExit("E:script")
    res["narration"] = re.sub(r"\s+", " ", res["narration"]).strip()
    json.dump(res, open(out, "w"), indent=1); log("S:ok")

if __name__ == "__main__": main(sys.argv[1], sys.argv[2])
