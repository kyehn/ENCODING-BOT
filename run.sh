#!/usr/bin/env bash
# 在项目目录临时运行 ENCODING-BOT（不安装 systemd 服务）。
# 用法: ./run.sh          # 启动（后台 transient unit）
#       ./run.sh stop     # 停止
#       ./run.sh logs     # 跟随日志
set -euo pipefail
cd "$(dirname "$0")"

# systemd-run 需要 root（transient system unit）；非 root 时自动 sudo 提权
if [ "$(id -u)" -ne 0 ]; then
    exec sudo "$0" "$@"
fi

UNIT=encoding-bot

if [ "${1:-}" = "stop" ]; then
    systemctl stop "$UNIT" 2>/dev/null || true
    echo "已停止（如需彻底清理: systemctl reset-failed $UNIT）"
    exit 0
fi

if [ "${1:-}" = "logs" ]; then
    exec journalctl -u "$UNIT" -f
fi

# 1) 虚拟环境（无则创建，并安装依赖，含 TgCrypto C 扩展）
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
.venv/bin/pip install -q -e .

# 2) 停止旧的同名 transient unit（避免重复运行）
systemctl stop "$UNIT" 2>/dev/null || true
systemctl reset-failed "$UNIT" 2>/dev/null || true

# 3) systemd-run 临时启动：--collect 使进程退出后 unit 自动清理，
#    不会在 /etc/systemd/system 留下任何服务文件。
systemd-run --unit="$UNIT" --collect \
    --working-directory="$(pwd)" \
    --setenv=DATABASE_PATH="$(pwd)/bot.db" \
    .venv/bin/python -m VideoEncoder

echo "✅ 已启动（transient unit: $UNIT，非持久服务）"
echo "   日志: ./run.sh logs"
echo "   停止: ./run.sh stop"
