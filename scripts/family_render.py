"""Family cam Short: real clip + English AI narration + word-by-word captions with yellow keywords. No face blur.
usage: family_render.py clip.mp4 script.json out.mp4
script.json: {"title": "...", "narration": "This little girl *refused* to let go ...", "voice": optional}
Words wrapped in *stars* are shown yellow. Coded logs only."""
import asyncio, json, os, re, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(ROOT, "fonts")
VOICE = os.environ.get("FAMILY_VOICE", "en-US-AndrewMultilingualNeural")
W, H = 1080, 1920

def probe_dur(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).strip())

async def tts(text, voice, mp3):
    import edge_tts
    words = []
    com = edge_tts.Communicate(text, voice, rate="-4%", pitch="-2Hz", boundary="WordBoundary")
    with open(mp3, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio": f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7, ch["text"]))
    return words

def ts(t):
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def build_ass(words, keys, path):
    # 1-2 words per caption, big bold uppercase, bottom-centre like the refs
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: W,Montserrat,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,3,2,60,60,520,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    ev, i = [], 0
    while i < len(words):
        grp = [words[i]]
        if i + 1 < len(words) and len(words[i][2]) + len(words[i + 1][2]) <= 12 and words[i + 1][0] - words[i][1] < 0.25:
            grp.append(words[i + 1])
        i += len(grp)
        st = grp[0][0]; en = words[i][0] if i < len(words) else grp[-1][1] + 0.4
        txt = " ".join(("{\\c&H00FFFF&}" + w.upper() + "{\\c&HFFFFFF&}") if re.sub(r"\W", "", w).lower() in keys else w.upper() for _, _, w in grp)
        ev.append(f"Dialogue: 0,{ts(st)},{ts(en)},W,,0,0,0,,{{\\fad(40,0)\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}}{txt}")
    open(path, "w").write(head + "\n".join(ev) + "\n")

def main(clip, script, out):
    sc = json.load(open(script))
    raw = sc["narration"]
    keys = {re.sub(r"\W", "", k).lower() for k in re.findall(r"\*([^*]+)\*", raw) for k in k.split()}
    text = raw.replace("*", "")
    tmp = tempfile.mkdtemp()
    mp3 = os.path.join(tmp, "n.mp3"); ass = os.path.join(tmp, "c.ass")
    words = asyncio.run(tts(text, sc.get("voice") or VOICE, mp3))
    if not words: raise SystemExit("E:tts")
    build_ass(words, keys, ass)
    nd = probe_dur(mp3); cd = probe_dur(clip)
    dur = max(nd + 0.8, min(cd, nd + 3))
    loop = ["-stream_loop", "-1"] if cd < dur else []
    vf = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:2,eq=brightness=-0.08[bg];"
          f"[b]scale={W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,subtitles='{ass}':fontsdir='{FONT_DIR}',format=yuv420p[v];"
          f"[0:a]volume=0.22[o];[1:a]volume=1.25,adelay=150|150[n];[o][n]amix=inputs=2:duration=longest:normalize=0[aout]")
    has_audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", clip], capture_output=True, text=True).stdout.strip()
    extra = []
    if os.path.exists(clip + ".mute"):   # source already has someone else's narration: drop it, soft music instead
        import glob, random
        songs = sorted(glob.glob(os.path.join(os.path.dirname(FONT_DIR), "music", "*.mp3")))
        if songs:
            extra = ["-ss", "15", "-i", random.choice(songs)]
            vf = vf.replace("[0:a]volume=0.22[o];", "[2:a]volume=0.14,afade=t=in:d=0.8[o];")
        else: has_audio = ""
    if not has_audio: vf = vf.replace("[0:a]volume=0.22[o];", "anullsrc=r=44100:cl=stereo[o];")
    cmd = ["ffmpeg", "-y", "-v", "error", *loop, "-i", clip, "-i", mp3, *extra, "-filter_complex", vf, "-map", "[v]", "-map", "[aout]",
           "-t", f"{dur:.2f}", "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True); print("R:ok")

if __name__ == "__main__": main(*sys.argv[1:4])
