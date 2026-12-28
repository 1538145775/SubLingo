# SubLingo

> 给没有字幕的日语 / 英语视频（番剧、电影、录播）自动生成简体中文字幕。
> 语音识别全程本地运行，翻译可接本地大模型，也可接任意 OpenAI 兼容接口。

只想要一份能直接外挂的 `.srt`，或者一条字幕已经压进画面的新视频，都可以。

```mermaid
flowchart LR
    A[视频] --> B[FFmpeg 提取音频<br/>16kHz 单声道]
    B --> C[VAD 切分语音块<br/>逐块检测语言]
    C --> D[faster-whisper<br/>large-v3 识别]
    D --> E[大模型批量翻译<br/>OpenAI 兼容接口]
    E --> F1[.srt 外挂字幕]
    E --> F2[软字幕 mp4]
    E --> F3[硬字幕 mp4]
```

## 特性

- **混合语言视频不会翻车**：按 VAD 语音块逐块检测语言，开头是中文广告、正片是日语也能各自识别（这是本项目最初要解决的核心问题）
- **三种输出**：外挂 `.srt`（最快）、软字幕封装（`-c copy`，秒级完成）、硬字幕烧录（任何播放器可见）
- **GPU 优先，自动降级**：优先 CUDA + `int8_float16`，缺运行库时自动切 CPU，不会直接崩
- **图形界面 + 命令行**：双击即用的 Tkinter 界面，也支持批处理和脚本调用
- **可打包成免安装 exe**：PyInstaller 产出两个 exe，目标机器不需要装 Python
- **全本地可选**：识别本地跑，翻译可指向本机 llama.cpp / LM Studio，视频不出机器

## 快速开始

### 方式一：便携版（目标机器无需 Python）

1. 下载 **[SubLingo-v1.0.0-portable-win64.zip](https://github.com/1538145775/SubLingo/releases/download/v1.0.0/SubLingo-v1.0.0-portable-win64.zip)**（178 MB，内置 Python 运行时 + FFmpeg），
   或到 [Releases](https://github.com/1538145775/SubLingo/releases) 看全部版本
2. 解压后双击 `视频字幕工具.exe`——整个文件夹一起移动，别只拷 exe
3. 填翻译服务地址（和 Key，如果用云端），选视频，开始

可选完整性校验：

```text
SHA256  C3FA6972B5A20CF69BC9962E657F039B67ECB314F616C89793B5769223116F2B
```

```powershell
Get-FileHash .\SubLingo-v1.0.0-portable-win64.zip -Algorithm SHA256
```

### 方式二：源码运行

```bash
pip install -r requirements.txt
python subtitle_gui.pyw            # 图形界面
# 或
python auto_subtitle.py 视频.mp4    # 命令行
```

需要 **Python 3.10+** 和 **FFmpeg**：

- 把 `ffmpeg.exe` 放到项目下的 `tools/` 目录（推荐，程序优先用它）
- 或安装到系统 PATH
- 或用 `--ffmpeg` 指定完整路径

`tools/`、`models/`、`dist/` 都在 `.gitignore` 里，需要自己准备。

## 配置翻译服务

程序只负责“识别 + 调用接口”，不内置大模型。接口必须是 OpenAI 兼容的，任选一种：

| 场景 | 地址示例 | Key |
|---|---|---|
| 本机 llama.cpp（`llama-server -m 模型.gguf --port 8080`） | `http://127.0.0.1:8080` | 留空 |
| LM Studio（开启 Local Server） | `http://127.0.0.1:1234` | 留空 |
| 局域网另一台机器 | `http://192.168.1.10:8080` | 按需 |
| 云端 API（DeepSeek / 通义 / 智谱 / OpenAI…） | `https://api.deepseek.com` | 必填 |

配置写在 `settings.json`（由 `settings.example.json` 复制改名）：

```json
{
  "api_url": "http://127.0.0.1:8080",
  "api_key": ""
}
```

优先级：`--api-key` > 环境变量 `OPENAI_API_KEY` > `settings.json`。

几个实现细节：

- Key 错误或缺失会**立刻中止**并报错，不会把原文当译文写进字幕
- 模型名通过 `/v1/models` 自动探测，探测失败则用服务端默认；也可用 `--llm` 指定
- 请求默认带 `chat_template_kwargs.enable_thinking = false`（关闭 Qwen3 思考模式，实测从 3885 tokens/94s 降到 32 tokens/1.7s）；服务端返回 400 时会自动去掉该字段重试
- `settings.json` 含明文 Key，已加入 `.gitignore`

## 语音识别模型

默认 `large-v3`，加载顺序：

1. 本地 `models/large-v3/` 或 `models/faster-whisper-large-v3/`（完全离线）
2. 都没有则从 `hf-mirror.com` 自动下载

国内网络受限时用 ModelScope 下载（实测 43MB/s）：

```bash
modelscope download --model pengzhendong/faster-whisper-large-v3 \
    --local_dir models/faster-whisper-large-v3
```

模型太大跑不动可以用 `--model-size medium` 或 `small`。

## 命令行

```bash
python auto_subtitle.py 视频.mp4                     # 软字幕 mp4 + .srt
python auto_subtitle.py 视频.mp4 --burn              # 硬字幕（重编码，慢）
python auto_subtitle.py 视频.mp4 --srt-only          # 只出 .srt，不产视频
python auto_subtitle.py 视频.mp4 --lang ja           # 已知是日语，跳过语言检测
python auto_subtitle.py 视频.mp4 --bilingual         # 中 + 原文双语
python auto_subtitle.py 视频.mp4 --cpu               # 强制 CPU
python auto_subtitle.py 视频.mp4 --model-size medium # 换小模型
python auto_subtitle.py 视频.mp4 --api-url https://api.deepseek.com --api-key sk-xxx
python auto_subtitle.py -h                           # 全部参数
```

| 参数 | 说明 |
|---|---|
| `-o, --output` | 输出路径，默认 `原文件名.zh.mp4` |
| `--cpu` | 强制 CPU 识别 |
| `--model-size` | `large-v3`（默认）/ `medium` / `small` |
| `--lang` | `ja` / `en`，指定后整段按该语言识别 |
| `--api-url` | 翻译接口地址 |
| `--api-key` | 翻译接口 Key |
| `--llm` | 翻译模型名，默认自动探测 |
| `--no-translate` | 只识别不翻译（用来验证识别效果） |
| `--srt-only` | 只输出 srt |
| `--burn` | 烧录硬字幕 |
| `--bilingual` | 中外双语字幕 |
| `--ffmpeg` | ffmpeg.exe 路径 |

## GPU 加速

识别默认走 CUDA（`ctranslate2` 需要 `cublas64_12.dll` / `cudnn` 等 CUDA 12 运行库）。

- 装了 CUDA 12 运行库，或系统里有完整 CUDA 环境 → 直接可用
- 缺失时程序会捕获 `cublas/cudnn/cuda` 相关错误并自动回退 CPU，只是慢
- 可以让 `ctranslate2` 复用 CUDA 13 的库：把 `cublas64_13.dll`、`cublasLt64_13.dll`、`cudart64_13.dll` 硬链接/改名成 `*_12.dll` 放进 `cuda_stub/`，程序启动时会把该目录加进 DLL 搜索路径（API 兼容，实测可用）

## 打包免安装 exe

```bash
python -m PyInstaller build_portable.spec --noconfirm   # 产物在 dist/SubtitleTool
.\build_portable.ps1                                    # 组装发布包
.\build_portable.ps1 -WithModel                         # 连 2.9GB 模型一起带（完全离线）
.\build_portable.ps1 -WithCuda                          # 连 CUDA 运行库一起带（+0.5GB，GPU 加速）
```

产物约 0.40 GB：两个 exe（`自动字幕.exe` 控制台、`视频字幕工具.exe` 界面）共享同一份 `_internal/` 运行时，加上内置 `ffmpeg.exe`。目标机器不装 Python 也能跑。

## 目录结构

```
auto_subtitle.py          核心流程：提取音频 → 识别 → 翻译 → 输出
subtitle_gui.pyw          Tkinter 图形界面
build_portable.spec       PyInstaller 配置（两个 exe 合成一个目录）
build_portable.ps1        组装便携发布包
build_multilang_test.py   生成中/英/日/中 四段测试视频
打开字幕工具.bat           源码方式启动图形界面
一键安装依赖.bat           源码方式安装依赖
使用说明.txt               给最终用户看的操作说明
```

## 已知限制

- **仅 Windows**：脚本、路径和打包流程都按 Windows 写的（核心 Python 逻辑本身跨平台）
- **PyAV 19 与 faster-whisper 不兼容**（`av.open()` 收到未知参数 `metadata_errors`）：项目绕开 PyAV，直接用 `wave` + `numpy` 读 16bit wav
- **`mov_text` 软字幕部分播放器不显示**（迅雷影音、系统播放器、浏览器）：换 VLC/PotPlayer，或用 `--burn`，或直接用同名 `.srt` 外挂
- **烧录要重编码**：2 小时 1080p 正片耗时明显，只想快速看效果先 `--srt-only`
- 长视频识别耗时主要来自 whisper 转写和 LLM 翻译，封装/烧录只是最后一小段

## 依赖与致谢

[faster-whisper](https://github.com/SYSTRAN/faster-whisper) · [CTranslate2](https://github.com/OpenNMT/CTranslate2) · [FFmpeg](https://ffmpeg.org/) · [llama.cpp](https://github.com/ggml-org/llama.cpp)
