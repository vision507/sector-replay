#!/usr/bin/env bash
# macOS / Linux: ./start.sh
set -euo pipefail
cd "$(dirname "$0")"

echo "============================================"
echo " 板块复盘 sector-replay"
echo " 目录: $(pwd)"
echo "============================================"

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[错误] 未找到 Python 3。请先安装 Python 3.10+。"
  exit 1
fi

echo "使用: $PY ($($PY -c 'import sys; print(sys.version.split()[0])'))"

if [[ ! -f app.py ]]; then
  echo "[错误] 当前目录没有 app.py，请确认复制的是完整的 sector-replay 文件夹。"
  exit 1
fi

if [[ ! -f data/demo/sw_l1_demo.csv ]]; then
  echo "[警告] 缺少 data/demo 演示数据；可联网后运行: $PY -m src.update"
fi

echo "正在检查/安装依赖（首次会较慢）..."
"$PY" -m pip install -r requirements.txt -q

echo "启动中... 浏览器将打开 http://localhost:8501"
echo "按 Ctrl+C 停止。"
exec "$PY" -m streamlit run app.py --server.headless false
