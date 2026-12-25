"""数据库连接管理"""
import logging
import os
import sqlite3
from sqlalchemy import create_engine, text, inspect, event
from sqlalchemy.orm import sessionmaker, declarative_base
from pathlib import Path

# 2026-11-23：PG 建连短超时 + 熔断（见 backend/db_guard.py 与
# docs/incidents/2026-11-23-backend-outage.md）。兼容以 backend 为根的导入方式。
try:
    from backend.db_guard import (
        PG_CONNECT_TIMEOUT, PG_KEEPALIVE_PARAMS, DatabaseUnavailable,
        breaker as _pg_breaker, effective_connect_timeout, guarded_connect, is_connection_error,
    )
except ImportError:  # pragma: no cover
    from db_guard import (  # type: ignore
        PG_CONNECT_TIMEOUT, PG_KEEPALIVE_PARAMS, DatabaseUnavailable,
        breaker as _pg_breaker, effective_connect_timeout, guarded_connect, is_connection_error,
    )

try:
    from dotenv import load_dotenv
    # 显式读取 backend/.env（DATABASE_URL / MY_APP_DB_MODE）；
    # 缺失则跳过，不影响 sqlite 默认模式。
    # 顺序：MY_APP_ENV_FILE（P1-7，如设）优先，其次 backend/.env，缺失时回退项目根 .env；
    # override=False 保证 OS 环境变量优先。
    _env_candidates = []
    _env_override = os.environ.get("MY_APP_ENV_FILE", "").strip()
    if _env_override:
        _env_candidates.append(Path(_env_override))
    _env_candidates.extend((
        Path(__file__).resolve().parent / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ))
    for _env_file in _env_candidates:
        if _env_file.is_file():
            load_dotenv(_env_file, override=False)
except Exception:  # noqa: BLE001
    logging.getLogger(__name__).warning("load_dotenv 不可用，已跳过（不影响 sqlite 默认模式）", exc_info=True)

# ---------------- DB_MODE 熔断开关（回退方案 R7，已落地）----------------
# 默认 "sqlite"：行为与迁移前**逐字节一致**（引擎 / PRAGMA / get_raw_connection 全同）。
# "pg"：引擎改用 DATABASE_URL（psycopg2），get_raw_connection 按路径推断 PG schema。
# 回退 = 仅改环境变量 MY_APP_DB_MODE=sqlite，无需改代码。
DB_MODE = os.environ.get("MY_APP_DB_MODE", "sqlite").strip().lower()
if DB_MODE not in ("sqlite", "pg"):
    raise RuntimeError(f"MY_APP_DB_MODE 必须为 sqlite|pg，收到: {DB_MODE!r}")

# P1-7：MY_APP_DB_PATH 环境变量覆盖（ZIP 外部数据目录；未设置时默认不变）。
_DB_PATH_OVERRIDE = os.environ.get("MY_APP_DB_PATH", "").strip()
DB_PATH = Path(_DB_PATH_OVERRIDE) if _DB_PATH_OVERRIDE else Path(__file__).parent.parent / "db" / "app.db"

# PG 连接串：仅 DB_MODE=pg 时使用；缺失则启动即明确报错（宁可失败也不静默）
PG_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

# 解析后的当前连接串（保留 DATABASE_URL 属性名，兼容旧导入方）
DATABASE_URL = PG_DATABASE_URL if DB_MODE == "pg" else f"sqlite:///{DB_PATH}"

# 鉴权库硬排除集合（R8）：这些路径无论 DB_MODE 为何值，绝不走 PG。
_HARD_EXCLUDED_DB_PATHS = set()


def register_hard_excluded(db_path) -> None:
    """登记硬排除路径（如 credential_store），R8 保证其永不走 PG。"""
    _HARD_EXCLUDED_DB_PATHS.add(Path(db_path).resolve())


def _build_engine():
    if DB_MODE == "pg":
        if not PG_DATABASE_URL:
            raise RuntimeError("DB_MODE=pg 但环境变量 DATABASE_URL 未设置")
        pg_engine = create_engine(
            DATABASE_URL,
            pool_size=int(os.environ.get("PG_POOL_SIZE", "20")),
            max_overflow=int(os.environ.get("PG_MAX_OVERFLOW", "10")),
            # 池满时最多等这么久就报错（默认 30s 太长：数据库卡住时请求会堆在这里）
            pool_timeout=int(os.environ.get("PG_POOL_TIMEOUT", "10")),
            pool_pre_ping=True,
            # 不设 connect_timeout 时 libpq 会一直等到 OS 的 TCP 超时（Windows 约 21s+）
            connect_args={"connect_timeout": PG_CONNECT_TIMEOUT, **PG_KEEPALIVE_PARAMS},
            echo=False,
        )

        @event.listens_for(pg_engine, "do_connect")
        def _pg_guarded_do_connect(dialect, conn_rec, cargs, cparams):
            # ORM 引擎与 get_raw_connection 共用同一个熔断器：任何一侧发现数据库
            # 连不上，另一侧也立刻快速失败，而不是各自再等一轮超时。
            return guarded_connect(dialect.connect, *cargs, **cparams)

        return pg_engine
    # sqlite（默认）：与迁移前完全一致
    return create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        echo=False,
        pool_pre_ping=True,
    )


engine = _build_engine()

# PG→SQLite 快照在线重建时使用的影子表前缀。它只存在于同步窗口内，
# 不属于业务表：所有列举本地 app.db 表的入口必须过滤掉，避免 UI/巡检
# 把写到一半的影子表当成真实表暴露出来（2026-12-22 在线重建改造配套）。
PG_SYNC_SHADOW_PREFIX = "__pg_sync_shadow__"


# 统一所有连接的并发语义：写冲突时等待而非立刻报 "database is locked"。
# 仅设置每连接安全参数（busy_timeout 让写冲突等待，synchronous=NORMAL 提升性能）。
# 说明：WAL 模式虽能进一步解耦读写，但会在 -wal/-shm 文件上引入额外的并发/状态管理，
# 在长时间运行的服务里偶发 "closed database"；busy_timeout 已足以消除原始 locked 错误，
# 故此处不启用 WAL，改用更稳健的 rollback-journal + busy_timeout 方案。
def _set_sqlite_pragmas(dbapi_conn, connection_record):
    # 仅对 sqlite 连接执行；PG 连接（psycopg2）走此事件时直接跳过
    if not isinstance(dbapi_conn, sqlite3.Connection):
        return
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
    finally:
        cur.close()


if DB_MODE == "sqlite":
    event.listen(engine, "connect", _set_sqlite_pragmas)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """FastAPI依赖注入：获取数据库会话"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class _ClosingConnection(sqlite3.Connection):
    """带"退出即关闭"语义的 sqlite3 连接。

    ⚠️ 标准库陷阱：`with sqlite3.connect(...) as conn:` 是**事务**上下文管理器，
    退出时只 commit/rollback，**永远不会关闭连接**。因此单纯用 `with` 包裹
    并不能修复连接泄漏，这是本项目 "database is locked" 的根因之一。

    本子类重写 __exit__：先提交/回滚，再真正 close()。同时对"业务代码已在块内
    提前调用 conn.close()"的历史写法保持幂等，不再抛
    ProgrammingError: Cannot operate on a closed database。

    幂等实现：追踪 _closed 标志（覆盖 close()），__exit__ 若检测到连接已被块内
    提前关闭，则跳过 commit/rollback，直接走 finally 的 close()，避免对已关闭句柄
    调用 commit 触发 "closed database"。
    """

    _closed = False

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            super().close()
        except Exception:
            pass

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if not self._closed:
                if exc_type is None:
                    self.commit()
                else:
                    self.rollback()
        except Exception:  # noqa: BLE001 - 极小概率的提交期异常，幂等吞掉
            pass
        finally:
            self.close()
        return False  # 不吞原始异常


def get_raw_connection(db_path=None, timeout=30, check_same_thread=False, logical_name=None):
    """获取原始数据库连接（动态表查询 / 直接读写 db 文件）。

    双模（DB_MODE 熔断开关 R7）：
    - sqlite 模式（默认）：行为与迁移前**完全一致**——sqlite 连接 + busy_timeout/synchronous
      PRAGMA + _ClosingConnection（with 退出提交并关闭）。
    - pg 模式：按 db_path 推断（或 logical_name 显式指定）PG schema，返回 psycopg2 连接，
      search_path 设到对应 schema。原 sqlite 路径语义映射到 PG schema（见 _resolve_pg_schema）。

    db_path: 可传入其它 db 文件路径；缺省使用项目主库 DB_PATH。
    logical_name: pg 模式下显式指定 schema（可选，缺省由路径推断）。
    """
    path = Path(db_path) if db_path is not None else DB_PATH

    if DB_MODE == "pg":
        return _pg_raw_connection(path, logical_name=logical_name, timeout=timeout)

    # ---- sqlite 模式：与迁移前完全一致 ----
    conn = sqlite3.connect(
        str(path),
        timeout=timeout,
        check_same_thread=check_same_thread,
        factory=_ClosingConnection,
    )
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    try:
        # busy_timeout 让写冲突时等待而非立刻报 "database is locked"；
        # synchronous=NORMAL 在 rollback-journal 模式下提升写性能。
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("[SILENT-EXCEPT] get_raw_connection: exception swallowed", exc_info=True)
        pass
    finally:
        cur.close()
    return conn


def get_sqlite_connection(db_path, timeout=30, check_same_thread=True, isolation_level=""):
    """本地 SQLite 专用连接（数据访问收口入口，§11-2）。

    与 `get_raw_connection` 的分工：后者是**双模**入口（PG 模式按路径映射
    schema）；本函数**永不走 PG 路由**，只打开本地文件。适用于三类目标：

    1. 本地权威库（`credentials` / `email_recipients` / `task_schedule_config`
       所在的 `db/app.db`）——与 DB_MODE 无关地固定存本地，见
       `docs/manual/03-data-layer.md` 的 SKIP_TABLES 说明；
    2. 本地专属数据文件（镜像库、报告中间库、各任务的专用库文件、
       同步临时产物）——物理文件就是真相源，PG 里没有对应 schema，
       走双模入口反而会被误映射；
    3. 迁移与离线工具打开的指定文件。

    连接语义与 `get_raw_connection` 的 sqlite 分支**完全一致**：
    `_ClosingConnection`（`with` 退出提交并关闭）+ `row_factory=Row` +
    `busy_timeout` / `synchronous` PRAGMA。调用方原有的显式 PRAGMA
    （如 `journal_mode`）照旧在拿到连接后自行设置。

    timeout / check_same_thread / isolation_level 均透传 `sqlite3.connect`，
    缺省值与标准库一致（isolation_level=None 表示 autocommit，
    `sync_pg_to_sqlite` 的快照重建用）。
    """
    conn = sqlite3.connect(
        str(db_path),
        timeout=timeout,
        check_same_thread=check_same_thread,
        isolation_level=isolation_level,
        factory=_ClosingConnection,
    )
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    try:
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("[SILENT-EXCEPT] get_sqlite_connection: exception swallowed", exc_info=True)
        pass
    finally:
        cur.close()
    return conn


def get_sqlite_readonly_connection(db_path, timeout=30, check_same_thread=True):
    """本地 SQLite **只读**连接（数据访问收口入口，§11-2）。

    以 URI `mode=ro` 打开：文件不存在直接报错（不会像普通 connect 那样
    静默新建空库），写入直接报错。语义与 `get_sqlite_connection` 一致
    （`_ClosingConnection` + `row_factory=Row`），但不设置写侧 PRAGMA。

    注意：`file:` URI 对 UNC 网络路径解析有坑（见 `bp_report_store` /
    `ran_cells_kpi_service` 的既有注释）——目标在网络映射盘上时不要用
    本函数，改走 `get_sqlite_connection` + `PRAGMA query_only=ON`。
    """
    uri = "file:%s?mode=ro" % Path(db_path).as_posix()
    conn = sqlite3.connect(
        uri,
        uri=True,
        timeout=timeout,
        check_same_thread=check_same_thread,
        factory=_ClosingConnection,
    )
    conn.row_factory = sqlite3.Row
    return conn


def _resolve_pg_schema(db_path) -> str:
    """把 sqlite 文件路径映射到 PG schema 名（pg 模式用）。

    规则：取文件名 stem（去 .sqlite3）映射到规范 schema；不在映射表时直接用 stem。
    例：app.db→app，eflow.sqlite3→eflow，lte_pl.sqlite3→lte_pl，
        lbr_ms_sla_kpi.sqlite3→ms_sla，battery_kpi.sqlite3→battery，
        ipran_ume_kpi.sqlite3→ipran_ume，fw_db.sqlite3→fw，ran_ume→ran_ume。
    读写分离：data/ran_ume 目录下的读库（ran_kpi_daily.sqlite3 与写库
    backend/services/ran_kpi_daily.sqlite3 同 stem）→ ran_ume_ro。
    """
    path = Path(db_path)
    if any(part.lower() == "ran_ume" for part in path.parent.parts):
        return "ran_ume_ro"
    stem = path.stem.lower()
    mapping = {
        "app": "app",
        "eflow": "eflow",
        "lte_pl": "lte_pl",
        "battery_kpi": "battery",
        "lbr_ms_sla_kpi": "ms_sla",
        "ms_sla_dashboard": "ms_sla_dashboard",
        "fw_db": "fw",
        "ipran_ume_kpi": "ipran_ume",
        "ran_ume": "ran_ume",
        "ran_ume_ro": "ran_ume_ro",
        "ran_kpi_daily": "ran_ume",
        "ran_kpi_daily_202606": "ran_ume",
    }
    return mapping.get(stem, stem)


def _qmark_to_pyformat(sql, escape_pct=False):
    """sqlite 原生用 '?' 占位符；psycopg2 用 '%s'。PG 模式下把 '?' 转成 '%s'，
    跳过字符串字面量（含 '' 转义），避免误转。

    escape_pct=True（仅带参数路径）：把字面 '%' 转成 '%%'（psycopg2 的 % 转义），
    否则列名含 %（如 "Packet Loss Rate(%)"）会被 psycopg2 当作格式化符报
    IndexError/ValueError。无参数路径不转义（psycopg2 无参数时不格式化）。
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch); i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("'"); i += 2; continue
                    break
                i += 1
            i += 1
            continue
        if ch == "?":
            out.append("%s"); i += 1; continue
        if escape_pct and ch == "%":
            out.append("%%"); i += 1; continue
        out.append(ch); i += 1
    return "".join(out)


class _PsycopgRawCursor:
    """PG 模式游标包装：把 sqlite 原生 '?' 占位符转成 psycopg2 的 '%s'，
    并补齐 executemany（psycopg2 原生），使现有 '?'-风格 + 'with' + cursor 用法
    在 PG 模式零改动即可运行。"""

    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=None):
        converted = _qmark_to_pyformat(sql, escape_pct=bool(params))
        if not params:
            # 无参数时直接执行：psycopg2 传空元组仍会做 % 格式化，
            # 遇到列名含 %（如 "Packet Loss Rate(%)"）会误伤。
            self._cur.execute(converted)
        else:
            self._cur.execute(converted, params)
        return self

    def executemany(self, sql, seq_of_params):
        self._cur.executemany(_qmark_to_pyformat(sql, escape_pct=True), seq_of_params or [])
        return self

    def fetchall(self):
        names = [d[0] for d in self._cur.description] if self._cur.description else []
        return [_PsycopgRow(r, names) for r in self._cur.fetchall()]

    def fetchone(self):
        names = [d[0] for d in self._cur.description] if self._cur.description else []
        row = self._cur.fetchone()
        return _PsycopgRow(row, names) if row is not None else None

    @property
    def description(self):
        return self._cur.description

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        return self._cur.close()


class _PsycopgRow(tuple):
    """PG 原始行：与 sqlite3.Row 对齐，同时支持整数索引和列名字符串索引。

    这样后端既有 ``r[0]`` 也有 ``row["col"]`` 的写法在 PG 模式零改动即可运行。
    """
    def __new__(cls, values, names):
        obj = super().__new__(cls, values)
        obj._names = {name: i for i, name in enumerate(names)}
        return obj

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._names[key])
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


class _PsycopgRaw:
    """PG 模式原始连接包装：对外暴露与 sqlite3.Connection 一致的接口
    （with 上下文管理 / conn.execute(sql, params).fetchall() /
    conn.cursor().execute("?") / conn.cursor().executemany("?") / .description /
    .commit() / .rollback() / .close()），内部把 '?' 转成 '%s'
    交给 psycopg2。search_path 默认全 schema（兼容跨库查询），
    可经构造函数传入每连接独立的 search_path（解析出的目标 schema 置顶，
    消除 ran_ume/ran_ume_ro 同名表歧义）。

    这样后端大量 sqlite 原生 '?' 写法 + 'with get_raw_connection() as conn'
    在 PG 模式零改动即可运行。
    """
    # 2026-12-25：把 pg_mirror 写入的 KPI 镜像 schema 也放进默认 search_path。
    # 表格浏览器（?page=tables）走 get_raw_connection() 并只列 current_schemas(false)，
    # 之前 ran_kpi / cn_kpi 不在路径里，ran_kpi.rnc_kpi_hourly 明明有 55 万行却在
    # 表格浏览器里找不到。两者排在 public 前，保留各自原 schema 优先级（app 仍最前）。
    _SEARCH_PATH = (
        "app,eflow,lte_pl,battery,ms_sla,fw,ipran_ume,ran_ume,ran_ume_ro,"
        "ran_kpi,cn_kpi,native_db,public"
    )

    def __init__(self, conn, search_path=None):
        self._c = conn
        self._c.autocommit = True
        cur = self._c.cursor()
        cur.execute(f"SET search_path TO {search_path or self._SEARCH_PATH}")
        self._c.commit()

    def execute(self, sql, params=None):
        cur = self._c.cursor()
        converted = _qmark_to_pyformat(sql, escape_pct=bool(params))
        if not params:
            cur.execute(converted)
        else:
            cur.execute(converted, params)
        return _PsycopgRawCursor(cur)

    def executemany(self, sql, seq_of_params):
        """连接层批量执行：与 sqlite3.Connection.executemany 对齐（'?' → '%s'）。"""
        cur = self._c.cursor()
        cur.executemany(_qmark_to_pyformat(sql, escape_pct=True), seq_of_params or [])
        return _PsycopgRawCursor(cur)

    def executescript(self, sql_script):
        """多语句 DDL 脚本执行：与 sqlite3.Connection.executescript 对齐。

        PG 无参数多语句串可直接发送：整串是**一条 simple query**，libpq 顺序执行；
        脚本里显式写了 `BEGIN; ... COMMIT;` 时，这些语句处在同一个事务里——所以
        「DROP 旧表 + RENAME 新表」这类换表脚本是原子的。**不要把脚本里的
        BEGIN/COMMIT 去掉**，也不要把一条 executescript 拆成多次 execute：那样每条
        语句各自提交，读者会短暂看到「表不存在」。无参数路径不做 %% 转义
        （psycopg2 无参数时不格式化，列名含 % 原样发给 PG）。

        并发容错：两个执行者同时建表时，CREATE TABLE IF NOT EXISTS 存在
        TOCTOU 竞态（PG 已知限制），会报 duplicate_table/duplicate_column。
        捕获该类错误回滚后整体重试一次（已建成的表被 IF NOT EXISTS 跳过），
        使幂等建表脚本在并发下也能成功。
        """
        converted = _qmark_to_pyformat(sql_script)
        cur = self._c.cursor()
        try:
            cur.execute(converted)
        except Exception as e:  # noqa: BLE001
            pgcode = getattr(getattr(e, "diag", None), "sqlstate", "") or ""
            if pgcode not in ("42P07", "42701", "42P06"):  # duplicate_table/column/schema
                raise
            try:
                self._c.rollback()
            except Exception:  # noqa: BLE001
                pass
            cur.execute(converted)
        return _PsycopgRawCursor(cur)

    def cursor(self):
        return _PsycopgRawCursor(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type is None:
                self._c.commit()
            else:
                self._c.rollback()
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                self._c.close()
            except Exception:  # noqa: BLE001
                pass
        return False  # 不吞原始异常


def _pg_raw_connection(db_path, logical_name=None, timeout=30):
    """PG 模式：返回 _PsycopgRaw 包装连接。

    search_path = 目标 schema 置顶 + 全局列表其余项（去重保序）：
    目标 schema 由 logical_name 显式指定（优先）或 _resolve_pg_schema(db_path)
    按路径推断。这样读 data/ran_ume 命中 ran_ume_ro、写 ran_ume 命中 ran_ume，
    同名表不再歧义；跨 schema 限定名查询仍可用（其余 schema 仍在路径中）。

    鉴权库（credential_store）硬排除（R8）：绝不走 PG。
    """
    import psycopg2  # 延迟导入：sqlite 模式下不要求安装 psycopg2
    if Path(db_path).resolve() in _HARD_EXCLUDED_DB_PATHS:
        raise RuntimeError(f"鉴权库 {db_path} 硬排除，禁止走 PG (R8)")
    if not PG_DATABASE_URL:
        raise RuntimeError("DB_MODE=pg 但 DATABASE_URL 未设置")
    target_schema = logical_name if logical_name else _resolve_pg_schema(db_path)
    rest = [s for s in _PsycopgRaw._SEARCH_PATH.split(",") if s != target_schema]
    search_path = ",".join([target_schema] + rest)
    # 2026-11-23：timeout 历来是 sqlite 的 busy 等待语义（调用方普遍传 30），
    # 这里只把它收紧到 PG_CONNECT_TIMEOUT（默认 5s），并经熔断器快速失败。
    conn = guarded_connect(
        psycopg2.connect,
        PG_DATABASE_URL,
        connect_timeout=effective_connect_timeout(timeout),
        **PG_KEEPALIVE_PARAMS,
    )
    try:
        return _PsycopgRaw(conn, search_path=search_path)
    except Exception as exc:  # noqa: BLE001
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        if is_connection_error(exc):
            _pg_breaker.record_failure(exc)
            raise DatabaseUnavailable(f"PostgreSQL 连接建立后立即中断：{exc}") from exc
        raise


def list_tables():
    """列出所有用户表（双模）。"""
    insp = inspect(engine)
    if DB_MODE == "sqlite":
        return [t for t in insp.get_table_names()
                if not t.startswith('sqlite_')
                and not t.startswith(PG_SYNC_SHADOW_PREFIX)]
    # PG 模式：列出当前连接 search_path（current_schemas）内所有可见 schema 的基表，
    # 与 _PsycopgRaw 的默认 search_path 保持同一口径。此前只列 schema="app"，
    # 导致 pg_mirror 写入的 ran_kpi / cn_kpi 镜像表在表格浏览器不可见。
    # 同名表跨 schema（如 2G_OLIB_Network_KPIs 在 ran_ume/ran_ume_ro/ran_kpi）
    # 按 search_path 顺序去重，只保留第一个（与未限定 schema 的 SELECT 命中一致）；
    # 其余同名表可通过 schema 前缀访问（见 LAN_KPI_SCHEMAS 注释）。
    seen: set = set()
    out: list = []
    visible = insp_pg_visible_schemas()
    for schema in visible:
        for name in insp.get_table_names(schema=schema):
            if name.startswith('pg_') or name == 'information_schema':
                continue
            if name in seen:
                continue
            seen.add(name)
            out.append(name)
    # 额外：SQLAlchemy inspect(engine) 走的是 engine 自己的连接（默认 search_path
    # 来自 DATABASE_URL，未含 ran_kpi/cn_kpi/native_db）；而表格浏览器实际读写用的是
    # _PsycopgRaw（默认 search_path 已加 ran_kpi,cn_kpi,native_db）。为免两处再漂移，
    # 这里同样把 _PsycopgRaw 的默认路径 schema 全部纳入。
    for schema in _PsycopgRaw._SEARCH_PATH.split(","):
        schema = schema.strip()
        if not schema or schema in visible:
            continue
        try:
            names = insp.get_table_names(schema=schema)
        except Exception:  # noqa: BLE001 — 某 schema 无权限/不存在就跳过
            continue
        for name in names:
            if name.startswith('pg_') or name in seen:
                continue
            seen.add(name)
            out.append(name)
    return out


def insp_pg_visible_schemas() -> list:
    """PG 当前连接可见 schema 列表（按 search_path 顺序；不含系统 schema）。

    用一条只读 `SELECT current_schemas(false)` 拿到与 `_PsycopgRaw` 完全同序的
    列表，避免再维护一份静态 schema 常量；SQLite 返回空列表，调用方只在 PG 分支用。
    """
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT current_schemas(false)")).fetchone()
    if not rows or not rows[0]:
        return []
    return [str(s) for s in rows[0] if s and s not in ("information_schema", "pg_catalog")]
