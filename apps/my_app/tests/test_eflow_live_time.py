"""`eflow_data_mapper._dt_from_ms`：eFlow 实时行时间戳转换的回归测试。

2026-12-09 实测：旧实现先 `rstrip('0')` 再判断位数，把 10 位 epoch 秒
`1796828170`（2026-12-09 14:56:10）削成 9 位 `179682817`，结果既转不成时刻，
又原样显示在「TT 快速分析 → 时间差」卡片上（alarm_occur_time：179682817）。
这里锁住：秒/毫秒都能转、字符串原样透传、时长（如 faultDurationTime）不当时刻。
"""

from backend.services.eflow.eflow_data_mapper import _dt_from_ms


def test_epoch_seconds_ending_in_zero_is_not_truncated():
    assert _dt_from_ms(1796828170) == "2026-12-09 14:56:10"
    assert _dt_from_ms("1796828170") == "2026-12-09 14:56:10"


def test_epoch_milliseconds():
    assert _dt_from_ms(1796828170000) == "2026-12-09 14:56:10"


def test_datetime_string_passes_through():
    assert _dt_from_ms("2026-12-09 14:56:10") == "2026-12-09 14:56:10"


def test_duration_is_not_a_timestamp():
    # faultDurationTime 是毫秒时长（~87 分钟），不能当 1970 年时刻
    assert _dt_from_ms(5240288) == "5240288"


def test_empty_values():
    assert _dt_from_ms(None) is None
    assert _dt_from_ms("") is None
