#!/bin/zsh
set -u

SCRIPT_DIR="${0:A:h}"
cd "$SCRIPT_DIR"

export K230_LLM_BASE_URL="${K230_LLM_BASE_URL:-}"
echo "模型通道：请通过环境变量 K230_LLM_BASE_URL 配置"
# Python 以脚本模式启动，避免在 "python server.py" 场景下因包路径导致的导入失败
export PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH:-}"
/usr/bin/python3 -m mac_agent_console.server --open
