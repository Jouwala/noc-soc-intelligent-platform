# -*- coding: utf-8 -*-
"""按设备邮件的 Excel 列对齐：表头 / 数据 / 合计行必须同宽，数值落在正确的列。

2026-12-07 实测事故：新增 5 列时 `BASE_COLS` 变成 16 列，而合计行少写了一个空串，
硬件往后的合计整体左移一列、机龄合计丢失。这条测试把「同宽 + 数值列位置」钉住。
"""
from openpyxl import load_workbook

from backend.services.ran_inventory import ran_inventory_device_mail as m


def _payload():
    return {
        "snapshot": "2026-12-07 10:00:00",
        "device_defs": [
            {"cat": "pack", "name": "VBPe3p"},
            {"cat": "RRU", "name": "R9242E M8090"},
        ],
        "ne": [{
            "site": "10th Street", "display": "10th Street(5300)", "nbi": "5300",
            "state": "online",
            "moc": "ITBBU", "ip": "10.0.0.1", "hw": 2,
            "u": {"pack": 1, "RRU": 1}, "dc": [[0, 1], [1, 1]],
            "opt": 3, "ver": "V1", "launch": "2020-01-01", "age": 6.9,
            "site_type": "REGULAR", "cap2g": "P4/4/4;D3/3/3",
            "cap3g": "U2100 3/3/3", "cap4g": "1815.1 1/1/1", "cap5g": "3450 1/1/1",
        }],
    }


def test_excel_columns_and_total_row_align(tmp_path):
    path = m.build_excel(_payload(), tmp_path / "t.xlsx")
    ws = load_workbook(path).active
    rows, groups = m._collect(_payload())
    expected_cols = len(m.BASE_COLS) + sum(len(g["cols"]) for g in groups) + len(m.TAIL_COLS)
    assert ws.max_column == expected_cols

    head = [ws.cell(3, c).value for c in range(1, ws.max_column + 1)]
    data = [ws.cell(5, c).value for c in range(1, ws.max_column + 1)]
    total = [ws.cell(ws.max_row, c).value for c in range(1, ws.max_column + 1)]

    # 合计行与表头同宽（差一格就会整体左移）
    assert len(total) == expected_cols
    # 状态列紧跟站点列（与页面 RAN_Asset_By_Device 导出一致），其右才是站点 ID 等既有列
    assert head[:8] == ["站点", "状态", "站点 ID", "Site Type", "2G Capacity", "3G Capacity",
                        "4G Capacity", "5G Capacity"]
    assert data[1:8] == ["Online", "5300", "REGULAR", "P4/4/4;D3/3/3", "U2100 3/3/3",
                         "1815.1 1/1/1", "3450 1/1/1"]
    # 截图列同样把状态列放在站点之后、站点 ID 之前
    assert [name for name, _ in m.SHOT_COLS][:3] == ["站点", "状态", "站点 ID"]
    # 数值合计落在自己的列上：硬件 2 / 板卡 1 / 射频 1 / 天馈 0 / 光模块 3
    col = {name: i for i, name in enumerate(head, start=1) if name}
    assert total[col["硬件"] - 1] == 2
    assert total[col["板卡"] - 1] == 1
    assert total[col["射频"] - 1] == 1
    assert total[col["天馈"] - 1] == 0
    assert total[col["光模块"] - 1] == 3
    # 机龄是文本列，合计留空，不能被挤到别的列
    assert total[col["机龄"] - 1] is None


def test_state_text_matches_page_labels():
    assert m._state_text("online") == "Online"
    assert m._state_text("disconnect") == "Disconnect"
    assert m._state_text("") == ""
