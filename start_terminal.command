#!/bin/zsh
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "${SCRIPT_DIR}" || exit 1

PORT=8787
URL="http://127.0.0.1:${PORT}"

echo "正在启动 WIND-LITE 本地金融研究数据终端 (${URL})..."
echo "提示: 关闭此窗口即可停止本地网页服务，已下载的 DuckDB 数据库文件永久保留。"

(sleep 1.2 && open "${URL}") &
exec "${SCRIPT_DIR}/.venv/bin/uvicorn" server:app --host 127.0.0.1 --port "${PORT}" --log-level warning
