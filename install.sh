#!/bin/sh
# One-click install/repair/start (thin shell; real logic in ops/deploy/install.sh).
exec "$(dirname -- "$0")/ops/deploy/install.sh" "$@"
