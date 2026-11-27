"""Cover pass: open on a still of the finished model, then the demo.

Same timeline and copy as build2.py, except the 3 s black title card becomes a
4 s cover built from a WebVSP screenshot (cover.png), so the run starts on the
F-15C in the four-pane view before cutting to the live build.

Outputs (none of build2.py's files are touched):
    cover.mp4                       4 s, 1920x1080/30, slow push-in, fades
    cover-silent.mp4                cover + content + end, subtitles burned
    digital_employee_intro_cover.mp4 final with the generated bed
    digital_employee_intro_cover.srt
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

SRC = Path('/home/togo/.dsh/attachments/v1/files/15/15319421ff3a60bd12a336455d5fb08c5db403aa3d643d34a909b09d065151ae/2.mp4')
OUT = Path('/home/togo/WebVSP/demo-video')
COVER_PNG = OUT / 'cover.png'
COVER_S = 4.0
COLOR = ['-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709']
FPS, END_S = 30, 2.6

# name: (src_in, src_out, speed, chapter label, [(from_fraction, to_fraction, text)])
SEGMENTS = [
    ('pain',   0.4,  8.9, 1.0, '① 过去的做法', [
        (0.05, 0.45, '打开网页，就是一个完整的飞行器设计环境'),
        (0.50, 0.98, '不用安装软件，也不用上传模型')]),
    ('wing',   9.4, 18.4, 1.3, None, [
        (0.02, 0.50, '以前要先建机身、再摆机翼、逐个调参数'),
        (0.55, 0.98, '一个方案往往要花上大半天')]),
    ('ask',   27.0, 31.2, 1.0, '② 一句话下单', [
        (0.04, 0.46, '现在只要把需求交给数字员工'),
        (0.50, 0.98, '吨位、翼展、翼面积、巡航速度，说清楚就行')]),
    ('run',   36.0, 40.2, 3.0, '③ 它自己动手', [
        (0.05, 0.95, '它自己查方法、算尺寸、摆部件，每一步都在真实模型上执行')]),
    ('built', 50.0, 58.5, 0.9, None, [
        (0.02, 0.34, '机身逐段成形，机翼、平尾、垂尾依次就位'),
        (0.38, 0.70, '短舱吊在翼下，位置由它自己核算'),
        (0.74, 0.98, '建完不是就完了，它会回头检查自己的成果')]),
    ('report', 58.0, 69.5, 1.05, '④ 自己挑错，再给结论', [
        (0.02, 0.26, '形状对不对、零件贴不贴合，都用数据说话'),
        (0.30, 0.54, '气动结果分等级：可信、只能看趋势、不可用'),
        (0.58, 0.78, '含糊的地方，它明确写出来'),
        (0.81, 0.98, '改一版，就和上一版比一次')]),
    ('files', 69.0, 77.4, 1.0, '⑤ 交付即资产', [
        (0.03, 0.34, '交付的不只是模型，还有每个版本的对比'),
        (0.38, 0.70, '打开就能接着改，不用从头再来'),
        (0.74, 0.98, '哪个方案更好，数字已经说清楚了')]),
]


def timeline():
    rows, t = [], COVER_S
    for name, a, b, speed, chapter, cues in SEGMENTS:
        d = (b - a) / speed
        rows.append({'name': name, 'in': a, 'out': b, 'speed': speed, 'start': t, 'end': t + d,
                     'chapter': chapter, 'cues': cues})
        t += d
    return rows, t, t + END_S


def run(*args):
    subprocess.run(list(args), check=True)


def ts(sec: float) -> str:
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    return f"{h}:{m:02d}:{sec % 60:05.2f}"


def srt_ts(sec: float) -> str:
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = int(sec % 60)
    return f"{h:02d}:{m:02d}:{s:02d},{int(round((sec - int(sec)) * 1000)):03d}"


def make_cover() -> None:
    """Product shot on top, a quiet title band underneath, all in one 1920x1080 still."""
    band = (11, 15, 20)
    shot = Image.open(COVER_PNG).convert('RGB')
    # The screenshot is a window with a 1 px frame, rounded corners and a status bar;
    # drop the frame and the status bar, keep the four panes.
    shot = shot.crop((4, 4, shot.width - 4, 910))
    width = 1920
    shot = shot.resize((width, round(shot.height * width / shot.width)), Image.LANCZOS)
    # Lift it a touch: the app's own dark theme is what it is, but the first frame is
    # also the poster every player shows, so it has to read on its own.
    shot = ImageEnhance.Brightness(shot).enhance(1.12)
    shot = ImageEnhance.Contrast(shot).enhance(1.10)
    canvas = Image.new('RGB', (1920, 1080), band)
    mask = Image.new('L', shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, shot.width - 1, shot.height - 1], radius=10, fill=255)
    canvas.paste(shot, (0, 0), mask)
    y = shot.height
    draw = ImageDraw.Draw(canvas)
    draw.line([(0, y), (1920, y)], fill=(32, 40, 50), width=1)
    draw.rectangle([122, 936, 122 + 56, 936 + 4], fill=(201, 162, 39))
    canvas.save(OUT / 'cover-frame.png')
    run('ffmpeg', '-v', 'error', '-y', '-loop', '1', '-framerate', str(FPS), '-i', str(OUT / 'cover-frame.png'),
        '-vf', f'fade=t=out:st={COVER_S - 0.45:.2f}:d=0.45,format=yuv420p',
        '-t', f'{COVER_S:.2f}', '-c:v', 'libx264', '-crf', '16', '-preset', 'medium',
        *COLOR, str(OUT / 'cover.mp4'))


def make_content(rows) -> None:
    parts = []
    for index, row in enumerate(rows):
        parts.append(f"[0:v]trim={row['in']}:{row['out']},setpts=(PTS-STARTPTS)/{row['speed']},"
                     f"scale=1920:1080:flags=lanczos,fps={FPS},format=yuv420p[v{index}]")
    graph = ';'.join(parts) + f";{''.join(f'[v{i}]' for i in range(len(rows)))}concat=n={len(rows)}:v=1:a=0[content]"
    run('ffmpeg', '-v', 'error', '-y', '-i', str(SRC), '-filter_complex', graph,
        '-map', '[content]', '-an', '-c:v', 'libx264', '-crf', '16', '-preset', 'medium',
        *COLOR, str(OUT / 'content.mp4'))


def render_ass(rows, content_end, total) -> str:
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
Style: End,CJK,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,2,0,1,0,0,5,120,120,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [
        f"Dialogue: 2,{ts(0)},{ts(3.45)},CoverTitle,,0,0,0,,{{\\fad(0,350)\\an1\\move(120,1008,120,996,0,4000)}}智能飞行器概念设计数字员工",
        f"Dialogue: 2,{ts(0)},{ts(3.45)},CoverSub,,0,0,0,,{{\\fad(0,350)\\an1\\move(126,1050,126,1042,0,4000)}}一句话，从需求到整机外形与气动数据",
    ]
    for row in rows:
        if row['chapter']:
            events.append(f"Dialogue: 1,{ts(row['start'] + 0.2)},{ts(row['end'])},Chapter,,0,0,0,,{row['chapter']}")
        span = row['end'] - row['start']
        for start_f, end_f, text in row['cues']:
            events.append(f"Dialogue: 3,{ts(row['start'] + span * start_f)},{ts(row['start'] + span * end_f)},Sub,,0,0,0,,{text}")
    events.append(f"Dialogue: 2,{ts(content_end + 0.2)},{ts(total)},Title,,0,0,0,,概念设计，从几天到几十分钟")
    events.append(f"Dialogue: 2,{ts(content_end + 0.8)},{ts(total)},Card,,0,0,0,,{{\\pos(960,690)}}所有版本与设计说明，都留在工作区")
    return head + '\n'.join(events) + '\n'


def render_srt(rows, content_end) -> str:
    out, n = [], 1
    for row in rows:
        span = row['end'] - row['start']
        for start_f, end_f, text in row['cues']:
            out.append(f"{n}\n{srt_ts(row['start'] + span * start_f)} --> {srt_ts(row['start'] + span * end_f)}\n{text}\n")
            n += 1
    out.append(f"{n}\n{srt_ts(content_end + 0.2)} --> {srt_ts(content_end + 2.2)}\n概念设计，从几天到几十分钟\n")
    return '\n'.join(out)


def build_bed(path: Path, seconds: float) -> None:
    voices = [110.0, 110.3, 164.8, 164.4, 220.0, 219.6, 329.6]
    inputs: list[str] = []
    for freq in voices:
        inputs += ['-f', 'lavfi', '-i', f'sine=frequency={freq}:duration={seconds}:sample_rate=48000']
    mix = ''.join(f'[{index}:a]' for index in range(len(voices)))
    graph = (f'{mix}amix=inputs={len(voices)}:duration=longest,volume=0.35,tremolo=f=0.12:d=0.35,'
             f'lowpass=f=820,afade=t=in:st=0:d=2.5,afade=t=out:st={seconds - 3:.2f}:d=3[a]')
    run('ffmpeg', '-v', 'error', '-y', *inputs, '-filter_complex', graph,
        '-map', '[a]', '-t', f'{seconds:.2f}', str(path))


def main() -> None:
    rows, content_end, total = timeline()
    print(f"cover {COVER_S:.1f}s  content {content_end - COVER_S:.2f}s  total {total:.2f}s")

    make_cover()
    make_content(rows)
    (OUT / 'parts-cover.txt').write_text(
        ''.join(f"file '{OUT / n}'\n" for n in ('cover.mp4', 'content.mp4', 'end.mp4')))
    run('ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(OUT / 'parts-cover.txt'),
        '-c', 'copy', str(OUT / 'assembled-cover.mp4'))
    (OUT / 'overlay-cover.ass').write_text(render_ass(rows, content_end, total), encoding='utf-8')
    (OUT / 'digital_employee_intro_cover.srt').write_text(render_srt(rows, content_end), encoding='utf-8')
    run('ffmpeg', '-v', 'error', '-y', '-i', str(OUT / 'assembled-cover.mp4'),
        '-vf', 'ass=' + str(OUT / 'overlay-cover.ass'), '-c:v', 'libx264', '-crf', '18', '-preset', 'medium',
        '-pix_fmt', 'yuv420p', *COLOR, str(OUT / 'cover-silent.mp4'))
    build_bed(OUT / 'bed-cover.wav', total)
    run('ffmpeg', '-v', 'error', '-y', '-i', str(OUT / 'cover-silent.mp4'), '-i', str(OUT / 'bed-cover.wav'),
        '-filter_complex', '[1:a]volume=0.45[a]', '-map', '0:v', '-map', '[a]',
        '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-shortest', '-movflags', '+faststart',
        str(OUT / 'digital_employee_intro_cover.mp4'))
    print('rendered', OUT / 'digital_employee_intro_cover.mp4')


if __name__ == '__main__':
    main()
