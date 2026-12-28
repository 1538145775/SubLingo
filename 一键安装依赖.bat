@echo off
chcp 65001 >nul
title 视频字幕工具 - 安装依赖
echo ================================================
echo         视频自动中文字幕 - 换电脑安装向导
echo ================================================
echo.

echo [1/3] 检查 Python ...
where python >nul 2>nul
if errorlevel 1 (
  echo    [错误] 未找到 Python。
  echo    请到 https://www.python.org/downloads/ 安装 Python 3.10+，
  echo    安装时务必勾选 "Add python.exe to PATH"，装完重新运行本脚本。
  pause
  exit /b 1
)
python --version
echo.

echo [2/3] 安装 Python 依赖 faster-whisper ...
python -m pip install faster-whisper -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com
if errorlevel 1 (
  echo    阿里云镜像失败，改用清华镜像重试...
  python -m pip install faster-whisper -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
)
echo.

echo [3/3] 检查内置组件 ...
if exist "%~dp0tools\ffmpeg.exe" (
  echo    [OK] FFmpeg: tools\ffmpeg.exe
) else (
  echo    [提示] 缺少 tools\ffmpeg.exe，请复制一个 ffmpeg 到 tools 目录
)
if exist "%~dp0models\faster-whisper-large-v3\model.bin" (
  echo    [OK] Whisper 模型: models\faster-whisper-large-v3
) else (
  echo    [提示] 没有本地模型，首次运行会自动下载（约 3GB，hf-mirror）
  echo          手动下载更快（ModelScope）:
  echo            pip install modelscope
  echo            modelscope download --model pengzhendong/faster-whisper-large-v3 --local_dir models\faster-whisper-large-v3
)
echo.
echo ================================================
echo 安装完成！使用方法:
echo   1. 先启动任意本地模型服务（LM Studio / llama.cpp / Ollama）
echo   2. 双击 打开字幕工具.bat
echo   3. 把模型服务地址填入界面「翻译服务地址」
echo ================================================
pause
