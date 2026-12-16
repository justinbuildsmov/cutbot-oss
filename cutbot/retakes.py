"""Retake detection: when a line is said more than once, keep the LAST take.

    python -m cutbot.retakes CLIP.mov   print speech runs, transcripts, and what gets dropped

Transcription is Phonon-2 (Fermion Research) through its `fermion` CLI, run once
over the whole clip. It writes what was said, false starts and "um"s included,
with a start and end time for every word. The audio's own pauses split the clip
into speech runs, and each run's text is the words that start in it.

A stretch of runs is an abandoned take when the speech right after it opens
with (nearly) the same words. That covers false starts ("so the reason... so
the reason that I...") and full-line redos alike. Chains collapse naturally, so
a line attempted three times keeps only the third.

This module is the no-AI path: its suggestions are used as-is with --no-ai, and
passed to the AI planner as hints otherwise.

Configuration (environment):
  CUTBOT_FERMION         the `fermion` CLI (default: fermion on PATH; pip install fermion-research)
  CUTBOT_FERMION_MODEL   model name or local folder (default: phonon-2, downloaded on first use)
"""
import json, os, re, shutil, subprocess, sys, tempfile
from difflib import SequenceMatcher

FERMION = os.environ.get("CUTBOT_FERMION") or shutil.which("fermion") or ""
_CACHED = os.path.expanduser("~/.cache/fermion/speech/FermionResearch__Phonon-2/model_phonon2_c4c_int6")
MODEL = os.environ.get("CUTBOT_FERMION_MODEL") or (_CACHED if os.path.isfile(os.path.join(_CACHED, "config.json")) else "phonon-2")
THREADS = os.environ.get("CUTBOT_THREADS") or str(max(2, (os.cpu_count() or 4) // 2))
NOISE, MIN_GAP, PAD = "-30dB", 0.18, 0.04   # run splitting (finer than dead-air cutting)
SIM = 0.6                 # word-level similarity for "same line"
MAX_SPAN_WORDS = 45       # longest abandoned take considered
MAX_SPAN_SECS = 25.0
MAX_SKIP_WORDS = 4        # a short aside between takes ("wait", "ugh") goes too

class TranscriberMissing(RuntimeError):
    """The `fermion` CLI isn't installed."""

def transcriber_problem():
    """Why transcription can't run, or "" if the `fermion` CLI is there."""
    if not (FERMION and (shutil.which(FERMION) or os.access(FERMION, os.X_OK))):
        return ("Phonon-2's `fermion` CLI not found; install it with `pip install fermion-research` "
                "(Python 3.10+) or set CUTBOT_FERMION")
    return ""

def transcribe(path):
    """Every word said in the clip: [(text, start s, end s)], [] when nothing is said.
    Raises TranscriberMissing when fermion isn't installed, RuntimeError when it fails."""
    if problem := transcriber_problem(): raise TranscriberMissing(problem)
    env = dict(os.environ, FERMION_QUIET_DEPRECATIONS="1")
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "a.wav")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", wav], check=True, capture_output=True, timeout=120)
        p = subprocess.run([FERMION, "transcribe", "--json", "--threads", THREADS, MODEL, wav],
                           capture_output=True, text=True, timeout=1800, env=env)
    try:
        data = json.loads(p.stdout[p.stdout.index("{"):])
    except ValueError:
        raise RuntimeError(f"fermion failed (exit {p.returncode}): {(p.stderr or p.stdout)[-300:]}") from None
    return [(w["text"].strip(), float(w["start"]), max(float(w["end"]), float(w["start"]) + 0.01))
            for w in data.get("words") or [] if re.search(r"\w", w.get("text", ""))]

def speech_runs(path, dur):
    p = subprocess.run(["ffmpeg","-hide_banner","-nostats","-i",path,"-vn",
                        "-af",f"silencedetect=noise={NOISE}:d={MIN_GAP}","-f","null","-"],
                       capture_output=True, text=True)
    runs, cursor = [], 0.0
    for kind, t in re.findall(r"silence_(start|end):\s*(-?[\d.]+)", p.stderr):
        t = max(0.0, float(t))
        if kind == "start":
            if t - cursor > 0.25: runs.append([cursor, t])
        else:
            cursor = t
    if dur - cursor > 0.25: runs.append([cursor, dur])
    return [[max(0.0, a - PAD), min(dur, b + PAD)] for a, b in runs]

def run_texts(runs, words):
    """Each speech run's text from the clip's words. A word goes to the one run it starts
    in (Phonon stretches a last word into the pause after it, so its end and middle can
    fall outside), else the nearest run within 0.4s. A run with sound but no words heard
    gets "" and is never cut as a retake (it's usually a word that couldn't be made out)."""
    got = [[] for _ in runs]
    for w, s, _e in words or []:
        if not runs: break
        dist = [0 if a - .15 <= s <= b else min(abs(s - a), abs(s - b)) for a, b in runs]
        k = min(range(len(runs)), key=dist.__getitem__)
        if dist[k] <= .4: got[k].append(w)
    return [" ".join(ws) for ws in got]

def transcribe_runs(path, runs):
    """Per-run transcripts (one Phonon pass over the whole clip)."""
    return run_texts(runs, transcribe(path)) if runs else []

def norm(s):
    # drop bracketed annotations like "(mumbles)", "[BLANK_AUDIO]"
    s = re.sub(r"[\(\[][^)\]]*[\)\]]", " ", s.lower())
    return re.sub(r"[^a-z0-9' ]", "", s).split()

def same_line(span, follow):
    """How strongly does `follow` open with the line in `span`? 0..1"""
    if len(span) < 2 or len(follow) < 2: return 0.0
    head = follow[:len(span)]
    if len(head) < len(span) * 0.8: return 0.0
    score = SequenceMatcher(None, span, head).ratio()
    # a restart sounds like the same opening words; keeps merely-similar
    # sentences ("number one is…" / "number two is…") from matching
    if span[:2] != head[:2] and SequenceMatcher(None, span[:3], head[:3]).ratio() < 0.7:
        score *= 0.5
    return score

def find_retakes(runs, texts):
    """Returns [(first_run, kept_run, score)]: runs first_run..kept_run-1 are
    abandoned attempts at the line that starts at kept_run."""
    W = [norm(t) for t in texts]
    n, out, i = len(runs), [], 0
    while i < n - 1:
        best, span = None, []
        for k in range(i, n - 1):
            span = span + W[k]
            if len(span) > MAX_SPAN_WORDS or runs[k][1] - runs[i][0] > MAX_SPAN_SECS: break
            for j in (k + 1, k + 2):
                if j >= n or (j == k + 2 and len(W[k + 1]) > MAX_SKIP_WORDS): break
                follow = [w for r in W[j:] for w in r][:len(span) + 2]
                s = same_line(span, follow)
                if s >= SIM and (best is None or s > best[2] + 0.05 or
                                 (s >= best[2] - 0.05 and j > best[1])):
                    best = (i, j, s)
        if best:
            out.append(best)
            i = best[1]       # the kept take may itself be redone later
        else:
            i += 1
    return out

def heuristic_drop(found):
    """Run indices the heuristic would remove."""
    return sorted({k for i, j, _ in found for k in range(i, j)})

def run_drop_ranges(runs, drop, dur):
    """Source-time ranges covering the given run indices, cut mid-pause."""
    out = []
    for k in sorted(drop):
        a = 0.0 if k == 0 else (runs[k-1][1] + runs[k][0]) / 2
        b = dur if k == len(runs) - 1 else (runs[k][1] + runs[k+1][0]) / 2
        if out and a <= out[-1][1] + 1e-6: out[-1][1] = b
        else: out.append([a, b])
    return out

def analyze(path, dur):
    """Runs, per-run transcripts, and the heuristic's suggested drops."""
    runs = speech_runs(path, dur)
    texts = transcribe_runs(path, runs)
    return runs, texts, heuristic_drop(find_retakes(runs, texts))

def drop_ranges(runs, found, dur):
    """Source-time ranges to remove, cut at the middle of the surrounding pauses."""
    def gap_mid(j):
        return 0.0 if j == 0 else (runs[j-1][1] + runs[j][0]) / 2
    return [[gap_mid(i), gap_mid(j)] for i, j, _ in found]

def detect(path, dur):
    """Returns (drop ranges, details, runs, texts): the standalone report below."""
    runs = speech_runs(path, dur)
    texts = transcribe_runs(path, runs)
    found = find_retakes(runs, texts)
    details = [{"from": round(runs[i][0], 2), "to": round(runs[j][0], 2),
                "dropped": " | ".join(texts[i:j]), "kept": texts[j], "score": round(s, 2)}
               for i, j, s in found]
    return drop_ranges(runs, found, dur), details, runs, texts

if __name__ == "__main__":
    src = sys.argv[1]
    dur = float(subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                                "-of","csv=p=0", src], capture_output=True, text=True).stdout)
    drops, details, runs, texts = detect(src, dur)
    for (a, b), t in zip(runs, texts):
        tag = "DROP" if any(x <= (a+b)/2 < y for x, y in drops) else "    "
        print(f"{tag} {a:6.2f}-{b:6.2f}  {t}")
    print(f"\n{len(details)} retake(s)")
    for d in details:
        print(f"  {d['from']:.2f}-{d['to']:.2f} (score {d['score']})\n    dropped: {d['dropped']!r}\n    kept   : {d['kept']!r}")
