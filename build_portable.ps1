# 组装免安装发布包
# 用法:
#   .\build_portable.ps1              # 仅程序本体（模型按需联网下载）
#   .\build_portable.ps1 -WithModel   # 连 faster-whisper 模型一起打包（+2.9GB）
#   .\build_portable.ps1 -WithCuda    # 连 CUDA 运行库一起打包（+0.5GB，GPU 加速）

param(
    [switch]$WithModel,
    [switch]$WithCuda,
    [string]$Dist = "dist\SubtitleTool",
    [string]$Out  = "dist\视频字幕工具-便携版"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Test-Path $Dist)) {
    throw "找不到构建产物 $Dist，请先执行: pyinstaller build_portable.spec --noconfirm --clean"
}

if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
Copy-Item $Dist $Out -Recurse

# FFmpeg（脚本会优先找 exe 同目录的 tools\ffmpeg.exe）
New-Item -ItemType Directory -Force -Path "$Out\tools" | Out-Null
Copy-Item "$root\tools\ffmpeg.exe" "$Out\tools\ffmpeg.exe"

# CUDA 运行库（可选）。没有它程序自动用 CPU 识别，功能不受影响，只是慢一些
if ($WithCuda) {
    if (Test-Path "$root\cuda_stub") {
        Copy-Item "$root\cuda_stub" $Out -Recurse
    } else {
        Write-Host "警告: 未找到 $root\cuda_stub，跳过 CUDA 运行库"
    }
}

# 翻译服务地址等配置
Copy-Item "$root\settings.json" "$Out\settings.json"

# 给最终用户的使用说明
if (Test-Path "$root\使用说明.txt") {
    Copy-Item "$root\使用说明.txt" "$Out\使用说明.txt"
}

# 可选：把语音识别模型一起带上，目标机器完全离线可用
if ($WithModel) {
    $src = "$root\models\faster-whisper-large-v3"
    if (Test-Path $src) {
        New-Item -ItemType Directory -Force -Path "$Out\models" | Out-Null
        Copy-Item $src "$Out\models\faster-whisper-large-v3" -Recurse
    } else {
        Write-Host "警告: 未找到 $src，跳过模型"
    }
}

$size = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum / 1GB
Write-Host ("发布包已生成: {0}  ({1:N2} GB)" -f $Out, $size)
