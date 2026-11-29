---
name: voice-clone-prep
description: Use when the user wants to clone their own voice in ElevenLabs (Instant Voice Clone or Professional Voice Clone) and needs the training audio prepared from recordings they already have - videos, podcasts, voice memos, raw camera footage - or asks how much and what kind of audio a voice clone needs. Cuts out fillers ("um", "uh"), false starts, retakes, long pauses, clipped and noisy parts, levels the result to the ElevenLabs range and writes ready MP3 files plus a report. Any language. Does not upload anything.
license: MIT
compatibility: Needs Python 3.9+, FFmpeg (with libmp3lame) on PATH and the faster-whisper package. Runs on CPU; uses an NVIDIA GPU when available. The first run downloads a Whisper model (about 1.6 GB for large-v3-turbo).
---

# Voice clone prep

Turn existing recordings of one speaker into training audio for an ElevenLabs voice clone: only clean speech, one level, MP3 192 kb/s.

Script: `python "${CLAUDE_SKILL_DIR}/scripts/voice_clone_prep.py"` (use `python3` where `python` is Python 2 or missing). Below it is written as `voice_clone_prep.py`.

## What ElevenLabs wants

| | Instant (IVC) | Professional (PVC) |
|---|---|---|
| Length | 1-2 min (more than 3 min barely helps; minimum 10 s) | at least 30 min, ideally 1-3 h, in files of about 30 min |
| Plan | Starter and up | Creator and up; only your own voice, verified by reading lines |

Both: -23 to -18 dB RMS, true peak at most -3 dB, MP3 192 kb/s (WAV does not help), one speaker, no music, no reverb, one speaking style, no long pauses or fillers (the clone copies them).

## 0. Setup (once)

Run `voice_clone_prep.py doctor`. If something is missing, tell the user and offer the install command:

- FFmpeg: Windows `winget install Gyan.FFmpeg`, macOS `brew install ffmpeg`, Linux `sudo apt install ffmpeg`.
- Python package: `python -m pip install faster-whisper`.
- Optional NVIDIA GPU: `python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"` (about 2 GB). Without it everything runs on CPU, just slower.

## 1. Pick the recordings

Ask for files or folders and which clone (IVC, PVC or both). Use only recordings where:

- the user is the only voice (no guests, no voice-over of others, no music bed) - the script does not separate speakers;
- the same microphone and room were used, as far as the user knows; a different mic or a reverberant room makes the clone less consistent;
- the speaking style is the one they want from the clone (calm narration vs. energetic shorts).

If they have nothing suitable, give them this recording checklist: any decent microphone (USB or XLR) a hand span or two from the mouth, pop filter, a quiet room with soft surfaces (a wardrobe full of clothes or a duvet behind the mic works), the same mic, gain and distance in every session, 44.1 kHz or higher, no noise reduction or compression while recording. For PVC they need about 40+ min of raw speech to end up with 30 min.

## 2. Analyze

Pick a work folder outside the recordings, e.g. `voice-clone-work/`.

```
voice_clone_prep.py analyze INPUT [INPUT ...] --work WORK [--include "*.mp4"] [--language en]
```

- INPUT is a file or a folder (searched recursively). In folders full of exports or other people's audio, use `--include` with a name pattern (e.g. `"cam_*"`, `"*.wav"`).
- Results are cached per file, so you can run analyze again with more inputs; they are added to the same set.
- On CPU it takes roughly as long as the audio; add `--model small` for a quick pass. `--nice` lowers the process priority, `--threads N` limits CPU threads.
- At the end it prints the accepted speech. PVC needs 30 min of it; if it is less, tell the user how much is missing before building.

What gets left out: fillers, sounds Whisper did not write down (breaths, coughs, clicks, unclear speech), pauses over 0.6 s, repeated words and false starts (the first attempt is cut out), earlier takes of a line that is said again later (the last take wins), pieces shorter than 1 s or 3 words, pieces with clipping, with background noise or music (the background between words sits well above the file's own noise floor), and pieces more than 6 dB louder or quieter than the rest of that file (shouting, whispering, turning away). Details per file are in `WORK/src/*.json` (`status` of every chunk).

## 3. Build

```
voice_clone_prep.py build --work WORK --mode pvc --out OUT_PVC [--file-minutes 30] [--exclude NAME ...]
voice_clone_prep.py build --work WORK --mode ivc --out OUT_IVC [--ivc-seconds 120] [--exclude NAME ...]
```

- `--exclude` leaves inputs out of this build without analyzing again: a file name, a name pattern (`"interview_*"`) or any part of the path. Use it for inputs the Mic check flags or the user does not want.

- `pvc`: every accepted piece in recording order, split into equal files of at most `--file-minutes`.
- `ivc`: the best pieces (confident transcription, typical level, quiet background, 2.5-15 s) up to `--ivc-seconds` of speech, about 2 min with pauses.
- Pieces are joined with 0.25 s of the recording's own room tone (0.45 s after a sentence), so there is no digital silence. Every input is matched to the same speech level first, then the file is set to about -20 dB RMS and limited to a true peak below -3 dB.
- Output: `pvc-01.mp3`, `pvc-02.mp3`... or `ivc.mp3`, a `*-map.tsv` per file (output time, source file, source time, text) and `report.md` / `report.json`.

Read `report.md`. The **Mic check** column compares every input with the rest of the set: the shape of the speech spectrum (low, 2-5 kHz and 5-10 kHz bands, more than 6 dB off), the noise floor (more than 8 dB off; skipped for files already cut without pauses) and, as supporting evidence only, the speech level. `DIFFERS: ...` usually means another microphone, a camera's built-in mic, another room, or a processed export (a noise gate shows up as a far too low floor). A level difference alone is just gain and is evened out. The check only warns: flagged inputs stay in the build (level matched to the rest, sound otherwise untouched) until you exclude them. Tell the user which inputs differ, offer a piece from each to listen to (times are in the map), and unless they say the inputs are fine, build again with `--exclude` for them. One consistent microphone matters more than a few extra minutes.

## 4. Check

```
voice_clone_prep.py check OUT_PVC/pvc-01.mp3 [OUT_PVC/pvc-02.mp3 ...] [--sample 80]
```

It measures each file and re-transcribes a random sample of pieces (`--sample 0` = all). Read the lists:

- `fillers heard` - a filler that slipped through; usually a short "hmm" at a piece edge.
- `first or last word differs` - compare heard and expected text. A different spelling of the same word is Whisper, not a problem. An extra short word at the start or end, or a missing last syllable, means a cut at the wrong place: give the user the time and source from the line to listen to.
- `PROBLEM` lines - level outside the range; build again.

One or two edge issues in 30 minutes do not hurt a clone. Many of them in one source file usually mean that file is messy (lots of retakes); leave it out and build again.

## 5. Hand over

Tell the user: total length and number of files, levels (RMS, true peak), how much was left out and why (from the report), which inputs were used, and anything you would listen to. Then the upload steps, which they do themselves:

- IVC: ElevenLabs > Voices > Create a voice > Instant Voice Clone, upload `ivc.mp3`, confirm consent. Turn "Remove background noise" off if the material is clean.
- PVC: Voices > Create a voice > Professional Voice Clone, upload all `pvc-*.mp3` files, then verify by reading the lines shown, with the same mic and tone as in the recordings. Training takes a few hours. On Eleven v4 the PVC has to be fine-tuned separately.
- Keep the files: a clone cannot be downloaded, and cloning again from the same files gives a slightly different voice.

Do not upload anything yourself.
