# -*- coding: utf-8 -*-
"""eFlow 规则匹配器回归测试（**纯离线**：不读数据库、不读 xlsx、不联网）。

覆盖 2026-10-23 修复的三类「静默失效」——它们的共同特征是
**不报错、不告警，只表现为一堆 No Match**，从而被误读成「规则覆盖缺口」：

  ① 无条件规则被当成「永不命中」
     规则 275 `other ticket P4`（ACTIVE / 优先级 5 / 级别 P4 / 条件为空）
     是兜底规则，但 `build_rule_mask` 对空条件返回全 False，
     实测 1000 张单里有 376 张（37.6%）落到 No Match。

  ② 规则引用的字段没被加载
     规则 266/268 用 `hubSite`、规则 272 用 `alarmDescription`，
     这两列在 DB 里都有，但 `build_value_frame` 没取，于是规则从未命中。

  ③ 缺失字段被静默吞掉
     `_eval_one` 发现字段不在 vf 里就返回 False，没有任何痕迹。
     现在必须记录下来，使缺口能在报告里被看见。

另外钉住「统计自洽」的三条恒等式，防止以后改统计口径时再次出现
「624 + 19 ≠ 1000」这种让人看不懂的展示。
"""
from __future__ import annotations

import pandas as pd
import pytest

from backend.services.eflow_rules import eflow_rules_matcher as M


# ------------------------------------------------------------------ #
# ① 无条件规则 = 兜底
# ------------------------------------------------------------------ #

def test_empty_conditions_match_all_rows():
    """空条件 → 全部命中（兜底），不是全部不命中。"""
    vf = pd.DataFrame({'alarmCode': ['a', 'b', 'c']})
    mask = M.build_rule_mask(vf, [])
    assert len(mask) == 3
    assert bool(mask.all()), '无条件规则必须兜住所有行，否则兜底规则形同废纸'


def test_empty_conditions_on_empty_frame():
    """空 DataFrame 上空条件也不能抛异常。"""
    vf = pd.DataFrame({'alarmCode': []})
    assert len(M.build_rule_mask(vf, [])) == 0


def test_fallback_does_not_steal_specific_rule_hits():
    """兜底规则排在最后时，不能抢走优先级更高的规则的命中。

    这是「空条件返回全 True」最需要守住的边界：如果 match_all 的
    pending 机制失效，兜底规则会把所有单子都算成 P4，P1/P2 全部消失。
    """
    vf = _match_frame([
        {'vip_site': 'Yes', 'alarm_code': '9910', 'ticket_severity': 'P2'},
        {'vip_site': 'No', 'alarm_code': '9910', 'ticket_severity': 'P4'},
    ])
    # 规则 A：VIP → P1；规则 B：无条件兜底 → P4
    rules = pd.DataFrame([
        {'ID': 1, '规则名称': 'VIP P1', '严重级别': 'P1', '优先级': 2,
         '条件': "AND | eflow_ticket_ticket_asset.vipSite = '1' (enums)"},
        {'ID': 2, '规则名称': 'fallback P4', '严重级别': 'P4', '优先级': 5,
         '条件': None},
    ])
    ready = M.prepare_rules(rules)
    out = M.match_all(vf, ready)
    assert out['Matched_Rule_ID'].tolist() == [1, 2]
    assert out['New_Severity'].tolist() == ['P1', 'P4']


# ------------------------------------------------------------------ #
# ② 规则字段必须被加载
# ------------------------------------------------------------------ #

def _match_frame(rows: list[dict]) -> pd.DataFrame:
    """构造能喂给 match_all 的最小 eflow_tt 表。

    `match_all` 结尾要用 `ticket_severity` 算变更，`build_value_frame` 要读
    一整套字段，所以这里统一补齐默认值，测试只写关心的那几列。
    """
    defaults = {
        'alarm_code': '', 'vip_site': 'No', 'hub_site': 'No',
        'site_type': 'NORMAL', 'site_information': 'REGULAR',
        'domain': 'RAN', 'down_site_count': '1',
        'alarm_description': '', 'ticket_severity': 'P4',
    }
    return pd.DataFrame([{**defaults, **r} for r in rows])


def _tt_frame(**overrides) -> pd.DataFrame:
    """构造一行最小 eflow_tt 数据，覆盖 build_value_frame 会用到的列。"""
    base = {
        'alarm_code': '9910', 'vip_site': 'No', 'hub_site': 'No',
        'site_type': 'NORMAL', 'site_information': 'REGULAR',
        'domain': 'RAN', 'down_site_count': '1', 'alarm_description': '',
        'root_cause': 'POWER', 'ticket_severity': 'P2',
    }
    base.update(overrides)
    return pd.DataFrame([base])


def test_hub_site_is_loaded_and_normalized():
    """DB 的 hub_site 是 Yes/No，规则写的是 '1' —— 必须归一化后才能匹配。"""
    vf = M.build_value_frame(_tt_frame(hub_site='Yes'))
    assert 'hubSite' in vf.columns, 'hubSite 没被加载，规则 266/268 永远无法命中'
    assert vf['hubSite'].iloc[0] == '1'

    vf_no = M.build_value_frame(_tt_frame(hub_site='No'))
    assert vf_no['hubSite'].iloc[0] == '0'


def test_alarm_description_is_loaded():
    desc = 'Board power-off due to overtemperature protection'
    vf = M.build_value_frame(_tt_frame(alarm_description=desc))
    assert 'alarmDescription' in vf.columns, 'alarmDescription 没被加载，规则 272 永远无法命中'
    assert vf['alarmDescription'].iloc[0] == desc


def test_reason_type_comes_from_root_cause_not_alarm_reason_type():
    """规则里的 `reasonType` 对应 DB 列 `root_cause`，**不是** `alarm_reason_type`。

    2026-11-02 eFlow 给推单规则 200/201 加了 `reasonType in/not in 'POWER'`。
    本地 `alarm_reason_type` 只有 TRM / OTHER / 空（从来没有 POWER），按它接会让
    规则 200 永不命中、201 全量命中 —— 整批「Regular 断站」被系统性判成该建 WO。
    """
    vf = M.build_value_frame(_tt_frame(root_cause='POWER', alarm_reason_type='TRM'))
    assert 'reasonType' in vf.columns, 'reasonType 没被加载，规则 200/201 永远无法判定'
    assert vf['reasonType'].iloc[0] == 'POWER'

    vf_other = M.build_value_frame(_tt_frame(root_cause='Auto-recovery'))
    assert vf_other['reasonType'].iloc[0] == 'AUTO-RECOVERY'

    # 根因未填 → 空串（`not in 'POWER'` 成立），不能是 'nan'
    vf_nan = M.build_value_frame(_tt_frame(root_cause=float('nan')))
    assert vf_nan['reasonType'].iloc[0] == ''


def test_ticket_severity_is_loaded():
    """规则 253「P1_CSD_AUTO_WO」按 ticketSeverity='P1' 匹配，此前一直没有该字段。"""
    vf = M.build_value_frame(_tt_frame(ticket_severity='p1'))
    assert 'ticketSeverity' in vf.columns, 'ticketSeverity 没被加载，规则 253 永远无法判定'
    assert vf['ticketSeverity'].iloc[0] == 'P1'


def test_known_fields_cover_value_frame_columns():
    """`eflow_push_rule_eval._KNOWN_FIELDS` 必须与 `build_value_frame` 的产出列一致。

    两边分叉的后果是静默的：多写一个字段无害，**少写一个就把本可判定的规则降级成
    undecidable** —— 与 2026-10-23 的 hubSite 事故同一大类，只是方向相反。
    """
    from backend.services.eflow_rules import eflow_push_rule_eval as EV

    # 站点属性齐全时 build_value_frame 才会产出 siteSubType/assetType/downstreamSites 三列
    df = _tt_frame(site_id='S1')
    attrs = {'S1': {'siteSubType': 'REGULAR', 'assetType': 'NORMAL', 'downstreamSites': 3}}
    produced = set(M.build_value_frame(df, attrs=attrs).columns)
    assert EV._KNOWN_FIELDS == produced, (
        f"仅在 _KNOWN_FIELDS: {sorted(EV._KNOWN_FIELDS - produced)}；"
        f"仅在 build_value_frame: {sorted(produced - EV._KNOWN_FIELDS)}")


# ------------------------------------------------------------------ #
# ③ 缺失字段必须被记录，而不是静默按 False 处理
# ------------------------------------------------------------------ #

def test_missing_field_is_recorded():
    M.reset_missing_fields()
    vf = pd.DataFrame({'alarmCode': ['9910']})
    conds = M.parse_conditions(
        "AND | eflow_ticket_ticket_wo.downstreamSites >= '5' (number)")
    mask = M.build_rule_mask(vf, conds, rule_id=266)

    assert not bool(mask.any()), '字段取不到时应保守按未命中处理'
    missing = M.get_missing_fields()
    assert 'downstreamSites' in missing, '缺失字段必须被记录，否则缺口无法被发现'
    assert 266 in missing['downstreamSites']


def test_reset_missing_fields_clears_state():
    M.reset_missing_fields()
    vf = pd.DataFrame({'alarmCode': ['9910']})
    M.build_rule_mask(vf, M.parse_conditions(
        "AND | eflow_ticket_ticket_wo.nonExistentField = 'x' (string)"), rule_id=1)
    assert M.get_missing_fields(), '前置条件：应已记录缺失字段'
    M.reset_missing_fields()
    assert M.get_missing_fields() == {}, '新一轮匹配前必须清空，否则上轮结果会串过来'


# ------------------------------------------------------------------ #
# 统计自洽
# ------------------------------------------------------------------ #

def test_stats_identities_hold():
    """总记录 = 匹配 + 未匹配；匹配 = 一致 + 变更；变更 ⊆ 匹配。"""
    vf = _match_frame([
        {'vip_site': 'Yes', 'alarm_code': '9910', 'ticket_severity': 'P2'},
        {'vip_site': 'No', 'alarm_code': '9999', 'ticket_severity': 'P4'},
        {'vip_site': 'No', 'alarm_code': '9999', 'ticket_severity': 'P3'},
        {'vip_site': 'No', 'alarm_code': '9910', 'ticket_severity': 'P2'},
    ])
    rules = pd.DataFrame([
        {'ID': 1, '规则名称': 'VIP P1', '严重级别': 'P1', '优先级': 2,
         '条件': "AND | eflow_ticket_ticket_asset.vipSite = '1' (enums)"},
    ])
    out = M.match_all(vf, M.prepare_rules(rules))
    # 没有兜底规则时，未命中的行保持 No Match
    total = len(out)
    matched = int((out['Matched_Rule_ID'] != 'No Match').sum())
    changed = int((out['Severity_Changed'] == 'YES').sum())

    assert matched + (total - matched) == total
    assert changed <= matched
    # 本用例里只有 1 行 VIP，其余 3 行无规则可匹配
    assert matched == 1 and changed == 1 and total == 4


def test_unmatched_rows_are_not_counted_as_changed():
    """No Match 的行不能被算成「级别变更」——否则变更数会凭空多出来。"""
    vf = _match_frame([{'alarm_code': 'x', 'ticket_severity': 'P1'}])
    rules = pd.DataFrame([
        {'ID': 9, '规则名称': 'never matches', '严重级别': 'P4', '优先级': 5,
         '条件': "AND | eflow_ticket_ticket_wo.alarmCode = 'zzz' (string)"},
    ])
    out = M.match_all(vf, M.prepare_rules(rules))
    assert out['Matched_Rule_ID'].iloc[0] == 'No Match'
    assert out['Severity_Changed'].iloc[0] == 'NO'


def test_blank_rule_severity_is_not_counted_as_changed():
    """规则本身没给严重级别时，No Change 哨兵不能被算成「级别变更」。

    回归 PR #396 审核意见：`Severity_Changed` 只判 `new_sev != ''`，而
    `rule_sev.fillna('No Change')` 会把 Excel 空单元格变成 `NO CHANGE`，
    于是一条命中但没给级别的规则会误报 YES，虚增「需变更」计数。
    """
    vf = _match_frame([{'alarm_code': 'x', 'ticket_severity': 'P3'}])
    rules = pd.DataFrame([
        {'ID': 10, '规则名称': 'blank severity', '严重级别': None, '优先级': 1,
         '条件': "AND | eflow_ticket_ticket_wo.alarmCode = 'x' (string)"},
    ])
    out = M.match_all(vf, M.prepare_rules(rules))
    assert int(out['Matched_Rule_ID'].iloc[0]) == 10
    assert out['New_Severity'].iloc[0] == 'No Change'
    assert out['Severity_Changed'].iloc[0] == 'NO'


# ------------------------------------------------------------------ #
# ④ 2026-12-07：缺列时不猜级别（eflow_tt 的 hub/vip/down 整列为空）
# ------------------------------------------------------------------ #

def _hub_rules() -> pd.DataFrame:
    """HUB site P1（266）+ 无条件兜底（275）的最小规则集。"""
    return M.prepare_rules(pd.DataFrame([
        {'ID': 266, '规则名称': 'HUB site P1', '严重级别': 'P1', '优先级': 2,
         '条件': "AND | eflow_ticket_ticket_asset.hubSite = '1' (enums); "
                 "AND | eflow_ticket_ticket_wo.alarmCode = '9995' (string); "
                 "AND | eflow_ticket_ticket_asset.downstreamSites >= '5' (number); "
                 "AND | eflow_ticket_ticket_wo.downSiteCount >= '5' (number)"},
        {'ID': 275, '规则名称': ' other ticket P4', '严重级别': 'P4', '优先级': 5,
         '条件': None},
    ]))


def _hub_row(**overrides) -> pd.DataFrame:
    base = {
        'alarm_code': '9995', 'hub_site': 'Yes', 'vip_site': 'No',
        'site_id': '1', 'down_site_count': '8', 'ticket_severity': 'P1',
        'site_type': 'NORMAL', 'site_information': 'NORMAL', 'domain': 'RAN',
        'alarm_description': '', 'root_cause': '',
    }
    base.update(overrides)
    return pd.DataFrame([base])


def test_hub_p1_hits_when_downstream_and_down_count_known():
    """站点拓扑 >=5 且当前下挂 >=5 → 命中 266 → P1（用户所说的「按规则应该是 P1」）。"""
    out = M.match_all(_hub_row(), _hub_rules(), {'1': {'downstreamSites': 9}})
    assert int(out['Matched_Rule_ID'].iloc[0]) == 266
    assert out['New_Severity'].iloc[0] == 'P1'
    assert out['Undecided'].iloc[0] == 'NO'


def test_missing_down_count_is_undecided_not_p4():
    """downSiteCount 缺失时不能落兜底 P4 —— 标「无法判定」，不给级别建议。

    这正是 2026-11-13 之后线上看到的现象：HUB 站 9995 单明明该 P1，
    检查却显示 P4，因为 eflow_tt.down_site_count 整列为空、266 无法评估。
    """
    out = M.match_all(_hub_row(down_site_count=''), _hub_rules(), {'1': {'downstreamSites': 9}})
    assert out['Matched_Rule_ID'].iloc[0] == 275  # 仍记到兜底规则上，便于追溯
    assert out['Undecided'].iloc[0] == 'YES'
    assert out['Undecided_Reason'].iloc[0] == 'downSiteCount'
    assert out['New_Severity'].iloc[0] == ''
    assert out['Severity_Changed'].iloc[0] == 'NO'


def test_missing_hub_flag_is_undecided():
    """hubSite 为空（站点主数据也查不到）时同样不能猜 P4。"""
    out = M.match_all(_hub_row(hub_site=''), _hub_rules(), {'1': {'downstreamSites': 9}})
    assert out['Undecided'].iloc[0] == 'YES'
    assert 'hubSite' in out['Undecided_Reason'].iloc[0]


def test_missing_vip_flag_on_vip_code_is_undecided():
    """9920 的 VIP 规则是 P1：vipSite 未知时不能按普通站 P2 给出建议。"""
    rules = M.prepare_rules(pd.DataFrame([
        {'ID': 267, '规则名称': ' VIP site P1 for CSD', '严重级别': 'P1', '优先级': 2,
         '条件': "AND | eflow_ticket_ticket_asset.vipSite = '1' (enums); "
                 "AND | eflow_ticket_ticket_wo.alarmCode in '9920' (string)"},
        {'ID': 275, '规则名称': ' other ticket P4', '严重级别': 'P4', '优先级': 5,
         '条件': None},
    ]))
    out = M.match_all(_hub_row(alarm_code='9920', hub_site='No', vip_site='',
                               down_site_count='0'), rules, {})
    assert out['Undecided'].iloc[0] == 'YES'
    assert out['Undecided_Reason'].iloc[0] == 'vipSite'


def test_backfill_flags_are_summarized():
    """SQL 补全留下的 _bf_* 标记汇总成 Data_Backfilled，并原始标记列不外泄。"""
    out = M.match_all(_hub_row(_bf_hub=1, _bf_vip=1, _bf_down=0), _hub_rules(),
                      {'1': {'downstreamSites': 9}})
    assert out['Data_Backfilled'].iloc[0] == 'hubSite,vipSite'
    assert '_bf_hub' not in out.columns


# ------------------------------------------------------------------ #
# ⑤ 2026-12-07：eflow_site 关联的「双引号 → 字符串字面量」静默失效
# ------------------------------------------------------------------ #

def _temp_db(tmp_path, rows_sql: list[str]) -> str:
    import sqlite3
    p = tmp_path / "app.db"
    conn = sqlite3.connect(p)
    for sql in rows_sql:
        conn.execute(sql)
    conn.commit()
    conn.close()
    return str(p)


def test_load_site_attrs_reads_real_eflow_site_columns(tmp_path, monkeypatch):
    """eflow_site 是 snake_case（site_id / sitesubtype / site_type / trm_type）。

    旧实现写的是 `"Site ID"` 这类导出表头名。SQLite 对不存在的双引号标识符会
    退化成字符串字面量而不是报错，关联永远 0 行 —— siteSubType/assetType 一直
    退回 eflow_tt.site_type，规则 273/274 从未命中。本用例钉住真实列名。
    """
    db = _temp_db(tmp_path, [
        'CREATE TABLE master_site_db (site_id INTEGER, victims REAL, hub_site TEXT)',
        "INSERT INTO master_site_db VALUES (1, 9, 'Y')",
        'CREATE TABLE eflow_site (site_id TEXT, sitesubtype TEXT, site_type TEXT, '
        'trm_type TEXT, downstream_sites_count TEXT)',
        "INSERT INTO eflow_site VALUES ('1', 'ERA', 'COOL', 'Fiber', '9')",
    ])
    monkeypatch.setattr(M, 'APP_DB_PATH', db)
    attrs = M.load_site_attrs(['1'])
    assert attrs['1']['siteSubType'] == 'ERA'
    assert attrs['1']['assetType'] == 'COOL'
    assert attrs['1']['trmType'] == 'Fiber'
    assert attrs['1']['downstreamSites'] == 9


def test_get_eflow_tt_data_backfills_missing_columns(tmp_path, monkeypatch):
    """hub/vip 从 eflow_site 补、down 从 history_alarm 补，并留 _bf_* 标记。"""
    import sqlite3
    db = _temp_db(tmp_path, [
        'CREATE TABLE eflow_site (site_id TEXT, sitesubtype TEXT, site_type TEXT, '
        'trm_type TEXT, downstream_sites_count TEXT, hubsite TEXT, vipsite TEXT)',
        "INSERT INTO eflow_site VALUES ('1', 'REGULAR', 'NORMAL', '', '9', 'Yes', 'No')",
        'CREATE TABLE history_alarm (id TEXT, impact_site_number TEXT)',
        "INSERT INTO history_alarm VALUES ('a1', '8')",
        'CREATE TABLE eflow_tt (wo_no TEXT, tt_no TEXT, ticket_no TEXT, title TEXT, '
        'alarm_code TEXT, alarm_category TEXT, alarm_subcategory TEXT, alarm_type TEXT, '
        'alarm_severity TEXT, ticket_severity TEXT, site_id TEXT, site_name TEXT, '
        'ne_name TEXT, domain TEXT, status TEXT, ticket_type TEXT, project_name TEXT, '
        'template_name TEXT, vip_site TEXT, hub_site TEXT, site_type TEXT, site_class TEXT, '
        'down_site_count TEXT, site_information TEXT, alarm_description TEXT, '
        'root_cause TEXT, created_time TEXT, alarm_occur_time TEXT, alarm_clear_time TEXT, '
        'alarm_id TEXT)',
        "INSERT INTO eflow_tt VALUES ('', 'TT1', '', '', '9995', '', '', '', '', 'P1', "
        "'1', '', '', 'RAN', '', '', '', '', NULL, NULL, 'NORMAL', 'P1', NULL, '', '', '', "
        "'2026-12-01 00:00:00', '', '', 'a1')",
    ])
    monkeypatch.setattr(M, 'APP_DB_PATH', db)
    df = M.get_eflow_tt_data(limit=10)
    row = df.iloc[0]
    assert row['hub_site'] == 'Yes'
    assert row['vip_site'] == 'No'
    assert str(row['down_site_count']) == '8'
    assert int(row['_bf_hub']) == 1 and int(row['_bf_vip']) == 1 and int(row['_bf_down']) == 1


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-v']))
