"""Voice the demo: every subtitle line is spoken, placed in its own time window.

The cue timings come from the rendered subtitle file, so the narration always
lands on the picture it belongs to. A line that runs longer than its window is
re-synthesised a little faster (up to +30 %) instead of being time-stretched.

usage: python3 voiceover.py [--voice zh-CN-YunyangNeural] [--bed 0.12] [--out name.mp4]
"""
from __future__ import annotations

import argparse
import asyncio
import re
import subprocess
from pathlib import Path

import edge_tts

HERE = Path(__file__).parent
SRT = HERE / 'digital_employee_intro_cover.srt'
VIDEO = HERE / 'digital_employee_intro_cover.mp4'
BED = HERE / 'bed-cover.wav'
WORK = HERE / 'voice'
FPS = 30


def cues() -> list[tuple[float, float, str]]:
    rows = []
    blocks = re.split(r'\n\s*\n', SRT.read_text(encoding='utf-8').strip())
    for block in blocks:
        lines = [l for l in block.splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        m = re.match(r'(\d+):(\d+):(\d+),(\d+) --> (\d+):(\d+):(\d+),(\d+)', lines[1])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        rows.append((start, end, ''.join(lines[2:]).strip()))
    return rows


def duration(path: Path) -> float:
    out = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def rms(path: Path) -> float:
    out = subprocess.run(['ffmpeg', '-v', 'info', '-i', str(path), '-af', 'volumedetect', '-f', 'null', '-'],
                         capture_output=True, text=True)
    m = re.search(r'mean_volume: (-?[\d.]+) dB', out.stderr)
    return float(m.group(1)) if m else -99.0


async def synth(text: str, path: Path, voice: str, rate: int) -> None:
    for attempt in range(3):
        try:
            await edge_tts.Communicate(text, voice, rate=f'{rate:+d}%').save(str(path))
            if path.exists() and duration(path) > 0.3:
                return
        except Exception as exc:  # network hiccups, throttling
            if attempt == 2:
                raise
            await asyncio.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f'no audio for {text!r}')


def to_wav(src: Path, dst: Path) -> None:
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-ac', '1', '-ar', '48000',
                    '-c:a', 'pcm_s16le', str(dst)], check=True)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--voice', default='zh-CN-YunyangNeural')
    ap.add_argument('--bed', type=float, default=0.10, help='bed level relative to the voice')
    ap.add_argument('--out', default='digital_employee_intro_voiced.mp4')
    args = ap.parse_args()

    WORK.mkdir(exist_ok=True)
    rows = cues()
    total = duration(VIDEO)
    print(f'{len(rows)} cues, video {total:.2f}s, voice {args.voice}')

    clips = []
    prev_end = 0.0
    for i, (start, end, text) in enumerate(rows):
        window = end - start
        mp3 = WORK / f'c{i:02d}.mp3'
        wav = WORK / f'c{i:02d}.wav'
        await synth(text, mp3, args.voice, 0)
        took = duration(mp3)
        rate = 0
        if took > window * 0.98:
            rate = min(30, int((took / (window * 0.98) - 1) * 100) + 3)
            await synth(text, mp3, args.voice, rate)
            took = duration(mp3)
        to_wav(mp3, wav)
        # Sit a hair before the cue so the first syllable lands with the picture,
        # but never run into the line before it.
        at = max(start - 0.10, prev_end + 0.08)
        prev_end = at + duration(wav)
        clips.append({'path': wav, 'at': at, 'len': duration(wav), 'window': window, 'rate': rate})
        print(f'  {i + 1:2d} {at:6.2f}s  window {window:4.2f}s  speech {duration(wav):4.2f}s  rate {rate:+3d}%  {text[:22]}')

    # Every clip delayed to its cue, summed, then sat under the existing bed.
    inputs, graphs = [], []
    for i, clip in enumerate(clips):
        inputs += ['-i', str(clip['path'])]
        ms = int(round(clip['at'] * 1000))
        graphs.append(f'[{i}:a]adelay={ms}|{ms}[a{i}]')
    mix = ''.join(f'[a{i}]' for i in range(len(clips)))
    graph = ';'.join(graphs) + (
        f';{mix}amix=inputs={len(clips)}:normalize=0,apad,atrim=0:{total:.3f}[voice]')
    run = ['ffmpeg', '-v', 'error', '-y', *inputs, '-filter_complex', graph, '-map', '[voice]',
           '-ar', '48000', '-ac', '1', str(WORK / 'voice.wav')]
    subprocess.run(run, check=True)

    # Bed from the original cut, well under the voice; final loudness for web.
    subprocess.run([
        'ffmpeg', '-v', 'error', '-y', '-i', str(WORK / 'voice.wav'), '-i', str(BED),
        '-filter_complex',
        f'[1:a]volume={args.bed},apad,atrim=0:{total:.3f}[bed];'
        f'[0:a][bed]amix=inputs=2:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11,'
        f'afade=t=out:st={total - 0.6:.2f}:d=0.6[a]',
        '-map', '[a]', '-ar', '48000', '-ac', '1', '-c:a', 'pcm_s16le', str(WORK / 'mix.wav')],
        check=True)

    subprocess.run([
        'ffmpeg', '-v', 'error', '-y', '-i', str(VIDEO), '-i', str(WORK / 'mix.wav'),
        '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
        '-shortest', '-movflags', '+faststart', str(HERE / args.out)], check=True)
    print('rendered', HERE / args.out)


if __name__ == '__main__':
    asyncio.run(main())
