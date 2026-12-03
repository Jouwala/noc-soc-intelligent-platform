"""adapters 模块测试包。

**为什么是包（有 `__init__.py`）**：与 `dispatch/tests` 同理（见其
`__init__.py`）——本目录与 `apps/agent-worker/tests` 会在同一个 pytest
进程里一起跑（CI 的 agent-tests 作业）。非包测试目录的 `conftest.py`
会被 pytest 注册成顶层模块名 `conftest`，互相抢占；变成包后 conftest
的模块名是 `adapters.tests.conftest`，不再冲突。
"""
