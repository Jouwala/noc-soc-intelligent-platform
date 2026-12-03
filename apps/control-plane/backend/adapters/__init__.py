"""adapters 包（GitHub Issues 适配器等）。

**为什么要有 `__init__.py`**：`dispatch` 与 `scheduler` 都是常规包，
`adapters` 原先是命名空间包（无 `__init__.py`）。`adapters/tests/` 有
自己的 `conftest.py` 后，pytest 在收集整棵 `backend/` 时会把
`adapters/tests/conftest.py` 算成顶层模块 `tests.conftest`，与
`backend/tests/conftest.py` 撞名（ImportPathMismatchError，#351 实测）。
变成常规包后 conftest 的模块名是 `adapters.tests.conftest`，不再冲突。
"""
