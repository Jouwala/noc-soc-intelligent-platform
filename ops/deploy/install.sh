#!/bin/sh
# install.sh —— 一键安装/修复/启动（Linux 副本）
# 用法：解压单包后 ./install.sh（根目录薄壳调本脚本）。
# 幂等：依赖按 requirements.lock.txt 哈希判重、证书已有不重生；
# 升级覆盖代码后重跑即可。数据（.env、runtime/pgdata、portal-auth-data）不触碰。
set -eu
PYTHONUTF8=1; export PYTHONUTF8
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"

step() { printf '[*] %s\n' "$1"; }
ok()   { printf '[OK] %s\n' "$1"; }

if [ -f "$ROOT/PRODUCTION.flag" ]; then
  echo '检测到 PRODUCTION.flag：这是生产目录，一键安装只用于副本/全新安装，拒绝执行' >&2
  exit 1
fi

PY="$ROOT/runtime/python312/bin/python3"
[ -x "$PY" ] || PY="$ROOT/runtime/python312/python"
for p in "$PY" "$ROOT/runtime/node/bin/node" "$ROOT/runtime/postgresql16/bin/pg_ctl" "$ROOT/runtime/nginx-1.28.0/sbin/nginx"; do
  if [ ! -e "$p" ]; then
    echo "缺运行时文件 $p —— 请确认下载的是单包版（all-in-one），或已把运行时包解压到 runtime/ 下" >&2
    exit 1
  fi
done
ok '运行时齐全（python/node/postgresql/nginx）'

LOCK="$ROOT/apps/my_app/requirements.lock.txt"
MARKER="$ROOT/runtime/.deps-installed"
LOCK_HASH=$(sha256sum "$LOCK" | cut -d' ' -f1)
INSTALLED_HASH=''
[ -f "$MARKER" ] && INSTALLED_HASH=$(cat "$MARKER")
if [ "$INSTALLED_HASH" = "$LOCK_HASH" ]; then
  ok 'Python 依赖已是最新，跳过安装'
else
  step '安装 Python 依赖（离线 wheels，首次约 1-3 分钟）...'
  "$PY" -m pip install --no-index --find-links "$ROOT/wheels" -r "$LOCK"
  printf '%s' "$LOCK_HASH" > "$MARKER"
  ok 'Python 依赖安装完成'
fi

CERT="$ROOT/runtime/nginx-1.28.0/certs/portal.crt"
if [ -f "$CERT" ]; then
  ok 'TLS 自签证书已存在，跳过生成'
else
  step '生成 TLS 自签证书...'
  "$PY" "$ROOT/ops/deploy/make-selfsigned-cert.py"
  ok 'TLS 自签证书生成完成'
fi

step '启动服务...'
"$ROOT/ops/deploy/start.sh"

URL='http://localhost:8080/uniplam/'
ready=0
i=0
while [ "$i" -lt 60 ]; do
  if "$PY" -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('$URL',timeout=3).status==200 else 1)" 2>/dev/null; then
    ready=1; break
  fi
  i=$((i+1)); sleep 2
done
if [ "$ready" = 1 ]; then ok "门户已就绪：$URL"; else echo "[!] 门户暂未响应，请稍后手动打开 $URL"; fi

cat <<'EOF'

============================================================
 安装完成。入口：
   统一门户 http://localhost:8080/uniplam/
   Data Insight http://localhost:8080/myapp/
   团队门户 http://localhost:8080/v3/olbrportal/
 首次登录：admin / Admin@12345（首次登录强制改密）
 日常启停：./start.sh / ./stop.sh；升级后重跑 ./install.sh 即可。
============================================================
EOF
