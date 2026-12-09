"""TT 复盘报告英文渲染的回归用例（纯函数，不连库、不连 HTTP）。

守的是什么
----------
`backend/api_i18n_tt.py` 的映射是**按后端中文模板逆向匹配**的：
`services/tt_postmortem` 改了措辞、这里没跟着改，英文界面就会静默退回中文
（不会报错，也没有异常，只有肉眼能看出来）。所以这里把**真实数据里出现过的句子**
逐条钉住，改映射时能立刻发现翻不动了。

「翻不动时原样返回」也是被测行为：宁可中文，不要 `A → ` 这种半截文案 ——
2026-09-23 的复盘就出现过拼接失败导致两端只剩一头的事故。

用法：
    python tests/test_tt_postmortem_i18n.py      # 无 pytest 也能跑
    pytest tests/test_tt_postmortem_i18n.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api_i18n_tt import (  # noqa: E402
    _bottleneck_note_en,
    _detail_en,
    _history_match_en,
    _note_en,
    _sla_cause_en,
    translate_postmortem_en,
)

_FAILED = []


def _eq(got, want, label):
    if got != want:
        _FAILED.append(f"{label}\n    got : {got!r}\n    want: {want!r}")


def test_timeline_details():
    cases = [
        ("alarm_occur", "9910 Loguatuo（1005001，ZTE_RAN_ENODEB）",
         "9910 Loguatuo (1005001, ZTE_RAN_ENODEB)"),
        ("tt_create",
         "creator=assign_rule，级别 P2；指派：**已指派到个人**："
         "Moses G. Yanweah(FE_FE_117)、Franklin Peter(FE_MG_102)（来自 WO `WO202609290025`）",
         "creator=assign_rule, severity P2; assignment: **assigned to individuals**: "
         "Moses G. Yanweah(FE_FE_117), Franklin Peter(FE_MG_102) (from WO `WO202609290025`)"),
        ("tt_create", "creator=assign_rule，级别 P6；指派：未指派到任何人，且当前处理人为空",
         "creator=assign_rule, severity P6; assignment: not assigned to anyone, and the "
         "current handler is empty"),
        ("dispatch_route", "WO 由 NOC_FO_104 人工 建单",
         "WO manually created by NOC_FO_104"),
        ("dispatch_route", "WO 由 fe_robot 自动 建单",
         "WO automatically created by fe_robot"),
        ("fo_accept", "REUBEN H. SIEH(NOC_FO_104) 接单，Assign To=-",
         "REUBEN H. SIEH(NOC_FO_104) accepted, Assign To=-"),
        ("fo_accept", "FE Robot(fe_robot) 接单（机器人自动接单）（夜班时段），Assign To=P:FE",
         "FE Robot(fe_robot) accepted (robot auto-accepted) (night shift), Assign To=P:FE"),
        ("wo_dispatch", "未产生 WO（rule_stopped）", "No WO created (rule stopped)"),
        ("wo_dispatch", "WO WO202609290025，创建者=NOC_FO_104（人工）",
         "WO202609290025, creator=NOC_FO_104 (manual)"),
        ("onsite_action",
         "无现场动作证据：WO 的出发/到场/离场明细均为空，且 eflow_tt 无独立到场字段。本单未产生 WO。",
         "No on-site action evidence: the WO's depart / arrive / leave details are all empty, "
         "and eflow_tt has no dedicated arrival field. No WO was created for this ticket."),
        ("alarm_clear", "持续 0d3h23m （无现场动作明细，判定为自愈/远程收口）",
         "Lasted 0d3h23m (no on-site detail; judged self-healed / closed remotely)"),
        ("fo_process", "FE Robot(fe_robot) 提交 Confirm，填报根因 （空）/（空）（机器人自动填报）",
         "FE Robot(fe_robot) submitted Confirm, reported root cause (empty)/(empty) "
         "(robot auto-filled)"),
        ("confirm", "FE Robot(fe_robot) 确认关闭，状态 Closed（机器人自动关单）",
         "FE Robot(fe_robot) confirmed and closed, status Closed (robot auto-closed)"),
    ]
    for key, zh, en in cases:
        _eq(_detail_en(key, zh), en, f"detail[{key}]")


def test_unknown_template_falls_back_verbatim():
    """认不出的模板必须原样返回（不能输出半截英文）。"""
    raw = "这是一句后端新加的说明，映射表里没有"
    _eq(_detail_en("confirm", raw), raw, "unknown template")
    _eq(_detail_en(None, raw), raw, "unknown key")


def test_sla_bottleneck_note_history():
    _eq(_sla_cause_en("SLA 正常达成"), "SLA met", "sla cause ok")
    _eq(_sla_cause_en("SLA 已超期"), "SLA breached", "sla cause breached")
    _eq(
        _bottleneck_note_en(
            "全流程 22.82h 中，19.43h（85.1%）花在「关单确认」（告警清除/自愈 → 确认关单），"
            "责任方：系统/流程，超出阈值 17.43h"),
        'Of the 22.82h end to end, 19.43h (85.1%) went to "close confirmation" '
        "(alarm cleared / self-healed → close confirmed), owner system / process, "
        "over the threshold by 17.43h",
        "bottleneck note")
    _eq(_bottleneck_note_en("无足够时间戳做归因"),
        "Not enough timestamps to attribute the time", "bottleneck empty")
    _eq(_history_match_en("该站 history_alarm 共 24 条告警指纹"),
        "24 alarm fingerprints for this site in history_alarm", "history match")
    _eq(_note_en("NOC 填报传输类，与告警链路一致。"),
        "NOC reported a transmission fault, consistent with the alarm chain.", "note")
    _eq(_note_en("告警链路判定为 RAN，NOC 填报 POWER，需人工复核。"),
        "The alarm chain says RAN, NOC reported POWER - needs manual review.", "note template")


def test_machine_fields_untouched():
    """前端做精确匹配的字段**不得**被翻译（改了会让归类静默出错）。"""
    rep = {
        "timeline": [{"key": "fo_accept", "label": "FO Accept 接单", "detail": "",
                      "source": "eflow_tt.fo_accept_detail"}],
        "expected_actions": [],
        "time_spent": {"segments": [{"label": "TT 建单 → FO 接单",
                                     "phase_label": "接单等待", "owner": "系统/流程"}]},
        "people": {"creator_kind": "系统自动", "wo_people": [{"step": "出发"}]},
    }
    out = translate_postmortem_en(rep)
    _eq(out["timeline"][0]["label"], "FO Accept 接单", "timeline label 不动")
    _eq(out["time_spent"]["segments"][0]["owner"], "系统/流程", "segment owner 不动")
    _eq(out["time_spent"]["segments"][0]["phase_label"], "接单等待", "phase_label 不动")
    _eq(out["people"]["creator_kind"], "系统自动", "creator_kind 不动")
    _eq(out["people"]["wo_people"][0]["step"], "出发", "wo step 由通用层翻译，本层不动")


def test_expected_actions_reuse_timeline_detail():
    rep = {
        "timeline": [{"key": "confirm", "detail": "FE Robot(fe_robot) 确认关闭，状态 Closed"}],
        "expected_actions": [{"key": "confirm",
                              "detail": "FE Robot(fe_robot) 确认关闭，状态 Closed"}],
    }
    out = translate_postmortem_en(rep)
    _eq(out["expected_actions"][0]["detail"], out["timeline"][0]["detail"],
        "expected_actions 复用时间轴译文")


def main():
    for fn in (test_timeline_details, test_unknown_template_falls_back_verbatim,
               test_sla_bottleneck_note_history, test_machine_fields_untouched,
               test_expected_actions_reuse_timeline_detail):
        fn()
    if _FAILED:
        print(f"✗ {len(_FAILED)} 处不符合预期：\n")
        for f in _FAILED:
            print("  - " + f)
        return 1
    print("✓ TT 复盘英文渲染用例全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
