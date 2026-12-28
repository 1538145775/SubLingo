# 生成多语言测试视频：中文 -> 英语 -> 日语 -> 中文
import asyncio
import os
import subprocess
import sys

import edge_tts

FFMPEG = r"C:\TbTool\idm\M3U8 1.4.8 0508\ffmpeg.exe"
TMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_ml_tmp")
os.makedirs(TMP, exist_ok=True)

SEGMENTS = [
    ("seg1_zh.mp3", "zh-CN-XiaoxiaoNeural",
     "大家好，欢迎回到频道。这是视频开头的广告部分，用来测试中文字幕显示。"),
    ("seg2_en.mp3", "en-US-AriaNeural",
     "This is the middle part of the video, spoken entirely in English. "
     "Please make sure the subtitles are translated correctly into Chinese."),
    ("seg3_ja.mp3", "ja-JP-NanamiNeural",
     "こんにちは。ここからは日本語のパートです。字幕が正しく表示されるか確認しましょう。"),
    ("seg4_zh.mp3", "zh-CN-YunxiNeural",
     "最后一段又回到了中文。这次多语言测试到此结束，感谢大家的观看。"),
]


async def gen(path, voice, text):
    tts = edge_tts.Communicate(text, voice)
    await tts.save(path)
    print(f"OK {os.path.basename(path)}", flush=True)


for name, voice, text in SEGMENTS:
    asyncio.run(gen(os.path.join(TMP, name), voice, text))

# 拼接：段1 + 1.2s静音 + 段2 + 静音 + 段3 + 静音 + 段4
inputs = []
for name, _, _ in SEGMENTS:
    inputs += ["-i", os.path.join(TMP, name)]
silence_idx = len(SEGMENTS)
inputs += ["-f", "lavfi", "-t", "1.2", "-i", "anullsrc=r=24000:cl=mono"]
order = f"[0:a][{silence_idx}:a][1:a][{silence_idx}:a][2:a][{silence_idx}:a][3:a]"
fc = f"{order}concat=n=7:v=0:a=1[a]"

wav = os.path.join(TMP, "multi_audio.wav")
r = subprocess.run([FFMPEG, "-y"] + inputs + ["-filter_complex", fc, "-map", "[a]",
                    "-ar", "16000", "-ac", "1", wav],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
if r.returncode != 0:
    print(r.stderr[-1500:])
    sys.exit(1)

# 取得音频时长
probe = subprocess.run([FFMPEG, "-hide_banner", "-i", wav],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
import re
m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", probe.stderr)
dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
print(f"audio duration: {dur:.1f}s", flush=True)

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_multilang.mp4")
r = subprocess.run([FFMPEG, "-y",
                    "-f", "lavfi", "-i", f"color=c=black:s=640x360:r=25:d={dur:.2f}",
                    "-i", wav, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", out],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
if r.returncode != 0:
    print(r.stderr[-1500:])
    sys.exit(1)
print("DONE", out, flush=True)
