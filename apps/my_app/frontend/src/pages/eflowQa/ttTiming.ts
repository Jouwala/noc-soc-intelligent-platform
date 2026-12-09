/**
 * TT「时间差（告警 → 派单）」的展示格式化。
 *
 * `apps/eflow_Q&A/tools/inspect_tt.py` 的 `lag_text` 是写死的中文
 * （`0 小时 15 分 33 秒  (0.26 h)`），英文界面会直接露出中文；这里用报告里已有的
 * `timing.alarm_occur_time` / `timing.created_time` 两个时刻重算同一个差值，
 * 再按当前语言渲染。只算两个时刻的差，不做时区换算 —— 两者同源同时区，
 * 差值与浏览器时区无关（用 Date.UTC 拼装，避开夏令时）。
 */

/** 后端 `fmt_dt` 原样透出的时间串；支持 `YYYY-MM-DD HH:mm:ss[.fff]`、
 *  `YYYY/MM/DD ...`、`YYYY-MM-DDTHH:mm:ss`。解析失败返回 null。 */
export function parseTtTime(value: unknown): number | null {
  const s = String(value ?? '').trim()
  const m = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/.exec(s)
  if (!m) return null
  const [, y, mo, d, h, mi, sec] = m
  return Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(sec || 0))
}

/** 告警 → 派单的间隔（秒）；任一时刻缺失/不可解析返回 null。
 *  与 `inspect_tt.py` 一样只取差值，负数（派单早于告警）由调用方决定怎么显示。 */
export function ttLagSeconds(alarm: unknown, created: unknown): number | null {
  const a = parseTtTime(alarm)
  const c = parseTtTime(created)
  if (a == null || c == null) return null
  return Math.round((c - a) / 1000)
}
