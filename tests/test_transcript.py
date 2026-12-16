"""Word-timing side of transcription: Phonon words onto speech runs, retakes found from them,
Phonon's number quirks, and a clear error when `fermion` is missing.
Run: python3 tests/test_transcript.py   (CUTBOT_E2E=1 also runs Phonon on a spoken clip, macOS `say`)"""
import os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cutbot import engine, retakes

engine.VERBOSE = False
bad = 0
def check(name, got, want):
    global bad
    if got != want:
        bad += 1; print(f"FAIL {name}: got {got!r}, want {want!r}")

# What Phonon returns for "So the reason I built this. [pause] So the reason I built this app is to save time."
WORDS = [("So", 0.0, .16), ("the", .32, .48), ("reason", .48, .8), ("I", .8, .96), ("built", .96, 1.28),
         ("this", 1.28, 2.3),  # last word stretched into the pause: it still belongs to run 0
         ("So", 2.4, 2.56), ("the", 2.64, 2.8), ("reason", 2.8, 3.12), ("I", 3.12, 3.28), ("built", 3.28, 3.6),
         ("this", 3.6, 3.76), ("app", 3.76, 3.92), ("is", 3.92, 4.0), ("to", 4.0, 4.1), ("save", 4.1, 4.4),
         ("time.", 4.4, 4.8),
         ("Um", 5.5, 5.8)]
RUNS = [[0.0, 1.5], [2.35, 4.85], [5.45, 5.85], [7.0, 8.0]]   # the last run has sound but no words

texts = retakes.run_texts(RUNS, WORDS)
check("run_texts", texts, ["So the reason I built this", "So the reason I built this app is to save time.", "Um", ""])
check("run_texts no runs", retakes.run_texts([], WORDS), [])
check("run_texts no words", retakes.run_texts(RUNS, []), ["", "", "", ""])
check("run_texts far word dropped", retakes.run_texts([[0, 1]], [("hey", 3.0, 3.2)]), [""])
check("run_texts word just before run", retakes.run_texts([[1.0, 2.0]], [("hey", 0.9, 1.2)]), ["hey"])

check("retake found", retakes.heuristic_drop(retakes.find_retakes(RUNS, texts)), [0])
check("unheard empty run", engine.unheard(texts[3]), True)
check("unheard real run", engine.unheard(texts[1]), False)
check("keep_unheard", engine.keep_unheard([0, 3], texts), [0])

check("tidy_words", [w for w, _, _ in engine.tidy_words([("of1", 0, .4), (".9", .4, .6)])], ["of", "1.9"])

saved = retakes.FERMION
try:
    retakes.FERMION = ""
    check("problem names fermion", "fermion" in retakes.transcriber_problem(), True)
    try: retakes.transcribe("/nonexistent.mov"); check("transcribe raises", "returned", "raised")
    except retakes.TranscriberMissing: pass
    try: engine.phonon_words("/nonexistent.mov"); check("phonon_words raises", "returned", "raised")
    except engine.CutBotError as ex: check("error says install", "pip install fermion-research" in str(ex), True)
finally:
    retakes.FERMION = saved

if os.environ.get("CUTBOT_E2E") and shutil.which("say") and not retakes.transcriber_problem():
    with tempfile.TemporaryDirectory() as td:
        aiff, mp4 = os.path.join(td, "t.aiff"), os.path.join(td, "t.mp4")
        subprocess.run(["say", "-o", aiff, "So the reason I built this. [[slnc 700]] So the reason I built this app "
                        "is to save time on editing. [[slnc 700]] That's it, follow for more."], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", aiff, "-c:a", "aac", mp4], check=True)
        c = engine.analyze(mp4)
        check("e2e words heard", "editing" in " ".join(c["texts"]).lower(), True)
        check("e2e false start dropped", c["hint"], [0])

print("ok" if not bad else f"{bad} failed")
sys.exit(1 if bad else 0)
