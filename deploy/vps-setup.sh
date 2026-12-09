#!/usr/bin/env bash
# VPS 一键安装：环境、依赖、systemd 两个服务。
#
# 前提（不满足就先别跑）：
#   1. 代码已在 /opt/radar（含 .venv 的父目录）
#   2. /opt/radar/.env 已放好，且权限 600
#   3. /opt/radar/data/radar.db 已放好
#
# 用法：sudo bash deploy/vps-setup.sh

set -euo pipefail

APP_DIR=/opt/radar
RUN_USER=gch
PY=python3.12

green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
step()  { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

step "0. 前置检查"
[ -f "$APP_DIR/.env" ] || { red "缺少 $APP_DIR/.env"; exit 1; }
[ -f "$APP_DIR/data/radar.db" ] || { red "缺少 $APP_DIR/data/radar.db"; exit 1; }
[ -d "$APP_DIR/app" ] || { red "代码不在 $APP_DIR"; exit 1; }
chmod 600 "$APP_DIR/.env"
green ".env 与数据库就位"

if ! command -v "$PY" >/dev/null 2>&1; then
  red "找不到 $PY"
  echo "Ubuntu 22.04 需要装 3.12："
  echo "  sudo add-apt-repository -y ppa:deadsnakes/ppa && sudo apt update"
  echo "  sudo apt install -y python3.12 python3.12-venv python3.12-dev"
  echo "Ubuntu 24.04 自带 3.12，确认 python3.12-venv 已装"
  exit 1
fi
green "$($PY --version) 可用"

step "1. 创建虚拟环境并安装依赖"
cd "$APP_DIR"
if [ ! -d .venv ]; then
  $PY -m venv .venv
fi

# Ubuntu 把 venv 的 pip 引导拆在 python3.12-venv 包里，
# 没装的话新建的 venv 里没有 pip，而系统 pip 在 /usr/lib/python3/dist-packages
# 是带不进 venv 的。这里先试 ensurepip，仍失败就给出明确修法。
if ! ./.venv/bin/python -m pip --version >/dev/null 2>&1; then
  ./.venv/bin/python -m ensurepip --upgrade >/dev/null 2>&1 || true
fi
if ! ./.venv/bin/python -m pip --version >/dev/null 2>&1; then
  red "venv 里没有 pip，通常是缺 python3.12-venv"
  cat <<'HINT'
修法：
  sudo apt update && sudo apt install -y python3.12-venv python3.12-dev
  rm -rf /opt/radar/.venv && python3.12 -m venv /opt/radar/.venv
  /opt/radar/.venv/bin/python -m pip --version
若仍然失败，用官方引导脚本：
  curl -fsSL https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py
  /opt/radar/.venv/bin/python /tmp/get-pip.py
HINT
  exit 1
fi

./.venv/bin/python -m pip install --quiet --upgrade pip
./.venv/bin/pip install --quiet -r requirements-api.txt
green "依赖安装完成"

step "2. 初始化数据库结构（不会清空已有数据）"
./.venv/bin/python -c "from app import db; db.init_db(); print('schema ok')"

step "3. 安装 systemd 服务"
install -m 644 deploy/radar-api.service   /etc/systemd/system/radar-api.service
install -m 644 deploy/radar-mcp.service   /etc/systemd/system/radar-mcp.service
install -m 644 deploy/radar-daily.service /etc/systemd/system/radar-daily.service
install -m 644 deploy/radar-daily.timer   /etc/systemd/system/radar-daily.timer
touch /var/log/radar-daily.log
chown "$RUN_USER":"$RUN_USER" /var/log/radar-daily.log

sed -i "s/^User=.*/User=$RUN_USER/;s/^Group=.*/Group=$RUN_USER/" /etc/systemd/system/radar-api.service
sed -i "s/^User=.*/User=$RUN_USER/;s/^Group=.*/Group=$RUN_USER/" /etc/systemd/system/radar-mcp.service
sed -i "s/^User=.*/User=$RUN_USER/;s/^Group=.*/Group=$RUN_USER/" /etc/systemd/system/radar-daily.service

systemctl daemon-reload
systemctl enable --now radar-api.service
# MCP 需要 MCP_TOKEN；没配时它会自己退出并留下说明，不影响 API
if grep -q "^MCP_TOKEN=" .env; then
  systemctl enable --now radar-mcp.service
else
  echo "⚠ .env 里没有 MCP_TOKEN，跳过 radar-mcp（远程 MCP 不会启动）"
fi
systemctl enable --now radar-daily.timer
green "服务已启动"

step "4. 自检"
sleep 3
echo "--- 服务状态 ---"
systemctl is-active radar-api.service || true
systemctl is-active radar-daily.timer || true

echo "--- 本地接口 ---"
if curl -fsS --max-time 5 http://127.0.0.1:8756/api/stats; then
  green "\nAPI 本地可达"
else
  red "API 本地不可达，查看：journalctl -u radar-api -n 50"
  exit 1
fi

echo
echo "--- 下次跑批时间 ---"
systemctl list-timers radar-daily.timer --no-pager || true

echo
green "安装完成。最后一步在 Caddy 侧确认："
echo "  curl -I https://radar.gchcanliuweb.xyz"
