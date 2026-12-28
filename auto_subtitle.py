#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto_subtitle.py
本地视频自动生成中文字幕（全离线流程）

流程:
  1. FFmpeg 提取音频 (16kHz 单声道 wav)
  2. faster-whisper 语音识别 (自动检测语言, 优先使用 GPU)
  3. Ollama 本地大模型逐批翻译成简体中文
  4. FFmpeg 将字幕作为软字幕轨封装进视频 (也可只输出 srt)

使用说明:
  支持日语 / 英语语音自动识别并翻译成简体中文，
  字幕默认只显示中文（--bilingual 可改为中+原文双语）。

用法示例:
  python auto_subtitle.py anime.mp4
  python auto_subtitle.py anime.mp4 --model-size medium --lang ja
  python auto_subtitle.py anime.mp4 --bilingual          # 中文+原文双语字幕
  python auto_subtitle.py anime.mp4 --no-translate       # 只识别不翻译
  python auto_subtitle.py anime.mp4 --srt-only           # 只输出 srt 文件

依赖:
  pip install faster-whisper
  翻译需要本地大模型服务，默认对接 llama.cpp 的 llama-server
  (OpenAI 兼容接口 http://127.0.0.1:8080)，模型名自动探测；
  也兼容任何 OpenAI 兼容服务 (LM Studio / Ollama 的 /v1 接口等)

模型获取:
  优先使用脚本目录下的 models/<模型名>/ 本地模型（完全离线）。
  若本地没有，脚本会从 hf-mirror 自动下载；
  网络受限时可改用 ModelScope 手动下载:
    modelscope download --model pengzhendong/faster-whisper-large-v3 ^
        --local_dir models/faster-whisper-large-v3
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

# 模型下载默认走 hf-mirror 镜像（huggingface.co 在国内常被拒连）。
# 如已自行设置 HF_ENDPOINT 环境变量则尊重用户设置。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

DEFAULT_FFMPEG = r"C:\TbTool\idm\M3U8 1.4.8 0508\ffmpeg.exe"


def app_dir():
    """程序根目录（兼容 PyInstaller 打包后的 exe 环境）"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def load_settings():
    """读取程序目录下的 settings.json（便携配置，换电脑后可改地址）"""
    p = os.path.join(app_dir(), "settings.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


SETTINGS = load_settings()
DEFAULT_API_URL = SETTINGS.get("api_url") or "http://127.0.0.1:8080"
# API Key：命令行 > 环境变量 > settings.json（本地模型服务一般不需要）
DEFAULT_API_KEY = (os.environ.get("OPENAI_API_KEY")
                   or SETTINGS.get("api_key") or "")

SYSTEM_PROMPT = (
    "你是专业的影视字幕翻译。用户会给出带编号的多行台词，"
    "请把每一行翻译成简体中文，严格保持 '编号|译文' 的格式输出，"
    "行数与编号必须一一对应，不要输出任何解释、空行或额外内容。"
    "必须使用简体中文，不要使用繁体字。"
    "译文要口语化、简练，符合字幕阅读习惯；人名等专有名词可保留原文。"
)


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- FFmpeg

def check_ffmpeg(ffmpeg_path):
    """按优先级查找 ffmpeg：程序目录 tools/ -> 指定路径 -> PATH"""
    candidates = [os.path.join(app_dir(), "tools", "ffmpeg.exe"), ffmpeg_path]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RuntimeError(
        "找不到 FFmpeg。请把 ffmpeg.exe 放到项目的 tools\\ 目录，"
        "或安装到系统 PATH，或用 --ffmpeg 参数指定完整路径"
    )


def probe_media(ffmpeg, path):
    """探测媒体文件时长与音轨信息"""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    info = {"duration": None, "audio_streams": []}
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", r.stderr or "")
    if m:
        info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    info["audio_streams"] = [ln.strip() for ln in (r.stderr or "").splitlines()
                             if "Audio:" in ln]
    return info


def fmt_dur(sec):
    if sec is None:
        return "未知"
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def extract_audio(ffmpeg, video, wav):
    # -map 0:a:0?        选择第一条音轨（防止广告/正片音轨分离时选错）
    # -af aresample=async=1  遇到时间戳断点自动补静音，避免只提取到前一段
    cmd = [ffmpeg, "-y", "-i", video, "-vn", "-sn", "-dn",
           "-map", "0:a:0?", "-af", "aresample=async=1",
           "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("音频提取失败:\n" + (r.stderr or "")[-2000:])


# ------------------------------------------------------------- Whisper

def setup_cuda_dlls():
    """让 ctranslate2 能找到 CUDA 运行库。
    优先使用工作目录下的 cuda_stub（可用 CUDA 13 的 dll 改名成 *_12.dll 复用），
    其次加入 llamaApp 目录；也可通过环境变量 CUDA_DLL_DIRS 追加目录。"""
    here = app_dir()
    dirs = []
    stub = os.path.join(here, "cuda_stub")
    if os.path.isdir(stub):
        dirs.append(stub)
    llama_app = r"C:\TbTool\llamaApp"
    if os.path.isdir(llama_app):
        dirs.append(llama_app)
    dirs += [d for d in os.environ.get("CUDA_DLL_DIRS", "").split(os.pathsep) if d]
    for d in dirs:
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        try:
            os.add_dll_directory(d)
        except Exception:
            pass


def load_whisper(model_size, force_cpu=False):
    from faster_whisper import WhisperModel
    # 优先使用本地 models/ 目录下的模型（如从 ModelScope 下载的）
    base = os.path.join(app_dir(), "models")
    for name in (model_size, "faster-whisper-" + model_size):
        local = os.path.join(base, name)
        if os.path.isdir(local):
            log(f"[whisper] 使用本地模型目录: {local}")
            model_size = local
            break
    attempts = ([("cpu", "int8")] if force_cpu
                else [("cuda", "int8_float16"), ("cpu", "int8")])
    last_err = None
    for device, compute_type in attempts:
        try:
            log(f"[whisper] 加载模型 {model_size} ({device}/{compute_type}) ...")
            model = WhisperModel(model_size, device=device, compute_type=compute_type)
            return model
        except Exception as e:
            text = str(e)
            # 模型文件下载/缓存问题与设备无关，换设备重试也没用
            if "ConnectError" in text or "locate the files" in text or "ConnectionError" in text:
                raise RuntimeError(
                    f"Whisper 模型 {model_size} 下载失败（本地未缓存）:\n{text}\n\n"
                    "解决办法任选其一:\n"
                    f"  1) 设置镜像后重试:  $env:HF_ENDPOINT='https://hf-mirror.com'\n"
                    f"  2) 先手动下载模型（任意支持 HF 下载的工具均可）\n"
                    f"  3) 换小一点的模型: --model-size medium 或 small"
                )
            last_err = e
            log(f"[whisper] {device}/{compute_type} 不可用: {e}")
    raise RuntimeError(f"Whisper 模型加载失败: {last_err}")


def load_wav_float32(path):
    """直接读取 16kHz 单声道 wav，返回 numpy float32 数组（绕开 PyAV 解码）"""
    import wave
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2:
            raise RuntimeError("仅支持 16bit 的 wav")
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def _speech_blocks(audio, sr=16000, max_block_sec=25, gap_sec=1.5):
    """用 VAD 找出语音段并合并成语句块（用于逐块检测语言）"""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    opts = VadOptions(min_silence_duration_ms=500, speech_pad_ms=100)
    stamps = get_speech_timestamps(audio, opts, sampling_rate=sr)
    blocks = []
    cur = None
    for s in stamps:
        start, end = s["start"] / sr, s["end"] / sr
        if cur is None:
            cur = [start, end]
        elif start - cur[1] <= gap_sec and end - cur[0] <= max_block_sec:
            cur[1] = end
        else:
            blocks.append(cur)
            cur = [start, end]
    if cur:
        blocks.append(cur)
    return blocks


def transcribe(wav, model_size, lang, force_cpu=False):
    if not force_cpu:
        setup_cuda_dlls()
    state = {"model": load_whisper(model_size, force_cpu=force_cpu), "cpu": force_cpu}
    audio = load_wav_float32(wav)
    sr = 16000
    kwargs = dict(
        language=lang,
        beam_size=5,
        vad_filter=bool(lang),
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,
    )

    def run(audio_data):
        # CUDA 失效后永久切到 CPU，避免反复用坏掉的 GPU 模型（会卡死）
        try:
            return state["model"].transcribe(audio_data, **kwargs)
        except RuntimeError as e:
            msg = str(e).lower()
            if state["cpu"] or not any(k in msg for k in ("cublas", "cudnn", "cuda")):
                raise
            log(f"[whisper] CUDA 运行库缺失，后续全部改用 CPU: {e}")
            from faster_whisper import WhisperModel
            state["model"] = load_whisper(model_size, force_cpu=True)
            state["cpu"] = True
            return state["model"].transcribe(audio_data, **kwargs)

    entries = []
    lang_counter = {}  # 语言 -> 秒数

    if lang:
        # 用户显式指定语言时，整段一次处理
        segments, info = run(audio)
        lang_counter[info.language] = len(audio) / sr
        for seg in segments:
            text = seg.text.strip()
            if text:
                entries.append({"start": seg.start, "end": seg.end, "text": text})
    else:
        # 自动模式：VAD 切块 -> 每块单独检测语言（适配混合语言视频）
        blocks = _speech_blocks(audio, sr)
        log(f"[whisper] 检测到 {len(blocks)} 个语音块")
        for i, (b_start, b_end) in enumerate(blocks, 1):
            si, ei = int(b_start * sr), int(b_end * sr)
            clip = audio[si:ei]
            if len(clip) < sr * 0.5:
                continue
            segments, info = run(clip)
            dur = (b_end - b_start)
            lang_counter[info.language] = lang_counter.get(info.language, 0.0) + dur
            count = 0
            for seg in segments:
                text = seg.text.strip()
                if text:
                    entries.append({"start": seg.start + b_start,
                                    "end": seg.end + b_start, "text": text})
                    count += 1
            log(f"[whisper] 块{i} ({fmt_dur(b_start)}~{fmt_dur(b_end)}): "
                f"{info.language} 概率{info.language_probability:.2f}，识别 {count} 句")

    dominant = max(lang_counter, key=lang_counter.get) if lang_counter else "unknown"
    log(f"[whisper] 识别完成，共 {len(entries)} 句，语言分布: "
        + ", ".join(f"{k}:{v:.0f}s" for k, v in sorted(lang_counter.items(), key=lambda x: -x[1])))
    return entries, dominant, lang_counter


# ------------------------------------------------------------ Translation

def auth_headers(api_key=None):
    """OpenAI 兼容接口的请求头（本地服务通常不需要 Key）"""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    return headers


AUTH_HINT = ("API Key 未填写或无效。请填写翻译接口的 API Key"
             "（本地模型服务如 llama.cpp / LM Studio 可留空）")


def detect_model(base_url, api_key=None):
    """通过 /v1/models 自动探测已加载的模型名"""
    try:
        req = urllib.request.Request(base_url.rstrip("/") + "/v1/models",
                                     headers=auth_headers(api_key))
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("data") or []
        if models:
            return models[0].get("id")
    except Exception as e:
        log(f"[translate] 自动探测模型失败: {e}")
    return None


def llm_chat(base_url, model, messages, api_key=None, timeout=300):
    """调用 OpenAI 兼容的 /v1/chat/completions 接口"""
    payload = {
        "messages": messages,
        "temperature": 0.2,
        "stream": False,
        "max_tokens": 2048,
        # 关闭 Qwen3 系模型的思考模式，大幅加快字幕翻译
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if model:
        payload["model"] = model

    def do_request(body):
        req = urllib.request.Request(
            base_url.rstrip("/") + "/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=auth_headers(api_key),
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        data = do_request(payload)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError(AUTH_HINT)
        if e.code == 400:
            # 服务端不认识 chat_template_kwargs，去掉后重试
            payload.pop("chat_template_kwargs", None)
            data = do_request(payload)
        else:
            raise
    return data["choices"][0]["message"]["content"]


def parse_numbered(text):
    """解析 '编号|译文' 格式的模型输出"""
    mapping = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^(\d+)\s*[|｜:：]\s*(.+)$", line)
        if m:
            mapping[int(m.group(1))] = m.group(2).strip()
    return mapping


def check_llm_server(base_url, api_key=None):
    """翻译前置检查：服务不可用则直接失败，避免逐句空转"""
    try:
        req = urllib.request.Request(base_url.rstrip("/") + "/v1/models",
                                     headers=auth_headers(api_key))
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
        return True
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError(AUTH_HINT)
        return True  # 其他 HTTP 错误说明服务在线，交给翻译阶段处理
    except Exception:
        return False


def translate_single(text, url, model, api_key=None):
    try:
        out = llm_chat(url, model, [
            {"role": "system", "content": "把下面这句台词翻译成简体中文，只输出译文，不要解释。"},
            {"role": "user", "content": text},
        ], api_key=api_key, timeout=120)
        return out.strip()
    except RuntimeError:
        raise  # 鉴权失败不能吞掉
    except urllib.error.HTTPError:
        return text
    except urllib.error.URLError:
        raise  # 连接问题必须上抛，不能静默吞掉
    except Exception:
        return text


def translate_entries(entries, url, model, api_key=None, batch_size=8):
    translated = []
    total = len(entries)
    if not check_llm_server(url, api_key):
        raise RuntimeError(
            f"翻译服务不可用 ({url})。请先启动本地模型服务:\n"
            "  双击运行 start_llama_server.bat（或打开 llama.app）后重试"
        )
    if not model:
        model = detect_model(url, api_key)
        log(f"[translate] 使用模型: {model or '(服务端默认)'}")
    for i in range(0, total, batch_size):
        batch = entries[i:i + batch_size]
        user_text = "\n".join(f"{j + 1}|{e['text']}" for j, e in enumerate(batch))
        mapping = {}
        try:
            out = llm_chat(url, model, [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
            ], api_key=api_key)
            mapping = parse_numbered(out)
        except RuntimeError:
            raise  # 鉴权失败立即中止，不要逐句重试
        except urllib.error.HTTPError as e:
            log(f"[translate] 批次 {i // batch_size + 1} 调用失败: {e}，将逐句重试")
            mapping = {}
        except urllib.error.URLError as e:
            raise RuntimeError(
                f"翻译服务连接中断 ({url}): {e}\n"
                "请确认 start_llama_server.bat（或 llama.app）仍在运行"
            )
        except Exception as e:
            log(f"[translate] 批次 {i // batch_size + 1} 调用失败: {e}，将逐句重试")
        for j, e in enumerate(batch):
            zh = mapping.get(j + 1)
            if not zh:
                try:
                    zh = translate_single(e["text"], url, model, api_key)
                except RuntimeError:
                    raise
                except urllib.error.URLError as err:
                    raise RuntimeError(
                        f"翻译服务连接中断 ({url}): {err}\n"
                        "请确认 start_llama_server.bat（或 llama.app）仍在运行"
                    )
            translated.append({"start": e["start"], "end": e["end"],
                               "text": e["text"], "zh": zh})
        log(f"[translate] 进度 {min(i + batch_size, total)}/{total}")
    return translated


# ------------------------------------------------------------------ SRT

def fmt_time(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(entries, bilingual=False):
    blocks = []
    for idx, e in enumerate(entries, 1):
        zh = e.get("zh") or e["text"]
        if bilingual and zh != e["text"]:
            text = f"{e['text']}\n{zh}"
        else:
            text = zh
        blocks.append(f"{idx}\n{fmt_time(e['start'])} --> {fmt_time(e['end'])}\n{text}")
    return "\n\n".join(blocks) + "\n"


def mux_subtitle(ffmpeg, video, srt, output):
    ext = os.path.splitext(output)[1].lower()
    sub_codec = "srt" if ext == ".mkv" else "mov_text"
    cmd = [
        ffmpeg, "-y",
        "-i", video,
        "-i", srt,
        "-map", "0", "-map", "1:0",
        "-c", "copy",
        "-c:s", sub_codec,
        "-metadata:s:s:0", "language=chi",
        "-metadata:s:s:0", "title=中文",
        output,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("字幕封装失败:\n" + (r.stderr or "")[-2000:])


def burn_subtitles(ffmpeg, video, srt, output):
    """把字幕烧录进画面（任何播放器都能看到，需重新编码）"""
    p = os.path.abspath(srt).replace("\\", "/").replace(":", "\\:")
    style = "FontName=Microsoft YaHei,FontSize=20,Outline=1"
    vf = f"subtitles='{p}':force_style='{style}'"
    cmd = [
        ffmpeg, "-y", "-i", video, "-vf", vf,
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "copy",
        output,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("硬字幕烧录失败（ffmpeg 需带 libass 支持）:\n"
                           + (r.stderr or "")[-2000:])


# ------------------------------------------------------------------ Main

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="本地视频自动中文字幕工具")
    parser.add_argument("video", help="输入视频文件路径")
    parser.add_argument("-o", "--output", default=None,
                        help="输出视频路径（默认: 原文件名.zh.mp4）")
    parser.add_argument("--cpu", action="store_true",
                        help="强制使用 CPU 识别（默认优先 GPU）")
    parser.add_argument("--model-size", default="large-v3",
                        help="whisper 模型大小: large-v3/medium/small (默认 large-v3)")
    parser.add_argument("--lang", default=None,
                        help="源语言: ja(日语)/en(英语)，默认自动检测")
    parser.add_argument("--api-url", default=DEFAULT_API_URL,
                        help=f"OpenAI 兼容接口地址 (默认 {DEFAULT_API_URL})")
    parser.add_argument("--llm", default=None,
                        help="翻译模型名，默认自动探测")
    parser.add_argument("--api-key", default=DEFAULT_API_KEY,
                        help="翻译接口 API Key（云端服务必填，本地服务留空）")
    parser.add_argument("--bilingual", action="store_true", help="生成中英双语字幕")
    parser.add_argument("--no-translate", action="store_true", help="只识别不翻译")
    parser.add_argument("--srt-only", action="store_true", help="只生成 srt，不封装视频")
    parser.add_argument("--burn", action="store_true",
                        help="烧录硬字幕（任何播放器可见，需重新编码）")
    parser.add_argument("--ffmpeg", default=DEFAULT_FFMPEG,
                        help="ffmpeg.exe 路径")
    args = parser.parse_args()

    video = os.path.abspath(args.video)
    if not os.path.isfile(video):
        log(f"错误: 找不到视频文件 {video}")
        sys.exit(1)

    stem, ext = os.path.splitext(os.path.basename(video))
    output = args.output or os.path.join(os.path.dirname(video), stem + ".zh" + ext)
    output = os.path.abspath(output)

    ffmpeg = check_ffmpeg(args.ffmpeg)
    log(f"FFmpeg: {ffmpeg}")
    log(f"输入: {video}")
    log(f"输出: {output}")

    tmpdir = tempfile.mkdtemp(prefix="auto_sub_")
    wav = os.path.join(tmpdir, "audio.wav")
    srt_path = os.path.join(tmpdir, "subtitle.srt")

    try:
        # 0. 探测媒体信息
        media = probe_media(ffmpeg, video)
        log(f"视频时长: {fmt_dur(media['duration'])}")
        for s in media["audio_streams"]:
            log(f"音轨: {s}")

        # 1. 提取音频
        log("\n[1/4] 提取音频 ...")
        extract_audio(ffmpeg, video, wav)
        audio_info = probe_media(ffmpeg, wav)
        log(f"提取音频时长: {fmt_dur(audio_info['duration'])}")
        if (media["duration"] and audio_info["duration"]
                and audio_info["duration"] < media["duration"] * 0.95):
            log("警告: 音频时长明显短于视频！可能是视频时间戳断裂导致，"
                "字幕会缺失后半部分。请把这段日志发给开发者排查。")

        # 2. 语音识别
        log("\n[2/4] 语音识别 ...")
        entries, lang, lang_counter = transcribe(wav, args.model_size, args.lang,
                                                 force_cpu=args.cpu)
        if not entries:
            log("错误: 没有识别到任何语音内容")
            sys.exit(1)
        log(f"识别范围: {fmt_dur(entries[0]['start'])} ~ "
            f"{fmt_dur(entries[-1]['end'])}（共 {len(entries)} 句）")
        if (media["duration"] and entries[-1]["end"] < media["duration"] * 0.8):
            log("警告: 最后一句字幕远早于视频结尾，后半部分没有识别到语音，"
                "请检查上面音频时长的诊断信息。")

        # 3. 翻译（全部是中文则跳过，任何非中文内容都翻译）
        non_zh = sum(v for k, v in lang_counter.items() if k != "zh")
        do_translate = not args.no_translate and non_zh > 0
        if do_translate:
            log(f"\n[3/4] 翻译为中文 (接口: {args.api_url}) ...")
            try:
                entries = translate_entries(entries, args.api_url, args.llm,
                                            api_key=args.api_key)
            except RuntimeError as e:
                log(f"\n错误: {e}")
                sys.exit(1)
        else:
            reason = "--no-translate" if args.no_translate else "语音全部为中文"
            log(f"\n[3/4] 跳过翻译（{reason}）")

        srt_text = build_srt(entries, bilingual=args.bilingual)
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write(srt_text)

        # 始终在输出目录保存一份 srt（播放器可直接外挂加载）
        final_srt = os.path.splitext(output)[0] + ".srt"
        with open(final_srt, "w", encoding="utf-8") as f:
            f.write(srt_text)
        log(f"SRT 已保存: {final_srt}")

        if args.srt_only:
            log("\n完成（仅输出 SRT）")
            return

        # 4. 封装软字幕 / 烧录硬字幕
        if args.burn:
            log("\n[4/4] 烧录硬字幕（重新编码，耗时较长）...")
            burn_subtitles(ffmpeg, video, srt_path, output)
            log(f"\n完成！输出文件: {output}（字幕已烧录进画面，任何播放器可见）")
        else:
            log("\n[4/4] 封装软字幕 ...")
            mux_subtitle(ffmpeg, video, srt_path, output)
            log(f"\n完成！输出文件: {output}")
            log("提示: 部分播放器（迅雷影音/系统播放器/浏览器）不显示 mov_text 软字幕，")
            log("      可换 VLC/PotPlayer 播放，或加 --burn 重新生成硬字幕版本，")
            log(f"      也可直接用同目录的 {os.path.basename(final_srt)} 外挂字幕")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
