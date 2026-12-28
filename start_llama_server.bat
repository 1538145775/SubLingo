@echo off
rem 启动本地翻译模型服务 (llama-server)
rem 用法: 双击运行或命令行执行 start_llama_server.bat
rem 保持此窗口打开，关闭窗口即停止服务
title llama-server (port 8080)

cd /d C:\TbTool\llamaApp

"C:\TbTool\llamaApp\llama-server.exe" ^
  -m "C:\Users\A\.cache\modelscope\models\empero-ai--Qwen3.8-9B-Distill-GGUF\snapshots\master\Qwen3.8-9B-Q4_K_M.gguf" ^
  --port 8080 ^
  -c 8192 ^
  -ngl 99

pause
