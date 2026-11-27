"""Narration cut: the picture is re-paced to the voice, then the voice is mixed in.

The subtitles were written to be read; spoken at a natural pace they need about
1.5x the time the old cut gave them. So each segment is re-timed to the lines it
carries (slow motion where the voice needs room, as before where it does not),
subtitles are placed on the spoken words, and the bed sits under the voice.

Outputs:
    digital_employee_intro_voiced.mp4   the narrated cut
    digital_employee_intro_voiced.srt   subtitles on the new time codes
"""
from __future__ import annotations

import asyncio
import re
import subprocess
from pathlib import Path

import edge_tts

HERE = Path(__file__).parent
WORK = HERE / 'voice'
SRC = Path('/home/togo/.dsh/attachments/v1/files/15/15319421ff3a60bd12a336455d5fb08c5db403aa3d643d34a909b09d065151ae/2.mp4')
VOICE = 'zh-CN-YunyangNeural'
RATE = 8          # per cent, still an easy pace
FPS = 30
COVER_S = 4.0
LEAD, GAP, TAIL = 0.55, 0.30, 0.45
END_PAD, END_TAIL = 0.45, 0.55

SEGMENTS = [
    ('pain',  0.4,  8.9, '① 过去的做法', [
        '打开网页，就是一个完整的飞行器设计环境',
        '不用安装软件，也不用上传模型']),
    ('wing',  9.4, 18.4, None, [
        '以前要先建机身、再摆机翼、逐个调参数',
        '一个方案往往要花上大半天']),
    ('ask',  27.0, 31.2, '② 一句话下单', [
        '现在只要把需求交给数字员工',
        '吨位、翼展、翼面积、巡航速度，说清楚就行']),
    ('run',  36.0, 40.2, '③ 它自己动手', [
        '它自己查方法、算尺寸、摆部件，每一步都在真实模型上执行']),
    ('built', 50.0, 58.5, None, [
        '机身逐段成形，机翼、平尾、垂尾依次就位',
        '短舱吊在翼下，位置由它自己核算',
        '建完不是就完了，它会回头检查自己的成果']),
    ('report', 58.0, 69.5, '④ 自己挑错，再给结论', [
        '形状对不对、零件贴不贴合，都用数据说话',
        '气动结果分等级：可信、只能看趋势、不可用',
        '含糊的地方，它明确写出来',
        '改一版，就和上一版比一次']),
    ('files', 69.0, 77.4, '⑤ 交付即资产', [
        '交付的不只是模型，还有每个版本的对比',
        '打开就能接着改，不用从头再来',
        '哪个方案更好，数字已经说清楚了']),
]
CLOSING = '概念设计，从几天到几十分钟'
CLOSING_CARD = '所有版本与设计说明，都留在工作区'


def run(*args) -> None:
    subprocess.run([str(a) for a in args], check=True)


def probe(path: Path, key: str = 'format=duration') -> float:
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', key, '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip().splitlines()[0])


def ts(sec: float) -> str:
    h, m = int(sec // 3600), int(sec % 3600 // 60)
    return f"{h}:{m:02d}:{sec % 60:05.2f}"


def srt_ts(sec: float) -> str:
    h, m = int(sec // 3600), int(sec % 3600 // 60)
    s = int(sec % 60)
    return f"{h:02d}:{m:02d}:{s:02d},{int(round((sec - int(sec)) * 1000)):03d}"


async def synth_line(index: int, text: str) -> Path:
    """Speech for one line, silence trimmed off both ends."""
    mp3 = WORK / f'l{index:02d}.mp3'
    wav = WORK / f'l{index:02d}.wav'
    if not wav.exists():
        for attempt in range(3):
            try:
                await edge_tts.Communicate(text, VOICE, rate=f'{RATE:+d}%').save(str(mp3))
                if mp3.exists() and probe(mp3) > 0.3:
                    break
            except Exception:
                if attempt == 2:
                    raise
                await asyncio.sleep(1.5 * (attempt + 1))
        run('ffmpeg', '-v', 'error', '-y', '-i', mp3,
            '-af', 'silenceremove=start_periods=1:start_duration=0.02:start_threshold=-52dB:'
                   'stop_periods=-1:stop_duration=0.06:stop_threshold=-52dB,'
                   'afade=t=in:st=0:d=0.03',
            '-ac', '1', '-ar', '48000', '-c:a', 'pcm_s16le', wav)
    return wav


async def main() -> None:
    WORK.mkdir(exist_ok=True)
    lines: dict[str, list[tuple[Path, float, str]]] = {}
    n = 0
    for name, _, _, _, texts in SEGMENTS:
        bucket = []
        for text in texts:
            wav = await synth_line(n, text)
            bucket.append((wav, probe(wav), text))
            n += 1
        lines[name] = bucket
    closing = await synth_line(99, CLOSING)
    closing_len = probe(closing)

    # Lay every segment out on its own voice, then derive the picture speed.
    plan, t = [], COVER_S
    for name, a, b, chapter, texts in SEGMENTS:
        bucket = lines[name]
        speech = sum(d for _, d, _ in bucket) + GAP * (len(bucket) - 1)
        length = LEAD + speech + TAIL
        speed = (b - a) / length
        starts, cursor = [], t + LEAD
        for _, d, _ in bucket:
            starts.append(cursor)
            cursor += d + GAP
        plan.append({'name': name, 'in': a, 'out': b, 'speed': speed,
                     'start': t, 'end': t + length, 'chapter': chapter,
                     'lines': [(bucket[i][0], starts[i], bucket[i][1], bucket[i][2]) for i in range(len(bucket))]})
        prev_end = starts[-1] + bucket[-1][1]
        print(f"  {name:<7} {t:6.2f}-{t + length:6.2f}  x{speed:4.2f}  "
              f"({(b - a):4.1f}s source -> {length:5.1f}s)  speech ends {prev_end:6.2f}")
        t += length
    content_end = t
    total = content_end + END_PAD + closing_len + END_TAIL
    print(f'content {content_end:.2f}s  total {total:.2f}s')

    # --- picture -------------------------------------------------------------
    parts = []
    for i, row in enumerate(plan):
        parts.append(f"[0:v]trim={row['in']}:{row['out']},setpts=(PTS-STARTPTS)/{row['speed']:.6f},"
                     f"scale=1920:1080:flags=lanczos,fps={FPS},format=yuv420p[v{i}]")
    graph = ';'.join(parts) + f";{''.join(f'[v{i}]' for i in range(len(plan)))}concat=n={len(plan)}:v=1:a=0[content]"
    color = ['-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709']
    run('ffmpeg', '-v', 'error', '-y', '-i', SRC, '-filter_complex', graph, '-map', '[content]', '-an',
        '-c:v', 'libx264', '-crf', '16', '-preset', 'medium', *color, WORK / 'content.mp4')
    run('ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=c=0x0a0e14:s=1920x1080:r={FPS}',
        '-t', f'{END_PAD + closing_len + END_TAIL:.2f}', '-c:v', 'libx264', '-crf', '16', '-preset', 'medium',
        '-pix_fmt', 'yuv420p', *color, WORK / 'end.mp4')
    (WORK / 'parts.txt').write_text(''.join(
        f"file '{p}'\n" for p in (HERE / 'cover.mp4', WORK / 'content.mp4', WORK / 'end.mp4')))
    run('ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', WORK / 'parts.txt',
        '-c', 'copy', WORK / 'assembled.mp4')

    # --- subtitles on the spoken words ---------------------------------------
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,WenQuanYi Zen Hei,46,&H00FFFFFF,&H00FFFFFF,&H00101010,&H96000000,-1,0,0,0,100,100,1,0,3,2,0,2,120,120,96,1
Style: Chapter,WenQuanYi Zen Hei,34,&H00C9A227,&H00FFFFFF,&H00101010,&H50000000,-1,0,0,0,100,100,2,0,1,2,1,7,96,96,92,1
Style: Title,WenQuanYi Zen Hei,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,2,0,1,0,0,5,120,120,0,1
Style: Card,WenQuanYi Zen Hei,40,&H00B9C6D4,&H00FFFFFF,&H00101010,&H00000000,0,0,0,0,100,100,1,0,1,2,0,5,160,160,0,1
Style: CoverTitle,WenQuanYi Zen Hei,72,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,2,0,1,2,3,2,120,120,0,1
Style: CoverSub,WenQuanYi Zen Hei,34,&H00CFD9E2,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,2,0,1,1,2,2,120,120,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [
        f"Dialogue: 2,{ts(0)},{ts(COVER_S - 0.55)},CoverTitle,,0,0,0,,{{\\fad(0,350)\\an1\\move(120,1008,120,996,0,4000)}}智能飞行器概念设计数字员工",
        f"Dialogue: 2,{ts(0)},{ts(COVER_S - 0.55)},CoverSub,,0,0,0,,{{\\fad(0,350)\\an1\\move(126,1050,126,1042,0,4000)}}一句话，从需求到整机外形与气动数据",
    ]
    srt, n = [], 1
    for row in plan:
        if row['chapter']:
            events.append(f"Dialogue: 1,{ts(row['start'] + 0.15)},{ts(row['end'])},Chapter,,0,0,0,,{row['chapter']}")
        for i, (wav, at, d, text) in enumerate(row['lines']):
            nxt = row['lines'][i + 1][1] if i + 1 < len(row['lines']) else row['end'] - 0.04
            stop = max(at + 0.4, min(at + d + 0.22, nxt - 0.12))
            events.append(f"Dialogue: 3,{ts(at - 0.10)},{ts(stop)},Sub,,0,0,0,,{text}")
            srt.append(f"{n}\n{srt_ts(at - 0.10)} --> {srt_ts(stop)}\n{text}\n")
            n += 1
    end_at = content_end + END_PAD
    events.append(f"Dialogue: 2,{ts(end_at)},{ts(total)},Title,,0,0,0,,{CLOSING}")
    events.append(f"Dialogue: 2,{ts(end_at + 1.0)},{ts(total)},Card,,0,0,0,,{{\\pos(960,690)}}{CLOSING_CARD}")
    srt.append(f"{n}\n{srt_ts(end_at)} --> {srt_ts(end_at + closing_len)}\n{CLOSING}\n")
    (WORK / 'overlay.ass').write_text(head + '\n'.join(events) + '\n', encoding='utf-8')
    (HERE / 'digital_employee_intro_voiced.srt').write_text('\n'.join(srt), encoding='utf-8')

    run('ffmpeg', '-v', 'error', '-y', '-i', WORK / 'assembled.mp4', '-vf', 'ass=' + str(WORK / 'overlay.ass'),
        '-c:v', 'libx264', '-crf', '18', '-preset', 'medium', '-pix_fmt', 'yuv420p', *color,
        WORK / 'silent.mp4')

    # --- voice, then bed, then the mux ---------------------------------------
    inputs, graphs = [], []
    k = 0
    for row in plan:
        for wav, at, _, _ in row['lines']:
            inputs += ['-i', str(wav)]
            ms = int(round(at * 1000))
            graphs.append(f'[{k}:a]adelay={ms}|{ms}[v{k}]')
            k += 1
    inputs += ['-i', str(closing)]
    ms = int(round((end_at + 0.35) * 1000))
    graphs.append(f'[{k}:a]adelay={ms}|{ms}[v{k}]')
    mix = ''.join(f'[v{i}]' for i in range(k + 1))
    graph = ';'.join(graphs) + f';{mix}amix=inputs={k + 1}:normalize=0,apad,atrim=0:{total:.3f}[voice]'
    run('ffmpeg', '-v', 'error', '-y', *inputs, '-filter_complex', graph, '-map', '[voice]',
        '-ar', '48000', '-ac', '1', WORK / 'voice.wav')

    import build_cover as bc
    bc.build_bed(WORK / 'bed.wav', total)
    run('ffmpeg', '-v', 'error', '-y', '-i', WORK / 'voice.wav', '-i', WORK / 'bed.wav',
        '-filter_complex',
        f'[1:a]volume=0.10,apad,atrim=0:{total:.3f}[bed];'
        f'[0:a][bed]amix=inputs=2:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11,'
        f'afade=t=out:st={total - 0.8:.2f}:d=0.8[a]',
        '-map', '[a]', '-ar', '48000', '-ac', '1', '-c:a', 'pcm_s16le', WORK / 'mix.wav')
    run('ffmpeg', '-v', 'error', '-y', '-i', WORK / 'silent.mp4', '-i', WORK / 'mix.wav',
        '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
        '-shortest', '-movflags', '+faststart', HERE / 'digital_employee_intro_voiced.mp4')
    print('rendered', HERE / 'digital_employee_intro_voiced.mp4')


if __name__ == '__main__':
    asyncio.run(main())
