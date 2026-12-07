"""无网络测试：`client_is_local` 的信任边界（2026-10-06 修复 + 2026-12-07 二次收紧）。

背景见 `backend/security.py` 模块 docstring 的两节：
- 「XFF 伪造旁路修复」：远程访客靠自带 `X-Forwarded-For: 127.0.0.1` 冒充本机；
- 「2026-12-07 二次收紧」：**经代理进来的请求一律不算法本机** —— 代理监听在本机时
  （tailscale serve / Cloudflare Tunnel / 本机 nginx 自访），转发头里的地址就是
  127.0.0.1，按值判断会把外部访客当成本机管理员。实测 `https://localhost/api/auth/me`
  不带任何 Cookie 也返回 `local/admin`。

本测试锁定的核心性质：

1. 带任何转发头的请求，即使对端与头里的地址都是回环，也**不是**本机；
2. 真正同机直连（无转发头）仍被放行 —— whatsapp-kb-bot、调度脚本、看门狗、
   以及进程内的 `TestClient(client=("127.0.0.1", …))` 都靠这条。
"""

from backend.security import client_is_local, _is_loopback

LOOPBACK = "127.0.0.1"
REMOTE = "192.168.100.77"


class _Conn:
    def __init__(self, host):
        self.host = host


class _Req:
    """最小 Request 替身：只用到 .client.host 与 .headers。"""

    def __init__(self, peer, headers=None):
        self.client = _Conn(peer) if peer is not None else None
        self.headers = headers or {}


# ============================================================================
# 核心回归：远程访客经代理不得被当成本机
# ============================================================================

def test_remote_visitor_via_nginx_is_not_local():
    """nginx 会把真实客户端 IP 写进 X-Real-IP / XFF —— 必须据此判定为远程。"""
    assert client_is_local(_Req(LOOPBACK, {"X-Real-IP": REMOTE})) is False
    assert client_is_local(_Req(LOOPBACK, {"X-Forwarded-For": REMOTE})) is False
    assert client_is_local(
        _Req(LOOPBACK, {"X-Real-IP": REMOTE, "X-Forwarded-For": REMOTE})
    ) is False


def test_remote_visitor_cannot_spoof_loopback_header():
    """远程访客即便伪造 XFF=127.0.0.1，也不得获得本机身份。"""
    # 情形一：对端非回环（某个非受控入口直接连上来）
    assert client_is_local(_Req("10.1.2.3", {"X-Forwarded-For": LOOPBACK})) is False
    assert client_is_local(_Req("10.1.2.3", {"X-Real-IP": LOOPBACK})) is False
    assert client_is_local(
        _Req(REMOTE, {"X-Real-IP": LOOPBACK, "X-Forwarded-For": LOOPBACK})
    ) is False


def test_proxied_request_with_loopback_headers_is_not_local():
    """2026-12-07：代理就监听在本机时，转发头里就是回环 —— 仍必须判为远程。

    这是本次收紧的核心：`tailscale serve` / Cloudflare Tunnel / 本机 nginx 自访
    都会让「对端」和「X-Real-IP」同时等于 127.0.0.1，旧实现因此把外部访客当管理员。
    """
    cases = [
        {"X-Real-IP": LOOPBACK},
        {"X-Forwarded-For": LOOPBACK},
        {"X-Forwarded-For": f"{LOOPBACK}, {LOOPBACK}"},
        {"X-Forwarded-Host": "localhost"},
        {"X-Forwarded-Proto": "https"},
        {"Forwarded": f"for={LOOPBACK}"},
        {"CF-Connecting-IP": LOOPBACK},
        {"True-Client-IP": LOOPBACK},
        # 大小写不敏感（Starlette 的 Headers 本身就是，这里防实现改为普通 dict）
        {"x-real-ip": LOOPBACK},
    ]
    for headers in cases:
        assert client_is_local(_Req(LOOPBACK, headers)) is False, headers
        assert client_is_local(_Req("::1", headers)) is False, headers


def test_raw_tcp_relay_with_public_host_is_still_local():  # noqa: D401 - 已知残余，见下
    """已知残余风险：裸 TCP 转发器不追加转发头，仍会被当作本机。

    `netsh portproxy` / socat 这类转发不改写请求头；Host 由客户端自带，加白名单也拦不住
    （攻击者自己就能发 `Host: 127.0.0.1`），只会误伤 `TestClient`，故**不**做 Host 判断。
    彻底关闭需要给本机机器调用发 `X-API-Token`（独立迁移），见 security.py 的 docstring。
    本用例把这条残余**显式钉住**，避免以后有人误以为已经关掉了。
    """
    assert client_is_local(_Req(LOOPBACK, {"Host": "msnoc1.tail46d1e5.ts.net"})) is True


# ============================================================================
# 正常路径不得被破坏：同机直连仍须放行
# ============================================================================

def test_genuine_local_callers_still_allowed():
    """调度脚本 / 看门狗 / whatsapp-kb-bot / TestClient 走回环直连（无转发头），必须放行。"""
    assert client_is_local(_Req(LOOPBACK)) is True
    assert client_is_local(_Req("::1")) is True
    assert client_is_local(_Req("::ffff:127.0.0.1")) is True
    # TestClient 的默认 Host 是 testserver，不是回环名 —— 不能被判成远程
    assert client_is_local(_Req(LOOPBACK, {"Host": "testserver"})) is True


def test_missing_client_is_not_local():
    assert client_is_local(_Req(None)) is False


# ============================================================================
# _is_loopback 边界
# ============================================================================

def test_is_loopback_covers_ipv4_mapped_and_port_forms():
    assert _is_loopback("127.0.0.1") is True
    assert _is_loopback("127.0.0.5") is True          # 整个 127.0.0.0/8
    assert _is_loopback("::1") is True
    assert _is_loopback("::ffff:127.0.0.1") is True   # IPv4-mapped IPv6
    assert _is_loopback("localhost") is True
    assert _is_loopback("127.0.0.1:8080") is True     # 带端口
    assert _is_loopback("[::1]:9000") is True

    assert _is_loopback("192.168.100.20") is False
    assert _is_loopback("10.0.0.1") is False
    assert _is_loopback("") is False
    assert _is_loopback("::ffff:192.168.100.20") is False
