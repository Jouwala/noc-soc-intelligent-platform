"""TT 复盘报告的英文渲染层（只服务 `/api/eflow-qa/_tt_postmortem/{tt_no}`）。

背景
----
复盘服务 `backend/services/tt_postmortem/` 的 `timeline[].detail` / `sla.cause` /
`time_spent.bottleneck_note` / `note` / `history_match` 等**展示句**全是中文硬编码，
后端内部以中文为准（日志、缓存、上游数据都保持原样），只在响应离开进程前翻译。
`api_i18n.py` 的通用 `_EXACT` / `_TEMPLATES` 表是按「整句 + 变量」匹配的，
而这些句子是**模板拼出来的长句**（内含人名、单号、规则名、阶段名），
且有一半字段的值是前端做精确匹配的依据（owner / creator_kind / label / step），
整树递归翻译会把匹配改坏 —— 所以逐字段白名单翻译单独成这个模块。

边界（务必遵守）
----------------
1. 只翻译**只给人看的句子**；`owner` / `creator_kind` / `label` / `phase_label` /
   `status` / `linkage` / `wo_creator_kind` / 人名 / 单号 / 规则名一律不动，
   它们或由前端 `utils/ttVocab.ts` 精确反查，或本身就是上游数据。
2. 认不出的模板**原样返回**：最坏结果是英文界面看到一句中文，不会变成半截文案
   （`A → ` 这种），也不会让前端匹配失效。
3. 中文模式完全不经过这里；`translate_postmortem()` 只在 `Accept-Language: en` 时调用。

模板漂移的防线：`tests/test_tt_postmortem_i18n.py` 用真实样本句逐条断言；
`TMP/_tt_i18n_audit.py` 可对线上接口批量抽查（见 `docs/manual/11-feature-guide.md` 14c）。
"""

import re

# ---------------------------------------------------------------- 词表
# 只收「后端固定词表」的取值；人名、工号、规则名、NOC 填报内容属数据，不翻译。
_OWNER_EN = {
    "系统/流程": "system / process",
    "系统/自愈": "system / self-heal",
    "（未记录操作人）": "(no operator recorded)",
}

_KIND_EN = {"系统自动": "automatic", "人工": "manual", "未知": "unknown"}

_CAT_EN = {
    "auto_dispatched": "auto-dispatched",
    "rule_stopped": "rule stopped",
    "rule_vacuum": "rule vacuum",
    "no_rule_or_p4": "no rule / P4 self-heal",
}

# 里程碑全名（STAGE_CONTRACT）与分段短名（_SEG_META 第二列）两套都要认
_NODE_EN = {
    "告警发生": "alarm raised",
    "TT 自动建单": "TT auto-created",
    "TT 建单": "TT created",
    "派单路由决定": "dispatch route decided",
    "FO Accept 接单": "FO Accept",
    "FO 接单": "FO accepted",
    "WO 派单": "WO dispatched",
    "现场处置": "on-site action",
    "现场出发": "departure",
    "现场步骤": "on-site step",
    "告警清除/自愈": "alarm cleared / self-healed",
    "FO Process 填报": "FO Process report",
    "FO 提交关单": "FO close report",
    "Confirm 关单": "confirm close",
    "确认关单": "close confirmed",
    "至今（未见关单）": "so far (no close yet)",
}

_CJK = re.compile(r"[\u4e00-\u9fff]")

# 时间归因的阶段名（`_PHASE_LABEL`）。与里程碑全名不同：这里「关单确认」是**阶段**
# （close confirmation），不是「Confirm 关单」那一步（close confirmed），二者要分开译。
_PHASE_EN = {
    "建单时延": "ticket creation delay",
    "接单等待": "acceptance wait",
    "派单": "dispatch",
    "现场响应等待": "on-site response wait",
    "现场作业": "on-site work",
    "告警清除": "alarm clearing",
    "提交关单": "close report submission",
    "关单确认": "close confirmation",
    "其他": "other",
}

# 纯标点残留（如 `9910 Loguatuo（1005001，ZTE_RAN_ENODEB）`）转半角；
# 只在串内已无汉字时调用，避免把人名/规则名里的中文标点一起改掉。
_PUNCT_MAP = {"（": " (", "）": ")", "，": ", ", "；": "; ", "：": ": ",
              "「": '"', "」": '"', "、": ", "}


def _punct(s):
    if not isinstance(s, str) or _CJK.search(s):
        return s
    out = s
    for zh, en in _PUNCT_MAP.items():
        out = out.replace(zh, en)
    # ` (x)` 前若已有空格不要叠加；`(x,  y)` 的双空格收一个
    out = re.sub(r"\s+\(", " (", out)
    out = re.sub(r"\(\s+", "(", out)
    out = re.sub(r",\s{2,}", ", ", out)
    return out


def _owner(s):
    return _OWNER_EN.get(s, s)


def _node(s):
    return _NODE_EN.get(s, s)


def _span(s):
    """`A → B` 两端都认得出才翻，否则原样（宁可中文，不要半截）。"""
    if not isinstance(s, str):
        return s
    parts = s.split(" → ")
    if len(parts) != 2:
        return s
    a, b = _NODE_EN.get(parts[0].strip()), _NODE_EN.get(parts[1].strip())
    return f"{a} → {b}" if a and b else s


# ---------------------------------------------------------------- 单句翻译
def _assignment_en(s):
    """`_resolve_assignment()` 的三态结论（嵌在 TT 建单那一跳的 detail 里）。"""
    m = re.match(r"^\*\*已指派到个人\*\*：(.*)（来自 WO `(.*)`）$", s)
    if m:
        return (f"**assigned to individuals**: {m.group(1).replace('、', ', ')} "
                f"(from WO `{m.group(2)}`)")
    if s.startswith("**已指派到个人**："):
        return ("**assigned to individuals**: "
                + s[len("**已指派到个人**："):].replace("、", ", "))
    m = re.match(r"^未指派到个人，落\*\*群组池\*\*：(.*)（`G:` 前缀表示群组）$", s)
    if m:
        return ("not assigned to an individual; it landed in the **group pool**: "
                + m.group(1) + " (`G:` prefix means group)")
    if s == "未指派到任何人，且当前处理人为空":
        return "not assigned to anyone, and the current handler is empty"
    return s


# ---------------------------------------------------------------- 时间轴明细
# 每个函数返回 None 表示「模板不认识」，调用方回落原文。
def _d_alarm_occur(d, _it):
    m = re.match(r"^(.*?)（(.*?)）$", d, re.S)
    if not m:
        return None
    inner = _punct(m.group(2))
    return f"{m.group(1).strip()} ({inner})"


def _d_tt_create(d, _it):
    m = re.match(r"^creator=(.*?)，级别 (.*?)；指派：(.*)$", d, re.S)
    if not m:
        return None
    return (f"creator={m.group(1)}, severity {m.group(2)}; "
            f"assignment: {_assignment_en(m.group(3))}")


def _d_dispatch_route(d, _it):
    m = re.match(r"^WO 由 (.*?) (自动|人工) 建单$", d)
    if m:
        way = "automatically" if m.group(2) == "自动" else "manually"
        return f"WO {way} created by {m.group(1)}"
    fixed = {
        "ERA 站断站类告警，规则 #203 应覆盖但未建 WO —— 异常，需查 #203 与站点数据":
            "ERA site-down alarm: rule #203 should cover it but no WO was created - "
            "this is abnormal; check rule #203 and the site data",
    }
    if d in fixed:
        return fixed[d]
    m = re.match(r"^REGULAR 站断站类告警，自动推单规则 #(\d+) 已于 (.*?) 停用，"
                 r"本单落入 NOC 人工通道 → 无 WO$", d)
    if m:
        return (f"REGULAR site-down alarm: auto-dispatch rule #{m.group(1)} was disabled at "
                f"{m.group(2)}, so this ticket fell back to the manual NOC channel - no WO")
    m = re.match(r"^告警码 (.*?) 所属的推单规则已 STOP（覆盖码集合：(.*?)）；"
                 r"落回 NOC 人工通道 → 无 WO$", d)
    if m:
        return (f"The dispatch rule covering alarm code {m.group(1)} is STOPPED "
                f"(covered codes: {m.group(2)}); it fell back to the manual NOC channel - no WO")
    m = re.match(r"^告警码 (.*?) 不在 ACTIVE 推单规则覆盖集合 (.*?) 内；规则真空，需新增兜底$", d)
    if m:
        return (f"Alarm code {m.group(1)} is not covered by any ACTIVE dispatch rule "
                f"(covered set: {m.group(2)}); this is a rule vacuum - add a fallback rule")
    m = re.match(r"^断站类告警码 (.*?)，未命中任何 ACTIVE 推单规则"
                 r"（siteSubtype=(.*?)）$", d)
    if m:
        return (f"Site-down alarm code {m.group(1)} matched no ACTIVE dispatch rule "
                f"(siteSubtype={m.group(2)})")
    m = re.match(r"^告警码 (.*?) 不在断站类集合内，可能为小区级 / 板件级告警，"
                 r"或 P4 自愈型无需现场$", d)
    if m:
        return (f"Alarm code {m.group(1)} is not a site-down code; it may be a cell- or "
                f"board-level alarm, or a P4 self-heal case that needs no field work")
    return None


def _d_fo_accept(d, _it):
    m = re.match(r"^(.*?) 接单(.*?)，Assign To=(.*)$", d, re.S)
    if not m:
        return None
    who, flags, assign_to = m.group(1), m.group(2), m.group(3)
    extra = ""
    if "机器人自动接单" in flags:
        extra += " (robot auto-accepted)"
    if "夜班时段" in flags:
        extra += " (night shift)"
    return f"{who} accepted{extra}, Assign To={assign_to}"


def _wo_label(no):
    """后端把 `WO2026…` 又拼了一次 "WO " 前缀，英文里别显示成 `WO WO2026…`。"""
    return no if str(no).upper().startswith("WO") else f"WO {no}"


def _d_wo_dispatch(d, _it):
    if d.startswith("未产生 WO（"):
        cat = d[len("未产生 WO（"):-1]
        return f"No WO created ({_CAT_EN.get(cat, cat)})"
    m = re.match(r"^WO (.*?)，创建者=(.*?)（(.*?)）$", d)
    if m:
        kind = _KIND_EN.get(m.group(3), m.group(3))
        return f"{_wo_label(m.group(1))}, creator={m.group(2)} ({kind})"
    return None


_ONSITE_BASE = ("No on-site action evidence: the WO's depart / arrive / leave details are all "
                "empty, and eflow_tt has no dedicated arrival field.")


def _d_onsite_action(d, _it):
    if d.startswith("无现场动作证据："):
        if d.endswith("本单未产生 WO。"):
            return _ONSITE_BASE + " No WO was created for this ticket."
        # 注意 `WO \S+`：正文里先出现的是「WO 的出发/到场/离场明细…」，
        # 用 `WO (.+?) 由` 会从那个 "WO " 起匹配，把整段说明吞进单号里。
        m = re.search(r"(WO \S+) 由 (.*?)（(.*?)）创建，\*\*不能据此推定现场有人\*\*。$", d)
        if m:
            kind = _KIND_EN.get(m.group(3), m.group(3))
            return (_ONSITE_BASE + f" {_wo_label(m.group(1))} was created by "
                    f"{m.group(2)} ({kind}) - **that does not mean anyone was on site**.")
        return None
    # 有出发/到场/离场明细：`出发 TS OP；到场 TS OP`
    parts = [p for p in d.split("；") if p.strip()]
    out = []
    for p in parts:
        m = re.match(r"^(出发|到场|离场) (.*?) (.*)$", p.strip())
        if not m:
            return None
        label = {"出发": "departure", "到场": "arrival", "离场": "leave"}[m.group(1)]
        out.append(f"{label} {m.group(2)} {m.group(3)}")
    return "; ".join(out) if out else None


_CLEAR_NOTES = {
    "（未见现场动作，判定为自愈）":
        "(no on-site action seen; judged self-healed)",
    "（无现场动作明细，判定为自愈/远程收口）":
        "(no on-site detail; judged self-healed / closed remotely)",
    "（告警先清除，现场动作在其后 —— 属自愈/远程恢复后补现场动作）":
        "(the alarm cleared first and on-site actions came later - self-heal / remote "
        "recovery followed by field work)",
    "（现场动作早于告警清除）": "(on-site action preceded alarm clearing)",
}


def _d_alarm_clear(d, _it):
    m = re.match(r"^持续 (\S+)( （.*）)?$", d, re.S)
    if not m:
        return None
    out = f"Lasted {m.group(1)}"
    note = (m.group(2) or "").strip()
    if note:
        en = _CLEAR_NOTES.get(note)
        if not en:               # 新措辞：宁可中文，不要半截
            return None
        out += " " + en
    return out


def _d_fo_process(d, _it):
    m = re.match(r"^(.*?) 提交 Confirm，填报根因 (.*?)(（机器人自动填报）)?$", d, re.S)
    if not m:
        return None
    root = m.group(2).replace("（空）", "(empty)")
    out = f"{m.group(1)} submitted Confirm, reported root cause {root}"
    return out + (" (robot auto-filled)" if m.group(3) else "")


def _d_confirm(d, _it):
    m = re.match(r"^(.*?) 确认关闭，状态 (.*?)(（机器人自动关单）)?$", d, re.S)
    if not m:
        return None
    out = f"{m.group(1)} confirmed and closed, status {m.group(2)}"
    return out + (" (robot auto-closed)" if m.group(3) else "")


_DETAIL_EN = {
    "alarm_occur": _d_alarm_occur,
    "tt_create": _d_tt_create,
    "dispatch_route": _d_dispatch_route,
    "fo_accept": _d_fo_accept,
    "wo_dispatch": _d_wo_dispatch,
    "onsite_action": _d_onsite_action,
    "alarm_clear": _d_alarm_clear,
    "fo_process": _d_fo_process,
    "confirm": _d_confirm,
}


def _detail_en(key, detail, item=None):
    if not isinstance(detail, str) or not detail:
        return detail
    fn = _DETAIL_EN.get(key or "")
    out = fn(detail, item or {}) if fn else None
    return out if out else _punct(detail)


# ---------------------------------------------------------------- 其它展示字段
def _sla_cause_en(s):
    if s == "SLA 正常达成":
        return "SLA met"
    if s == "SLA 已超期":
        return "SLA breached"
    m = re.match(r"^接单后到提交共 (.*?)，SLA 期限 (.*?) 之内无人推进，最终超期 (.*?)$", s)
    if m:
        return (f"{m.group(1)} elapsed from acceptance to reporting, nobody moved it before "
                f"the SLA deadline {m.group(2)}, and it ended up overdue by {m.group(3)}")
    return s


def _bottleneck_note_en(s):
    if s == "无足够时间戳做归因":
        return "Not enough timestamps to attribute the time"
    m = re.match(r"^全流程 (.*?) 中，(.*?)（(.*?)%）花在「(.*?)」（(.*?)），"
                 r"责任方：(.*?)(，超出阈值 (.*?))?$", s, re.S)
    if not m:
        return s
    out = (f"Of the {m.group(1)} end to end, {m.group(2)} ({m.group(3)}%) went to "
           f"\"{_PHASE_EN.get(m.group(4), _node(m.group(4)))}\" ({_span(m.group(5))}), "
           f"owner {_owner(m.group(6))}")
    if m.group(8):
        out += f", over the threshold by {m.group(8)}"
    return out


def _unaccounted_note_en(s):
    m = re.match(r"^有 (.*?) 未被上述分段覆盖：(.*)$", s, re.S)
    if not m:
        return s
    tail = ("usually the ticket is missing intermediate hops such as FO Accept / Confirm, "
            "or the on-site step timestamps are absent - verify the raw records manually")
    return f"{m.group(1)} is not covered by the segments above: {tail}"


def _history_match_en(s):
    m = re.match(r"^该站 history_alarm 共 (\d+) 条告警指纹$", s)
    return f"{m.group(1)} alarm fingerprints for this site in history_alarm" if m else s


_NOTE_EN = {
    "NOC 填报 POWER（供电类），但告警链路显示为传输类（TRM）故障，疑似误填。":
        "NOC reported POWER (power-related), but the alarm chain points to a transmission "
        "(TRM) fault - probably mis-reported.",
    "NOC 填报 POWER，告警链路同样指向供电类，一致。":
        "NOC reported POWER and the alarm chain also points to power - consistent.",
    "NOC 填报传输类，与告警链路一致。":
        "NOC reported a transmission fault, consistent with the alarm chain.",
    "告警链路指向供电类，但 NOC 未填报 POWER。":
        "The alarm chain points to power, but NOC did not report POWER.",
    "NOC 未填报根因（root_cause 为空），无法比对。":
        "NOC did not report a root cause (root_cause is empty); nothing to compare.",
    "该站 48h 窗口内有其它单子的告警，但告警码与本单不匹配，不能作为本单判据。":
        "This site had alarms from other tickets in the 48h window, but their alarm codes do "
        "not match this ticket's - they cannot be used as evidence here.",
    "缺少可用告警链路，无法比对（告警可能已滚出 48h 窗口）。":
        "No usable alarm chain, so no comparison is possible (the alarm may have rolled out "
        "of the 48h window).",
    # 单 TT 下钻（build_noc_tt_detail）与报告用的是同一套判定，措辞略有不同
    "缺少可用告警链路，无法比对（告警可能已滚出 history_alarm 窗口）。":
        "No usable alarm chain, so no comparison is possible (the alarm may have rolled out "
        "of the history_alarm window).",
    "NOC 填报根因与告警链路一致。":
        "NOC's reported root cause is consistent with the alarm chain.",
}


def _note_en(s):
    if s in _NOTE_EN:
        return _NOTE_EN[s]
    m = re.match(r"^告警链路判定为 (.*?)，NOC 填报 (.*?)，需人工复核。$", s)
    if m:
        return (f"The alarm chain says {m.group(1)}, NOC reported {m.group(2)} - "
                "needs manual review.")
    m = re.match(r"^NOC 填报 (.*?)，但告警链路/系统语义指向 (.*?)，"
                 r"判定为根因错位（(.*?)）。$", s)
    if m:
        kind = "other" if m.group(3) == "其它" else m.group(3)
        return (f"NOC reported {m.group(1)}, but the alarm chain / system semantics point to "
                f"{m.group(2)}; classified as a root-cause mismatch ({kind}).")
    return s


_OWNER_EVIDENCE_EN = {
    "有第三方接单明细 third_accept_detail":
        "third_accept_detail contains a third-party acceptance",
    "最后处理人 last_processer=IPT": "the last handler (last_processer) is an IPT account",
}


def _owner_evidence_en(s):
    """`owner_detail.evidence`：承接方判定的依据（2026-12-09 起常驻显示）。"""
    if s in _OWNER_EVIDENCE_EN:
        return _OWNER_EVIDENCE_EN[s]
    m = re.match(r"^状态处于第三方环节：(.*)$", s)
    if m:
        return f"status is in a third-party stage: {m.group(1)}"
    m = re.match(r"^处理群组含第三方厂商：(.*)$", s)
    if m:
        return f"the handler group contains third-party vendors: {m.group(1)}"
    return s


def _basis_en(s):
    m = re.match(r"^codename='(.*?)' 含供电语义$", s)
    if m:
        return f"codename='{m.group(1)}' implies power"
    m = re.match(r"^codename='(.*?)' 含传输语义$", s)
    if m:
        return f"codename='{m.group(1)}' implies transmission"
    m = re.match(r"^alarmcode=(.*?) 静态语义表$", s)
    if m:
        return f"alarmcode={m.group(1)} per the static semantics table"
    m = re.match(r"^alarmcode=(.*?) 语义未知（(.*?)）$", s)
    if m:
        return f"alarmcode={m.group(1)} has unknown semantics ({m.group(2)})"
    if s == "无可用告警链路信息":
        return "no usable alarm chain information"
    if s == "eflow_tt.alarm_reason_type（系统字段，无告警链路佐证）":
        return "eflow_tt.alarm_reason_type (system field, no alarm-chain evidence)"
    return s


_SOURCE_EN = {
    "dispatch_path（由 ocrule_details + eflow_site.sitesubtype 推断）":
        "dispatch_path (inferred from ocrule_details + eflow_site.sitesubtype)",
}


# ---------------------------------------------------------------- 入口
def translate_postmortem_en(report):
    """就地翻译单张 TT 复盘报告里**只用于展示**的字段；返回同一个 dict。"""
    if not isinstance(report, dict):
        return report

    en_by_key = {}
    for n in report.get("timeline") or []:
        if not isinstance(n, dict):
            continue
        if n.get("detail"):
            n["detail"] = _detail_en(n.get("key"), n["detail"], n)
            en_by_key[n.get("key")] = n["detail"]
        if n.get("source") in _SOURCE_EN:
            n["source"] = _SOURCE_EN[n["source"]]

    for a in report.get("expected_actions") or []:
        if not isinstance(a, dict) or not a.get("detail"):
            continue
        a["detail"] = en_by_key.get(a.get("key")) or _detail_en(a.get("key"), a["detail"], a)

    sla = report.get("sla")
    if isinstance(sla, dict):
        if sla.get("cause"):
            sla["cause"] = _sla_cause_en(sla["cause"])
        if sla.get("over_source") == "按 sla_deadline 与关单时间推算":
            sla["over_source"] = "derived from sla_deadline and the close time"

    ts = report.get("time_spent")
    if isinstance(ts, dict):
        if ts.get("bottleneck_note"):
            ts["bottleneck_note"] = _bottleneck_note_en(ts["bottleneck_note"])
        if ts.get("unaccounted_note"):
            ts["unaccounted_note"] = _unaccounted_note_en(ts["unaccounted_note"])

    if report.get("note"):
        report["note"] = _note_en(report["note"])
    if report.get("history_match"):
        report["history_match"] = _history_match_en(report["history_match"])

    meta = report.get("timeline_meta") or report.get("meta")
    if isinstance(meta, dict) and meta.get("note"):
        meta["note"] = ("All timestamps come from parsing the raw *_detail text of eflow_tt "
                        "plus system fields; the source field says where each came from")

    sj = report.get("system_judged")
    if isinstance(sj, dict) and sj.get("basis"):
        sj["basis"] = _basis_en(sj["basis"])

    od = report.get("owner_detail")
    if isinstance(od, dict) and isinstance(od.get("evidence"), list):
        od["evidence"] = [_owner_evidence_en(e) for e in od["evidence"]]
    return report
