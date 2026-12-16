# CutBot editing engine

Give it a talking-head video and it gives back the edit, with the dead air and
the retakes cut out. When you say a line twice it keeps the last take. Optional
extras are captions placed off your face, your own b-roll laid over the video,
sound effects, colour tweaks, volume levelling and (experimental) AI-drawn
animated graphics.

This is the editing engine from CutBot, a hosted video-editing service, pulled
out on its own as a command-line tool and a Python module. The hosted service's
messaging, accounts and billing are not part of it.

```sh
python -m cutbot take.mov -o take.cut.mp4
```

## How it works

```mermaid
flowchart LR
    IN["take.mov"] --> SIL["silencedetect: dead air"]
    SIL --> RUNS["split into speech runs"]
    RUNS --> ASR["Phonon-2: every word with its timing"]
    ASR --> PLAN{"OPENAI_API_KEY set?"}
    PLAN -- yes --> AI["AI cut plan: last take wins, deliberate repeats stay"]
    PLAN -- no --> HEU["heuristic retake detection"]
    AI --> EDGE["cut-edge check"]
    HEU --> EDGE
    EDGE --> EXTRAS["optional: captions, b-roll, sound effects, graphics"]
    EXTRAS --> FF["ffmpeg render"]
    FF --> OUT["take.cut.mp4"]
```

```mermaid
flowchart TD
    subgraph Graphics ["Graphics, experimental"]
        P["plan beats from the transcript"] --> W["model writes a scene: canvas 2D or three.js 3D"]
        W --> R["native cards helper renders frames in WebKit"]
        R --> A["text-size audit"]
        A -- fails --> W
        A --> V["vision check of stills"]
        V -- fails, up to 3 tries --> W
        V -- passes --> C["frames composited over the video"]
    end
```


1. **Dead air.** ffmpeg's `silencedetect` finds the pauses. Pauses longer than
   the pace threshold (0.45s by default) are cut, with a little padding left
   around the speech.
2. **Speech runs.** The audio is split at finer pauses into "runs".
   [Phonon-2](https://huggingface.co/FermionResearch/Phonon-2) transcribes the
   whole clip once with a start and end time for every word, and each run gets
   the words that start in it. Phonon writes what was actually said, false
   starts and "um"s included, so a repeated line stays visible in the
   transcript.
3. **Retakes.** A heuristic (`cutbot/retakes.py`) marks a stretch of runs as an
   abandoned take when the speech right after it opens with nearly the same
   words. That covers false starts and full redos, and a line tried three times
   keeps only the third. Runs with sound but no words heard are never cut.
4. **Planning (optional AI).** With `OPENAI_API_KEY` set, an LLM gets the
   numbered runs plus the heuristic's suggestions and decides what to drop. It
   catches asides like "wait, let me redo that", keeps deliberate repetition,
   and follows free-form instructions ("keep the first take of the intro",
   "make it a bit warmer"). Without a key, or with `--no-ai`, the heuristic's
   suggestions are used as they are.
5. **Edge check.** Every cut point is checked against the room's noise floor
   and moved out into the quiet if a word is still audible there, so soft
   endings don't get clipped.
6. **Render.** One ffmpeg pass trims and joins the kept ranges, then lays on
   any b-roll, sound effects, colour grade, graphics and captions, and
   normalises loudness to -14 LUFS.

## Status

Solid. This is what the hosted service ran on every video:

- dead air removal and retake removal (heuristic, and AI-planned)
- the cut-edge check
- loudness levelling and the colour "look" adjustments
- captions (macOS: native `captions` helper, plus `faces` to keep them off the face)
- joining several clips into one video, with retakes found across clips

Works, but less battle-tested:

- `--broll` placement (AI-planned; your own clips and photos only)
- `--sfx` sound effects (AI-planned). The sound files aren't included, see
  [cutbot/assets/sfx/README.md](cutbot/assets/sfx/README.md)
- `--fillers`, which only cuts "um"/"uh" said on their own between pauses,
  because cutting one inside a run would clip the words around it

**Experimental:**

- `--graphics`. The AI picks the moments worth showing, writes a small
  canvas animation for each one against `cutbot/assets/graphics/runtime.js`
  and `RULEBOOK.md`, renders stills with the native `cards` helper (WebKit with
  the network blocked), and a vision check grades them. Failed scenes are sent
  back with fixes up to twice and then dropped. Expect many model calls per
  video (one plan, plus up to 3 writes and 3 checks per graphic), output
  quality that varies, and slow renders for full-screen scenes.
- 3D scenes. The runtime has a `render3d()` hook, and three.js is bundled in
  `cutbot/assets/graphics3d/` and added to a scene's page only when the scene
  uses `THREE`. The rulebook doesn't teach the model to use it yet, so treat it
  as a starting point.

Known limits: the AI prompts are written for short vertical talking-head
videos (Reels/TikTok/Shorts). Music, stickers and aspect-ratio changes aren't supported. Long
inputs work, but every step is sequential and runs locally except the AI calls.

## Requirements

- **Python 3.9+**, standard library only. CutBot itself has no pip
  dependencies, so there's no requirements file. (The transcriber below is a
  separate tool with its own Python.)
- **ffmpeg and ffprobe** (`brew install ffmpeg`).
- **Phonon-2**, Fermion Research's speech model, run through its `fermion`
  CLI. Install the CLI in its own environment (it needs Python 3.10+):

  ```sh
  python3.12 -m venv ~/.fermion && ~/.fermion/bin/pip install fermion-research
  # Apple silicon: add the MLX runtime, fermion's faster default there
  ~/.fermion/bin/pip install mlx mlx-audio mlx-lm soundfile scipy zstandard
  ```

  Then put `~/.fermion/bin` on your PATH or set
  `CUTBOT_FERMION=~/.fermion/bin/fermion`. The model (`phonon-2`) downloads
  from Hugging Face on first use; `fermion transcribe --download-only phonon-2`
  fetches it ahead of time. `CUTBOT_FERMION_MODEL` or `--phonon-model` picks
  another model name or a local model folder. CutBot stops with an error if
  `fermion` isn't installed, since retakes, captions and the AI plan all need
  the transcript.

  Licenses: the `fermion` CLI is Apache 2.0. The Phonon-2 weights are
  CC BY 4.0 (a quantized version of NVIDIA's
  [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3)),
  which allows commercial use and asks for attribution to Fermion Research if
  you redistribute the model. CutBot doesn't ship the weights; `fermion`
  downloads them.
- **macOS** for the native helpers: captions, face finding and graphics. The
  core cut (dead air, retakes, b-roll, sfx, look, loudness) is plain ffmpeg
  plus Python and should run anywhere those do. It has only been tested on
  macOS.
- **Optional: an OpenAI API key** in `OPENAI_API_KEY`, for the AI planner,
  b-roll, sfx and graphics. The default model is set in
  `cutbot/planner.py` (`DEFAULT_MODEL`). Override it with
  `CUTBOT_OPENAI_MODEL` or `--model`. Requests use the Responses API with
  `store: false`.

### Building the native helpers (macOS)

```sh
mkdir -p native/bin
swiftc -O -o native/bin/captions native/captions.swift   # burned-in captions (AppKit)
swiftc -O -o native/bin/faces    native/faces.swift      # face boxes (Vision), keeps captions/cards off the face
swiftc -O -o native/bin/cards    native/cards.swift      # renders graphics scenes to PNG frames (WebKit)
```

Xcode's command line tools are enough (`xcode-select --install`). The engine
looks in `native/bin/` by default, or in `CUTBOT_BIN_DIR`. A missing helper
switches off its feature with a warning and the rest of the edit still runs.

## Usage

```sh
# retakes + dead air (AI planner if OPENAI_API_KEY is set, heuristic otherwise)
python -m cutbot take.mov

# no network at all: heuristic retake cut only
python -m cutbot take.mov --no-ai -o out.mp4

# captions, tighter pacing, cut stand-alone ums
python -m cutbot take.mov --captions --pace tight --fillers

# free-form instructions for the planner
python -m cutbot take.mov -i "keep the first take of the intro and make it a little warmer"

# your own b-roll, placed by the planner
python -m cutbot take.mov --broll gym.mov --broll latte.jpg -i "gym clip when I talk about training"

# several clips as one video (a line redone in the next clip counts as a retake)
python -m cutbot part1.mov part2.mov --combine -o full.mp4

# experimental graphics
python -m cutbot take.mov --graphics

# see what it heard and decided
python -m cutbot take.mov --no-ai --dump take.json
```

By default the output goes next to the input as `INPUT.cut.mp4` (H.264/AAC,
same frame size). A JSON summary is printed to stdout and progress goes to
stderr (`-q` silences progress). Run `python -m cutbot --help` for every
option.

Flags such as `--captions`, `--pace` and `--graphics` override whatever the
planner chooses. Anything you leave unset is up to the planner when AI is on,
and stays at the default when it's off: normal pace, no captions, no
graphics, loudness levelling on.

To see what the retake heuristic does on its own:

```sh
python -m cutbot.retakes take.mov
```

As a library:

```python
from cutbot import engine
res = engine.edit("take.mov", "take.cut.mp4", use_ai=False, style={"captions": True})
print(res["kept"], res["drop"])
```

## Layout

```
cutbot/
  __main__.py      command line
  engine.py        analysis, cut decisions, edge check, rendering, captions, b-roll, sfx, graphics
  retakes.py       Phonon-2 transcription, speech runs, retake heuristic
  planner.py       OpenAI prompts and calls (cut plan, b-roll, sfx, graphics, scene writing/checking)
  assets/
    graphics/      scene runtime, design rulebook, vision-check rubric, example scenes
    graphics3d/    three.js build (MIT) for experimental 3D scenes
    sfx/           sound library description (audio not included)
native/            Swift sources for the macOS helpers (captions, faces, cards)
models/            optional local Phonon model folders (git-ignored)
```

## License

MIT, see [LICENSE](LICENSE). three.js is MIT, see
`cutbot/assets/graphics3d/LICENSE`.
