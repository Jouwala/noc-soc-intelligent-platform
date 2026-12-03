"""adapters 测试夹具：sys.path。

把 `apps/control-plane/backend` 放进 sys.path，使 `adapters` 与
`dispatch` 两个包都可导入（作为包运行时 pytest 会自己插入，这里兜底）。
"""

from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = TESTS_DIR.parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
