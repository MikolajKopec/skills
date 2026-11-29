#!/usr/bin/env python3
"""Prepare clean voice recordings for ElevenLabs voice cloning (IVC and PVC).

    python voice_clone_prep.py doctor
    python voice_clone_prep.py analyze INPUT [INPUT ...] --work DIR [--language pl]
                               [--model large-v3-turbo] [--device auto|cpu|cuda]
    python voice_clone_prep.py build --work DIR --mode pvc|ivc --out DIR
                               [--ivc-seconds 120] [--file-minutes 30] [--rms -20]
                               [--exclude NAME_OR_PATTERN ...]
    python voice_clone_prep.py check FILE.mp3 [FILE.mp3 ...] [--sample 80]

Common options: --threads N (FFmpeg and Whisper CPU threads), --nice (run with
lower process priority, children included).

analyze  INPUT is any audio or video file or a folder (searched recursively).
         Every phrase is transcribed with word timestamps and cut into clean
         chunks: fillers ("um", "uh", "yyy"...), untranscribed sounds, long
         pauses, false starts, repeated words and earlier takes of a line that
         is said again later are left out; chunks with clipping, background
         noise or music, or an unusual level are rejected. Results are cached
         per input in DIR, so analyze can be re-run with more inputs.
build    joins the accepted chunks with short pauses filled with the
         recording's own room tone, levels the files to the ElevenLabs range
         (about -20 dB RMS, true peak at most -3 dB) and writes MP3 192 kb/s
         mono 44.1 kHz.  ivc: one file from the best chunks (~2 min).  pvc:
         every accepted chunk, split into files of at most --file-minutes.
         Writes a map (where every piece comes from) and report.md, which
         flags inputs that look like another microphone or room.
check    measures each file (RMS, peak, true peak, loudness) and re-transcribes
         a random sample of pieces from the map: fillers that slipped through
         and words cut at piece edges are listed.
"""
import argparse
import bisect
import difflib
import fnmatch
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

SR = 16000            # analysis audio
OUT_SR = 44100        # output audio
HOP = 0.01            # level frames: 10 ms
MERGE_GAP = 0.30      # pauses shorter than this stay inside one phrase
MIN_PHRASE = 0.12
MAX_INNER_PAUSE = 0.6 # a longer pause splits a chunk (it is shortened on build)
MIN_CHUNK = 1.0       # seconds
MIN_WORDS = 3
RETAKE_WINDOW = 120.0
LEAD, TAIL = 0.08, 0.10
LEVEL_TOL = 6.0       # dB from the input's median speech level
NOISE_TOL = 10.0      # dB the local background may sit above the input's floor
MEDIA_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aif",
             ".aiff", ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".mxf"}
FILLERS = re.compile(r"^(y+|y+m+|y+h+m*|e+|e+m+|e+h+m*|ee+|h+m+|m+h*m+|u+h+|u+m+|a+h+|"
                     r"e+r+m*|a+m+|uhm|ehm|ähm|äh|euh|eh|ah|hm+|mhm|aha|em|ym|yy|yyy)$")
# Whisper drops fillers unless the prompt shows them; one short line per language
FILLER_PROMPTS = {
    "pl": "Yyy, eee, no więc, hmm, yyy, jakby.",
    "en": "Um, uh, so, hmm, uh, like.",
    "de": "Äh, ähm, also, hm, äh.",
    "es": "Eh, este, pues, mmm, eh.",
    "fr": "Euh, ben, hum, euh.",
    "it": "Ehm, cioè, mmm, eh.",
    "pt": "É, hum, tipo, éé.",
    "nl": "Eh, ehm, nou, hm.",
    "cs": "Ehm, no, hm, eee.",
    "uk": "Еее, ну, хм, еее.",
    "ru": "Эээ, ну, хм, эээ.",
}


def die(msg):
    sys.exit("error: " + msg)


def run(cmd, ok_codes=(0,)):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        die("%s not found. Install FFmpeg and make sure it is on PATH." % cmd[0])
    if p.returncode not in ok_codes:
        die("%s failed:\n%s" % (cmd[0], p.stderr[-2000:]))
    return p


def set_low_priority():
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL, inherited by FFmpeg
        else:
            os.nice(10)
    except Exception as e:
        print("could not lower priority: %s" % e)


def ff_threads(a):
    return ["-threads", str(a.threads)] if getattr(a, "threads", None) else []


# ---------------------------------------------------------------- inputs
def list_inputs(items, include=None):
    out = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            out += sorted(f for f in p.rglob(include or "*")
                          if f.is_file() and f.suffix.lower() in MEDIA_EXT)
        elif p.is_file():
            out.append(p)
        else:
            die("not found: %s" % it)
    seen, res = set(), []
    for f in out:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            res.append(r)
    if not res:
        die("no audio or video files in the given inputs")
    return res


def key_of(path):
    st = path.stat()
    h = hashlib.sha1(("%s|%d|%d" % (path, st.st_size, int(st.st_mtime))).encode("utf-8"))
    return path.stem[:40] + "-" + h.hexdigest()[:10]


def read_wav(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def extract(src, work, key, a):
    d = Path(work) / "src"
    d.mkdir(parents=True, exist_ok=True)
    w44, w16 = d / (key + ".wav"), d / (key + "-16k.wav")
    if not (w44.exists() and w16.exists()):
        run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + ff_threads(a) + ["-i", str(src),
             "-map", "0:a:0", "-ac", "1", "-ar", str(OUT_SR), "-c:a", "pcm_s16le", str(w44),
             "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(w16)])
    return w44, w16


def frame_db(x, sr):
    h = int(sr * HOP)
    n = len(x) // h
    return 20 * np.log10(np.sqrt((x[:n * h].reshape(n, h) ** 2).mean(1)) + 1e-9)


def levels(db):
    """Thresholds relative to this recording (room noise and voice level differ)."""
    floor = float(max(np.percentile(db, 5), -90))
    speech = float(np.percentile(db, 95))
    span = max(speech - floor, 20)
    return dict(floor=floor, speech=speech, quiet=floor + max(6, 0.3 * span),
                pause=floor + max(8, 0.45 * span), on=floor + max(12, 0.5 * span))


def runs(mask):
    m = np.concatenate([[False], mask, [False]]).astype(np.int8)
    d = np.diff(m)
    return list(zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]))


def find_phrases(db, lv):
    rs = []
    for s, e in runs(db > lv["quiet"]):
        if rs and (s - rs[-1][1]) * HOP < MERGE_GAP:
            rs[-1] = (rs[-1][0], e)
        else:
            rs.append((s, e))
    return [(s * HOP, e * HOP) for s, e in rs
            if (e - s) * HOP >= MIN_PHRASE and db[s:e].max() > lv["on"]]


# ---------------------------------------------------------------- whisper
def _nvidia_dll_dirs():
    """Windows: make CUDA libraries from pip packages visible to CTranslate2."""
    if os.name != "nt":
        return
    try:
        import nvidia
    except ImportError:
        return
    for root in nvidia.__path__:
        for b in Path(root).glob("*/bin"):
            os.add_dll_directory(str(b))
            os.environ["PATH"] = str(b) + os.pathsep + os.environ["PATH"]


def load_model(name, device, threads=0):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        die("faster-whisper is not installed: python -m pip install faster-whisper")
    if device in ("auto", "cuda"):
        _nvidia_dll_dirs()
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16")
            list(m.transcribe(np.zeros(SR, np.float32))[0])
            return m, "cuda"
        except Exception as e:
            if device == "cuda":
                die("GPU not usable: %s" % e)
            print("GPU not usable (%s) - using CPU." % str(e).splitlines()[0][:150])
    return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads or 0), "cpu"


def transcribe(model, audio, t0, t1, language):
    pad = np.zeros(int(SR * 0.3), np.float32)
    x = np.concatenate([pad, audio[int(t0 * SR):int(t1 * SR)], pad])
    segs, _ = model.transcribe(x, language=language, beam_size=5, temperature=0.0,
                               condition_on_previous_text=False, word_timestamps=True,
                               vad_filter=False, initial_prompt=FILLER_PROMPTS.get(language))
    words, lp = [], []
    for s in segs:
        lp.append(s.avg_logprob)
        for w in s.words or []:
            words.append({"w": w.word.strip(), "s": round(max(w.start - 0.3, 0) + t0, 3),
                          "e": round(max(w.end - 0.3, 0) + t0, 3), "p": round(float(w.probability), 3)})
    return words, (min(lp) if lp else -9.0)


def norm(w):
    return re.sub(r"[^\w]", "", w.lower())


def toks(words):
    return [norm(w["w"]) for w in words if norm(w["w"])]


def is_filler(w):
    t = norm(w["w"])
    return bool(t) and bool(FILLERS.match(t))


def unclear(words, logprob, voiced, dur):
    """Whisper invents words for coughs, clicks and breaths."""
    if not toks(words) or voiced < 0.1:
        return True
    if len(" ".join(w["w"] for w in words)) / max(dur, 0.05) > 30:
        return True
    mean_p = sum(w["p"] for w in words) / len(words)
    return len(words) <= 3 and mean_p < 0.75 and logprob < -0.5


def split_stumbles(g):
    """Cut stumbles out of a word run and split it there: the first attempt of
    a repeated word or phrase ("we we", "in this video, so, in this video"),
    a false start ("pro- problem") and words Whisper marks as broken off
    ("wit...", "ab-"). Returns (parts, removed words)."""
    t = [norm(w["w"]) for w in g]
    drop = set()
    for n in range(8, 0, -1):
        for i in range(len(t) - 2 * n + 1):
            if n == 1 and len(t[i]) < 3:
                continue
            for j in range(i + n, min(i + n + (0 if n == 1 else 2), len(t) - n) + 1):
                if t[i:i + n] == t[j:j + n] and not drop & set(range(i, j + n)):
                    drop |= set(range(i, j))
                    break
    for i, w in enumerate(g):
        raw = w["w"].strip()
        cut = raw.endswith(("...", "…", "-"))
        if cut:
            drop.add(i)
        elif i + 1 < len(g) and i not in drop:
            a, b = t[i], t[i + 1]
            if len(a) >= 4 and b.startswith(a) and len(b) - len(a) >= 2:
                drop.add(i)
    parts, cur = [], []
    for i, w in enumerate(g):
        if i in drop:
            if cur:
                parts.append(cur)
            cur = []
        else:
            cur.append(w)
    if cur:
        parts.append(cur)
    return parts, [g[i] for i in sorted(drop)]


# ---------------------------------------------------------------- analyze
def cmd_doctor(a):
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        print("%-15s %s" % (tool, path or "MISSING - install FFmpeg"))
        ok &= bool(path)
    if shutil.which("ffmpeg"):
        enc = run(["ffmpeg", "-hide_banner", "-encoders"]).stdout
        mp3 = "libmp3lame" in enc
        print("%-15s %s" % ("mp3 encoder", "libmp3lame" if mp3 else "MISSING - FFmpeg build without libmp3lame"))
        ok &= mp3
    try:
        import faster_whisper
        print("%-15s %s" % ("faster-whisper", faster_whisper.__version__))
        _, dev = load_model("tiny", "auto")
        print("%-15s %s" % ("device", dev))
    except SystemExit as e:
        print(e)
        ok = False
    print("OK" if ok else "Something is missing - see above.")
    sys.exit(0 if ok else 1)


def quietest(db, t0, t1):
    a = min(max(int(t0 / HOP), 0), len(db) - 1)
    b = min(max(int(t1 / HOP), a + 1), len(db))
    return (a + int(np.argmin(db[a:b]))) * HOP


def refine(db, lv, w_s, w_e, lo, hi, dur):
    """Chunk edges. Next to another word, filler or sound the cut goes to the
    quietest 10 ms between them (Whisper's word times are often 0.1 s off);
    otherwise it follows the voice a little past the word and adds a margin."""
    if w_s - lo < 0.35:
        s = quietest(db, lo, w_s + 0.03)
    else:
        i = int(w_s / HOP)
        stop = max(int((w_s - 0.25) / HOP), 0)
        while i > stop and db[i - 1] > lv["quiet"]:
            i -= 1
        s = max(i * HOP - LEAD, lo + 0.02, 0.0)
    if hi - w_e < 0.35:
        e = quietest(db, w_e - 0.03, hi) + HOP
    else:
        j, stop = int(w_e / HOP), min(int((w_e + 0.35) / HOP), len(db) - 1)
        while j < stop and db[j] > lv["quiet"]:
            j += 1
        e = min(j * HOP + TAIL, hi - 0.02, dur)
    return round(s, 3), round(max(e, s + 0.05), 3)


def gap_sounds(db, lv, t0, t1):
    """Voiced audio in a gap between two words that Whisper did not write down
    (an untranscribed filler, a loud breath, a click, a cough)."""
    a, b = t0 + 0.12, t1 - 0.08
    if b - a < 0.15:
        return []
    seg = db[int(a / HOP):int(b / HOP)]
    return [(a + s * HOP, a + e * HOP) for s, e in runs(seg > lv["on"]) if (e - s) * HOP >= 0.15]


def analyze_one(src, a, model, lang_opt):
    key = key_of(src)
    cache = Path(a.work) / "src" / (key + ".json")
    if cache.exists():
        print("cached: %s" % src.name)
        return json.loads(cache.read_text(encoding="utf-8"))
    print("== %s" % src)
    has_audio = run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                     "stream=index", "-of", "csv=p=0", str(src)], ok_codes=(0, 1)).stdout.strip()
    if not has_audio:
        print("  no audio stream - skipped")
        return None
    w44, w16 = extract(src, a.work, key, a)
    x16 = read_wav(w16)
    x44 = read_wav(w44)
    dur = len(x16) / SR
    db = frame_db(x16, SR)
    lv = levels(db)
    spans = find_phrases(db, lv)
    res = {"source": str(src), "key": key, "wav": str(w44), "duration": round(dur, 2),
           "floor": round(lv["floor"], 1), "speech": round(lv["speech"], 1),
           "chunks": [], "fillers": [], "sounds": []}
    if not spans:
        res["warning"] = "no speech found"
        cache.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        return res
    lang = lang_opt
    if not lang:
        sample = np.concatenate([x16[int(s * SR):int(e * SR)] for s, e in spans])[:30 * SR]
        _, info = model.transcribe(sample, beam_size=1, without_timestamps=True)
        lang = info.language
        print("language: %s (p=%.2f)" % (lang, info.language_probability))
    res["language"] = lang

    words, sounds, fillers = [], [], []
    for k, (s, e) in enumerate(spans):
        ws, lp = transcribe(model, x16, max(0, s - 0.1), min(dur, e + 0.1), lang)
        voiced = float((db[int(s / HOP):int(e / HOP)] > lv["on"]).sum() * HOP)
        if unclear(ws, lp, voiced, e - s):
            sounds.append((s, e, "unclear: " + " ".join(w["w"] for w in ws)[:40]))
            continue
        for w in ws:
            w["s"], w["e"] = max(w["s"], s - 0.1), min(max(w["e"], w["s"] + 0.02), e + 0.1)
            w["ph"] = k
            if not norm(w["w"]):
                continue
            if is_filler(w):
                fillers.append(w)
            else:
                words.append(w)
    words.sort(key=lambda w: w["s"])
    fillers.sort(key=lambda w: w["s"])
    print("  %d phrases, %d words, %d fillers" % (len(spans), len(words), len(fillers)))

    # obstacles: everything a chunk edge must not run into
    fl_s = [f["s"] for f in fillers]
    groups, cur = [], []
    for w in words:
        if cur:
            prev = cur[-1]
            gap = w["s"] - prev["e"]
            between = [f for f in fillers[bisect.bisect_left(fl_s, prev["s"]):] if f["s"] < w["s"]]
            snd = gap_sounds(db, lv, prev["e"], w["s"]) if not between else []
            if between or snd or gap > MAX_INNER_PAUSE:
                sounds += [(p, q, "untranscribed sound") for p, q in snd]
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    stumbled = []
    split = []
    for g in groups:
        parts, gone = split_stumbles(g)
        split += parts
        stumbled += gone
    groups = split

    obst = sorted([(w["s"], w["e"]) for w in words] + [(f["s"], f["e"]) for f in fillers]
                  + [(p, q) for p, q, _ in sounds])
    ob_s = [o[0] for o in obst]
    ob_e_sorted = sorted(o[1] for o in obst)
    chunks = []
    for g in groups:
        first, last = g[0], g[-1]
        # neighbours: whatever ends before the first word ends / starts after the last word starts
        i = bisect.bisect_right(ob_e_sorted, first["e"] - 0.001) - 1
        lo = ob_e_sorted[i] if i >= 0 else 0.0
        j = bisect.bisect_left(ob_s, last["s"] + 0.001)
        hi = ob_s[j] if j < len(ob_s) else dur
        s, e = refine(db, lv, first["s"], last["e"], lo, hi, dur)
        seg = db[int(s / HOP):int(e / HOP)]
        vo = seg[seg > lv["pause"]]
        rms = float(10 * np.log10(np.mean(10 ** (vo / 10)))) if len(vo) else -99.0
        win = db[max(int((s - 2) / HOP), 0):int((e + 2) / HOP)]
        local = float(np.percentile(win, 10))
        clip = x44[int(s * OUT_SR):int(e * OUT_SR)]
        hot = np.abs(clip) >= 0.995
        clipped = sum(1 for p, q in runs(hot) if q - p >= 3)
        chunks.append({"s": s, "e": e, "text": " ".join(w["w"] for w in g),
                       "words": [[w["w"], w["s"], w["e"], w["p"]] for w in g],
                       "p": round(float(np.mean([w["p"] for w in g])), 3),
                       "rms": round(rms, 1), "local_floor": round(local, 1), "clipped": clipped,
                       "sentence_end": bool(re.search(r"[.?!…]$", last["w"])), "status": "ok"})

    # rejections, first reason wins
    for c in chunks:
        ws = [{"w": w[0], "s": w[1]} for w in c["words"]]
        if c["e"] - c["s"] < MIN_CHUNK or len(toks(ws)) < MIN_WORDS:
            c["status"] = "too short"
        elif c["p"] < 0.5:
            c["status"] = "unclear speech"
        elif c["clipped"]:
            c["status"] = "clipping"
        elif c["local_floor"] > lv["floor"] + NOISE_TOL:
            c["status"] = "background noise or music"
    find_retakes(chunks)
    ok = [c["rms"] for c in chunks if c["status"] == "ok"]
    med = float(np.median(ok)) if ok else 0.0
    for c in chunks:
        if c["status"] == "ok" and abs(c["rms"] - med) > LEVEL_TOL:
            c["status"] = "level off (%+.0f dB)" % (c["rms"] - med)
    res["median_rms"] = round(med, 1)

    # room tone: the longest stretch of near-floor audio (for pauses on build)
    best = (0, 0)
    for p, q in runs(db < lv["floor"] + 4):
        if q - p > best[1] - best[0]:
            best = (p, q)
    res["room_tone"] = [round(best[0] * HOP + 0.02, 3), round(best[1] * HOP - 0.02, 3)]
    res["chunks"] = chunks
    profile(res, x44)
    res["chunks"] = chunks
    res["fillers"] = [[f["w"], f["s"], f["e"]] for f in fillers]
    res["sounds"] = [[round(p, 2), round(q, 2), r] for p, q, r in sounds]
    res["stumbles"] = [[w["w"], w["s"], w["e"]] for w in stumbled]
    kept = sum(c["e"] - c["s"] for c in chunks if c["status"] == "ok")
    print("  %d chunks, %d accepted, %.1f s of %.1f s kept" % (
        len(chunks), sum(c["status"] == "ok" for c in chunks), kept, dur))
    cache.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def find_retakes(chunks):
    """A line said again later: the later take wins. When only the ending of a
    chunk is said again at the start of the next one, the chunk is trimmed."""
    for i, c in enumerate(chunks):
        if c["status"] != "ok":
            continue
        a = [norm(w[0]) for w in c["words"] if norm(w[0])]
        for d in chunks[i + 1:]:
            if d["s"] - c["e"] > RETAKE_WINDOW:
                break
            b = [norm(w[0]) for w in d["words"] if norm(w[0])]
            if not b or d["status"] != "ok":
                continue
            head = b[:len(a) + 1]
            if difflib.SequenceMatcher(None, a, head, autojunk=False).ratio() >= 0.7:
                c["status"], c["detail"] = "retake (said again later)", "again at %.2f: %s" % (
                    d["s"], d["text"][:60])
                break
            if d is chunks[i + 1]:
                for k in range(1, len(a) - 2):
                    tail = a[k:]
                    sm = difflib.SequenceMatcher(None, tail, b[:len(tail)], autojunk=False)
                    if len(tail) >= 3 and sm.ratio() >= 0.8:
                        k += next(m.a for m in sm.get_matching_blocks() if m.size)   # first repeated word
                        real = [w for w in c["words"] if norm(w[0])]
                        if k >= MIN_WORDS:
                            c["e"] = round(min(c["e"], real[k][1] - 0.03), 3)
                            c["words"] = real[:k]
                            c["text"] = " ".join(w[0] for w in real[:k])
                            c["sentence_end"] = False
                            c["detail"] = "ending retaken at %.2f" % d["s"]
                        else:
                            c["status"] = "retake (said again later)"
                        break


def cmd_analyze(a):
    files = list_inputs(a.inputs, a.include)
    os.makedirs(a.work, exist_ok=True)
    print("%d input file(s)" % len(files))
    model, device = load_model(a.model, a.device, a.threads or 0)
    print("whisper %s on %s" % (a.model, device))
    results = [r for r in (analyze_one(f, a, model, a.language) for f in files) if r]
    idx = Path(a.work) / "analysis.json"
    old = json.loads(idx.read_text(encoding="utf-8")) if idx.exists() else {"inputs": []}
    keys = {r["key"] for r in results}
    merged = [r for r in old["inputs"] if r not in keys] + [r["key"] for r in results]
    idx.write_text(json.dumps({"inputs": merged, "model": a.model, "device": device},
                              indent=1), encoding="utf-8")
    tot = sum(r["duration"] for r in results)
    kept = sum(c["e"] - c["s"] for r in results for c in r["chunks"] if c["status"] == "ok")
    print("\nInputs: %s, accepted speech: %s" % (hms(tot), hms(kept)))
    print("PVC needs at least 30:00 of accepted speech (1-3 h recommended); IVC 1-2 min.")


def load_analysis(work):
    idx = Path(work) / "analysis.json"
    if not idx.exists():
        die("no analysis in %s - run analyze first" % work)
    keys = json.loads(idx.read_text(encoding="utf-8"))["inputs"]
    out = []
    for k in keys:
        p = Path(work) / "src" / (k + ".json")
        if p.exists():
            out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def hms(t):
    t = int(round(t))
    return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60) if t >= 3600 else "%d:%02d" % (t // 60, t % 60)


# ---------------------------------------------------------------- microphone check
BANDS = (("low", 80, 300), ("mid", 2000, 5000), ("high", 5000, 10000))


def profile(r, x=None):
    """Long-term spectrum of the accepted speech: dB of each band relative to
    80 Hz-16 kHz. Another microphone or room shows up as a different shape."""
    if "profile" in r:
        return r["profile"]
    ok = [c for c in r["chunks"] if c["status"] == "ok"]
    if not ok:
        return None
    if x is None:
        x = read_wav(r["wav"])
    y = np.concatenate([x[int(c["s"] * OUT_SR):int(c["e"] * OUT_SR)] for c in ok])
    n = 4096
    fr = len(y) // n
    if fr < 4:
        return None
    S = np.zeros(n // 2 + 1)
    for k in range(0, fr, 256):                      # in blocks, memory stays small
        blk = y[k * n:min(k + 256, fr) * n].reshape(-1, n) * np.hanning(n)
        S += (np.abs(np.fft.rfft(blk, axis=1)) ** 2).sum(0)
    f = np.fft.rfftfreq(n, 1 / OUT_SR)
    tot = S[(f >= 80) & (f < 16000)].sum() + 1e-12
    r["profile"] = {b: round(float(10 * np.log10(S[(f >= lo) & (f < hi)].sum() / tot + 1e-12)), 1)
                    for b, lo, hi in BANDS}
    return r["profile"]


def mic_outliers(inputs):
    """Inputs that differ from most of the set: spectrum shape (> 6 dB in a
    band), noise floor (> 8 dB) or speech level (> 6 dB). Returns {key: why}."""
    rs = [r for r in inputs if profile(r)]
    if len(rs) < 3:
        return {}

    def has_pauses(r):      # an already tightly cut file has no silence to measure the floor in
        return sum(c["e"] - c["s"] for c in r["chunks"] if c["status"] == "ok") < 0.8 * r["duration"]

    med = {b: float(np.median([r["profile"][b] for r in rs])) for b, _, _ in BANDS}
    fl = [r["floor"] for r in rs if has_pauses(r)]
    mfl = float(np.median(fl)) if fl else None
    mlv = float(np.median([r["median_rms"] for r in rs]))
    out = {}
    for r in rs:
        why = ["%s band %+.0f dB" % (b, r["profile"][b] - med[b]) for b, _, _ in BANDS
               if abs(r["profile"][b] - med[b]) > 6]
        if mfl is not None and has_pauses(r) and abs(r["floor"] - mfl) > 8:
            why.append("noise floor %+.0f dB" % (r["floor"] - mfl))
        # level alone is just gain (build evens it out); it only adds weight to other signs
        if why and abs(r["median_rms"] - mlv) > 6:
            why.append("speech level %+.0f dB" % (r["median_rms"] - mlv))
        if why:
            out[r["key"]] = ", ".join(why)
    return out


# ---------------------------------------------------------------- build
def measure(path, a=None):
    p = run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af",
             "ebur128=peak=true,astats", "-f", "null", "-"])
    err = p.stderr
    m = {}
    summ = err[err.rfind("Summary:"):]
    for k, rx in (("lufs", r"I:\s+(-?[\d.]+|-inf) LUFS"), ("true_peak", r"Peak:\s+(-?[\d.]+|-inf) dBFS")):
        r = re.search(rx, summ)
        m[k] = float(r.group(1)) if r and r.group(1) != "-inf" else None
    ov = err[err.rfind("Overall"):] if "Overall" in err else err
    for k, rx in (("rms", r"RMS level dB:\s+(-?[\d.]+|-inf)"), ("peak", r"Peak level dB:\s+(-?[\d.]+|-inf)")):
        r = re.search(rx, ov)
        m[k] = float(r.group(1)) if r and r.group(1) != "-inf" else None
    d = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)
    m["duration"] = round(int(d[-1][0]) * 3600 + int(d[-1][1]) * 60 + float(d[-1][2]), 1) if d else None
    return m


def score(c, med):
    d = c["e"] - c["s"]
    sc = c["p"] - 0.03 * abs(c["rms"] - med) - 0.01 * max(c["local_floor"] - c["floor"], 0)
    if d < 2.5:
        sc -= 0.15
    if d > 15:
        sc -= 0.1
    return sc


def fade(x, n):
    n = min(n, len(x) // 2)
    if n > 0:
        r = np.linspace(0, 1, n, dtype=np.float32)
        x[:n] *= r
        x[-n:] *= r[::-1]
    return x


def room(src, n, cache):
    rt = cache.get(src["key"])
    if rt is None:
        s, e = src["room_tone"]
        x = cache["_audio"][src["key"]][int(s * OUT_SR):int(e * OUT_SR)]
        rt = x if len(x) >= int(0.05 * OUT_SR) else np.zeros(OUT_SR, np.float32)
        cache[src["key"]] = rt
    reps = int(math.ceil(n / len(rt)))
    return fade(np.tile(rt, reps)[:n].copy(), int(0.01 * OUT_SR))


def cmd_build(a):
    inputs = load_analysis(a.work)
    if a.exclude:
        gone = [r for r in inputs if any(fnmatch.fnmatch(Path(r["source"]).name, p) or p in r["source"]
                                         for p in a.exclude)]
        inputs = [r for r in inputs if r not in gone]
        for r in gone:
            print("excluded: %s" % r["source"])
    pieces = []
    meds = [r["median_rms"] for r in inputs if r.get("median_rms") and
            any(c["status"] == "ok" for c in r["chunks"])]
    gmed = float(np.median(meds)) if meds else -20.0
    for r in inputs:
        for c in r["chunks"]:
            if c["status"] == "ok":
                c = dict(c, src=r["key"], source=r["source"], floor=r["floor"],
                         gain=gmed - r.get("median_rms", gmed))
                pieces.append(c)
    if not pieces:
        die("no accepted chunks - check the analysis")
    order = {r["key"]: i for i, r in enumerate(inputs)}
    if a.mode == "ivc":
        med = {r["key"]: r.get("median_rms", gmed) for r in inputs}
        ranked = sorted(pieces, key=lambda c: -score(c, med[c["src"]]))
        sel, tot = [], 0.0
        for c in ranked:
            if tot >= a.ivc_seconds:
                break
            sel.append(c)
            tot += c["e"] - c["s"]
        pieces = sel
    pieces.sort(key=lambda c: (order[c["src"]], c["s"]))
    gaps = [a.pause_after_sentence if p["sentence_end"] else a.pause for p in pieces]
    total = sum(c["e"] - c["s"] for c in pieces) + sum(gaps)
    if a.mode == "pvc":
        nfiles = max(1, int(math.ceil(total / (a.file_minutes * 60))))
        per = total / nfiles
        files, cur, acc = [], [], 0.0
        for c, g in zip(pieces, gaps):
            if cur and acc + (c["e"] - c["s"]) > per + 1 and len(files) < nfiles - 1:
                files.append(cur)
                cur, acc = [], 0.0
            cur.append((c, g))
            acc += c["e"] - c["s"] + g
        files.append(cur)
        names = ["pvc-%02d.mp3" % (i + 1) for i in range(len(files))]
    else:
        files, names = [list(zip(pieces, gaps))], ["ivc.mp3"]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    srcs = {r["key"]: r for r in inputs}
    cache = {"_audio": {}}
    results = []
    for name, group in zip(names, files):
        raw = out / (name + ".f32")
        mp = []
        sq, n_all, t = 0.0, 0, 0.0
        with open(raw, "wb") as fh:
            for c, g in group:
                r = srcs[c["src"]]
                if r["key"] not in cache["_audio"]:
                    cache["_audio"] = {r["key"]: read_wav(r["wav"])}    # one input in memory
                    for k in list(cache):
                        if k != "_audio":
                            del cache[k]
                x = cache["_audio"][r["key"]]
                seg = fade(x[int(c["s"] * OUT_SR):int(c["e"] * OUT_SR)].copy(), int(0.008 * OUT_SR))
                gain = np.float32(10 ** (c["gain"] / 20))
                pause = room(r, int(g * OUT_SR), cache)
                for part in (seg * gain, pause * gain):
                    fh.write(part.astype("<f4").tobytes())
                    sq += float(np.sum(part.astype(np.float64) ** 2))
                    n_all += len(part)
                d = len(seg) / OUT_SR
                mp.append([round(t, 2), round(t + d, 2), Path(c["source"]).name, c["s"], c["e"], c["text"]])
                t += d + len(pause) / OUT_SR
        rms = 10 * math.log10(sq / max(n_all, 1) + 1e-12)
        gain = a.rms - rms
        limit = -4.5
        dst = out / name
        for attempt in range(4):
            run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + ff_threads(a) +
                ["-f", "f32le", "-ar", str(OUT_SR), "-ac", "1", "-i", str(raw), "-af",
                 "volume=%.2fdB,alimiter=limit=%.4f:attack=5:release=60:level=0" % (gain, 10 ** (limit / 20)),
                 "-ar", str(OUT_SR), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", str(dst)])
            m = measure(dst)
            tp_ok = m["true_peak"] is not None and m["true_peak"] <= -3.0
            rms_ok = m["rms"] is not None and -23 <= m["rms"] <= -18
            if tp_ok and rms_ok:
                break
            if not tp_ok:
                limit -= (m["true_peak"] + 3.0) + 0.3
            if not rms_ok and m["rms"] is not None:
                gain += a.rms - m["rms"]
        raw.unlink()
        with open(out / (Path(name).stem + "-map.tsv"), "w", encoding="utf-8") as fh:
            fh.write("out_start\tout_end\tsource\tsrc_start\tsrc_end\ttext\n")
            for row in mp:
                fh.write("\t".join(str(v) for v in row) + "\n")
        m["file"], m["pieces"] = name, len(group)
        results.append(m)
        print("%s  %s  RMS %.1f dB  peak %.1f dB  true peak %.1f dB  %.1f LUFS  (%d pieces)" % (
            name, hms(m["duration"] or 0), m["rms"], m["peak"], m["true_peak"], m["lufs"], len(group)))
    write_report(a, inputs, results)


def write_report(a, inputs, results):
    out = Path(a.out)
    total_in = sum(r["duration"] for r in inputs)
    reasons, kept = {}, 0.0
    for r in inputs:
        for c in r["chunks"]:
            d = c["e"] - c["s"]
            if c["status"] == "ok":
                kept += d
            else:
                k = re.sub(r" \([+-]\d+ dB\)", "", c["status"])
                reasons.setdefault(k, [0, 0.0])
                reasons[k][0] += 1
                reasons[k][1] += d
        nf = len(r["fillers"])
        if nf:
            reasons.setdefault("filler words", [0, 0.0])
            reasons["filler words"][0] += nf
            reasons["filler words"][1] += sum(f[2] - f[1] for f in r["fillers"])
        st = r.get("stumbles", [])
        if st:
            reasons.setdefault("repeated words and false starts", [0, 0.0])
            reasons["repeated words and false starts"][0] += len(st)
            reasons["repeated words and false starts"][1] += sum(w[2] - w[1] for w in st)
        ns = len(r["sounds"])
        if ns:
            reasons.setdefault("untranscribed sounds (breath, cough, noise)", [0, 0.0])
            reasons["untranscribed sounds (breath, cough, noise)"][0] += ns
            reasons["untranscribed sounds (breath, cough, noise)"][1] += sum(s[1] - s[0] for s in r["sounds"])
    out_total = sum(m["duration"] or 0 for m in results)
    L = ["# Voice clone material: %s" % a.mode.upper(), "",
         "Inputs: %d files, %s. Accepted speech in the analysis: %s. Output: %d file(s), %s." % (
             len(inputs), hms(total_in), hms(kept), len(results), hms(out_total)), ""]
    if a.mode == "pvc" and out_total < 30 * 60:
        L += ["**Below the PVC minimum of 30 minutes.** Add more recordings and run analyze again.", ""]
    L += ["| File | Length | RMS dB | Peak dB | True peak dB | LUFS | Pieces |", "|---|---|---|---|---|---|---|"]
    for m in results:
        L.append("| %s | %s | %.1f | %.1f | %.1f | %.1f | %d |" % (
            m["file"], hms(m["duration"] or 0), m["rms"], m["peak"], m["true_peak"], m["lufs"], m["pieces"]))
    L += ["", "Target: -23 to -18 dB RMS, true peak at most -3 dB, MP3 192 kb/s.", "",
          "## Left out (whole analysis)", "", "| Reason | Count | Seconds |", "|---|---|---|"]
    for k, (n, d) in sorted(reasons.items(), key=lambda kv: -kv[1][1]):
        L.append("| %s | %d | %.0f |" % (k, n, d))
    L.append("| silence and long pauses | - | %.0f |" % max(
        total_in - kept - sum(d for _, d in reasons.values()), 0))
    odd = mic_outliers(inputs)
    L += ["", "## Inputs", "", "| File | Length | Accepted | Noise floor dB | Speech level dB | Language | Mic check |",
          "|---|---|---|---|---|---|---|"]
    for r in inputs:
        acc = sum(c["e"] - c["s"] for c in r["chunks"] if c["status"] == "ok")
        L.append("| %s | %s | %s | %.0f | %.0f | %s | %s |" % (
            Path(r["source"]).name, hms(r["duration"]), hms(acc), r["floor"], r.get("median_rms", 0),
            r.get("language", "-"), ("DIFFERS: " + odd[r["key"]]) if r["key"] in odd else "ok"))
    if odd:
        L += ["", "**Possibly another microphone or room:** %s. Listen to a piece from each (see the map) "
              "and, if it sounds different, build again with `--exclude NAME`." % ", ".join(
                  Path(r["source"]).name for r in inputs if r["key"] in odd)]
    L += ["", "Where every piece comes from: `*-map.tsv` (output time, source file, source time, text)."]
    (out / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    (out / "report.json").write_text(json.dumps({"mode": a.mode, "files": results, "left_out": reasons,
                                                 "input_seconds": total_in, "accepted_seconds": kept},
                                                ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + "\n".join(L))


# ---------------------------------------------------------------- check
def cmd_check(a):
    model = None
    for f in a.files:
        f = Path(f)
        m = measure(f)
        print("\n== %s  %s  RMS %.1f dB  peak %.1f dB  true peak %.1f dB  %.1f LUFS" % (
            f.name, hms(m["duration"] or 0), m["rms"], m["peak"], m["true_peak"], m["lufs"]))
        probs = []
        if m["rms"] is None or not -23 <= m["rms"] <= -18:
            probs.append("RMS outside -23..-18 dB")
        if m["true_peak"] is None or m["true_peak"] > -3.0:
            probs.append("true peak above -3 dB")
        mp = f.with_name(f.stem + "-map.tsv")
        if not mp.exists():
            print("no map file (%s) - only levels checked" % mp.name)
            continue
        rows = [l.rstrip("\n").split("\t") for l in mp.read_text(encoding="utf-8").splitlines()[1:]]
        random.seed(1)
        sample = rows if not a.sample or a.sample >= len(rows) else sorted(
            random.sample(rows, a.sample), key=lambda r: float(r[0]))
        if model is None:
            model, dev = load_model(a.model, a.device, a.threads or 0)
            print("whisper %s on %s" % (a.model, dev))
        tmp = f.with_name(f.stem + "-check16k.wav")
        run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + ff_threads(a) +
            ["-i", str(f), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(tmp)])
        x = read_wav(tmp)
        tmp.unlink()
        lang = a.language
        if not lang:
            _, info = model.transcribe(x[:30 * SR], beam_size=1, without_timestamps=True)
            lang = info.language
        found, edges, diffs = [], [], []
        for r in sample:
            s, e, exp = float(r[0]), float(r[1]), r[5]
            ws, _ = transcribe(model, x, max(0, s - 0.05), e + 0.05, lang)
            got = [norm(w["w"]) for w in ws if norm(w["w"])]
            want = [norm(w) for w in exp.split() if norm(w)]
            fl = [w for w in ws if is_filler(w)]
            if fl:
                found.append("%s  filler %s  (%s %s-%s)" % (hms(s), ", ".join(w["w"] for w in fl), r[2], r[3], r[4]))
            if want and got and (got[0] != want[0] or got[-1] != want[-1]):
                sm = difflib.SequenceMatcher(None, [w for w in got if not FILLERS.match(w)], want, autojunk=False)
                if sm.ratio() < 0.999:
                    edges.append("%s  heard \"%s\"  expected \"%s\"  (%s %s-%s)" % (
                        hms(s), " ".join(got), " ".join(want), r[2], r[3], r[4]))
            if want:
                diffs.append(difflib.SequenceMatcher(None, got, want, autojunk=False).ratio())
        print("checked %d of %d pieces, mean text match %.2f" % (len(sample), len(rows), float(np.mean(diffs)) if diffs else 0))
        print("fillers heard: %d" % len(found))
        for l in found:
            print("  " + l)
        print("first or last word differs (possible cut word, listen): %d" % len(edges))
        for l in edges:
            print("  " + l)
        for p in probs:
            print("PROBLEM: " + p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--threads", type=int, default=0, help="FFmpeg / Whisper CPU threads (0 = default)")
        p.add_argument("--nice", action="store_true", help="lower process priority")
        return p

    def whisper(p):
        p.add_argument("--model", default="large-v3-turbo")
        p.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
        p.add_argument("--language", help="e.g. en, pl (default: detected)")

    common(sub.add_parser("doctor"))
    p = common(sub.add_parser("analyze"))
    p.add_argument("inputs", nargs="+")
    p.add_argument("--work", required=True)
    p.add_argument("--include", help="file name pattern inside folders, e.g. \"*.wav\" or \"cam_*\"")
    whisper(p)
    p = common(sub.add_parser("build"))
    p.add_argument("--work", required=True)
    p.add_argument("--mode", required=True, choices=["ivc", "pvc"])
    p.add_argument("--out", required=True)
    p.add_argument("--ivc-seconds", type=float, default=120, help="speech in the IVC file (default 120)")
    p.add_argument("--file-minutes", type=float, default=30, help="max length of one PVC file")
    p.add_argument("--rms", type=float, default=-20, help="target RMS in dB (ElevenLabs: -23..-18)")
    p.add_argument("--pause", type=float, default=0.25, help="room tone between pieces, seconds")
    p.add_argument("--pause-after-sentence", type=float, default=0.45)
    p.add_argument("--exclude", nargs="+", default=[],
                   help="leave out inputs whose file name matches (pattern) or whose path contains this")
    p = common(sub.add_parser("check"))
    p.add_argument("files", nargs="+")
    p.add_argument("--sample", type=int, default=80, help="pieces to re-transcribe (0 = all)")
    whisper(p)
    a = ap.parse_args()
    if a.nice:
        set_low_priority()
    {"doctor": cmd_doctor, "analyze": cmd_analyze, "build": cmd_build, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
