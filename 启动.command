#!/bin/zsh
set -e
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo "首次运行：创建本机 Python 环境并安装项目依赖。"
  command -v python3.12 >/dev/null || { echo "请先安装 Python 3.12，或按 README 创建 .venv。"; exit 1; }
  python3.12 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python tools/start_local.py
