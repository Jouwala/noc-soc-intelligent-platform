/* ============================================================================
 * location/UnifiedLocationSearch —— 位置地图左上角的统一搜索浮层
 * ============================================================================
 * 2026-12-23：完整位置页（`?page=location`）与 CCH Location 页签（`?locmap=1`）
 * 共用这一个搜索框，同时支持 **电话号码 / 站点 ID / 站点名**：
 *   · 站点：关键字防抖后查 `GET /gis/sites/search?q=&limit=20`（与人员页同一
 *     接口），候选展示站名 + site_id + 图标；选中后调用 onPickSite，由页面走
 *     原来的 `applyLocation()` 定位地图并重算最近一圈 / 链路。
 *   · 电话：`useVmaxDiagnosis` 的四源诊断 + CCA 一次查询会打多个上游（约 20
 *     秒），不能每次击键自动触发。因此输入满足号码形态时在「号码」分组里给出
 *     「查询号码 N」候选项，用户明确选中后才触发订户查询，结果由页面持有的
 *     同一个 hook 驱动地图画驻留小区轨迹；本组件只展示其 loading / 成功小区数
 *     / 无结果 / 错误状态（locmap 没有侧栏，反馈必须留在浮层里）。
 *   · 不按「是否纯数字」猜测：任何关键字都同时查站点；数字形态仍会显示站点
 *     候选，只是另外多一个号码动作。号码形态时把「号码」组排前，回车走
 *     `searchEnterAction()` 显式触发号码查询（不依赖 rc-select 默认 activeIndex）；
 *     用户用方向键把高亮移到站点候选时回车仍选中该站点，想选站点 ID 也可以
 *     直接点击站点组中的候选项。
 *
 * 只挂 full 与 locmap（判定见 locationEmbed.ts::locationShowsMapSearch）；
 * maponly / coverage 原本没有搜索框，保持原样。位置沿用 left:56, top:12 避开
 * Leaflet 缩放条；浮层上的鼠标 / 滚轮 / 键盘事件停止冒泡，避免干扰地图拖拽
 * 与缩放（与旧 PhoneSearchOverlay / CoordinateSearchOverlay 同一处理）。
 * ========================================================================== */
import {
  useEffect, useId, useMemo, useRef, useState,
  type KeyboardEvent as ReactKeyboardEvent, type ReactNode,
} from 'react'
import { AutoComplete, Input, Spin, Tag } from 'antd'
import { EnvironmentOutlined, PhoneOutlined, SearchOutlined } from '@ant-design/icons'

import api from '../../api'
import { useI18n } from '../../i18n'
import { WH } from '../../theme'
import { phoneCandidateOf, searchEnterAction, SITE_SEARCH_DEBOUNCE_MS } from './searchQuery'

/** `/gis/sites/search` 的站点元素（只取本组件要用的字段）。 */
export type SearchSite = {
  site_id: string
  site_name: string
  county?: string
  region?: string
  lat: number
  lng: number
}

interface SiteSearchResp {
  sites: SearchSite[]
  total: number
}

type UnifiedOption = {
  value: string
  label: ReactNode
  /** 分组标题项带 options、没有 value（由 rc-select 按分组渲染）。 */
  options?: UnifiedOption[]
  site?: SearchSite
  phone?: string
}

export type UnifiedLocationSearchProps = {
  /** 选中站点：页面把它作为位置点（与手输坐标 / 问答助手走同一个 applyLocation）。 */
  onPickSite: (site: SearchSite) => void
  /** 选中号码：页面把它写入订阅者输入框并触发同一次 VMAX 诊断 / CCA 查询。 */
  onPickPhone: (msisdn: string) => void
  /** 以下为页面持有的 useVmaxDiagnosis 受控状态（与旧 PhoneSearchOverlay 同口径：
   *  loading 只指 CCA 查询，不把约 20 秒的四源诊断算进忙碌态）。 */
  phoneLoading: boolean
  phoneSearched: boolean
  phoneHasResult: boolean
  cellCount: number
  missing: number
  phoneError: string
}

const stop = (e: { stopPropagation: () => void }) => e.stopPropagation()

export default function UnifiedLocationSearch({
  onPickSite, onPickPhone,
  phoneLoading, phoneSearched, phoneHasResult, cellCount, missing, phoneError,
}: UnifiedLocationSearchProps) {
  const { t } = useI18n()
  const [kw, setKw] = useState('')
  const [open, setOpen] = useState(false)
  const [sites, setSites] = useState<SearchSite[]>([])
  const [sitesLoading, setSitesLoading] = useState(false)
  const [siteError, setSiteError] = useState('')
  /** 请求序号：只接受最后一次请求的响应，避免快速输入时旧结果盖住新关键字。 */
  const seqRef = useRef(0)
  /** 号码形态下按 Enter 触发查询的去重锁：keyup 之前不接受第二次触发。 */
  const phoneEnterLockRef = useRef(false)
  /** AutoComplete 当前高亮的候选项 value（用于区分号码默认项与方向键移到站点）。 */
  const activeValueRef = useRef<string | null>(null)
  const statusId = useId()

  const q = kw.trim()
  const phoneCandidate = useMemo(() => phoneCandidateOf(q), [q])

  useEffect(() => {
    /* 关键字变化后旧的键盘高亮/去重锁不再对应当前候选，先复位，
       新的高亮由 AutoComplete 的 onActive 回报。 */
    activeValueRef.current = null
    phoneEnterLockRef.current = false
    // 清空关键字也要递增序号：旧请求返回时序号不再匹配，不会把旧结果写回。
    if (!q) {
      seqRef.current += 1
      setSites([]); setSitesLoading(false); setSiteError('')
      return
    }
    const my = ++seqRef.current
    setSitesLoading(true); setSiteError('')
    const timer = setTimeout(() => {
      api.get('/gis/sites/search', { params: { q, limit: 20 } })
        .then((res) => {
          if (seqRef.current !== my) return
          setSites((res.data as SiteSearchResp).sites || [])
        })
        .catch((err) => {
          console.error('[UnifiedLocationSearch] sites search failed:', err?.response?.status, err?.response?.data || err)
          if (seqRef.current !== my) return
          setSites([])
          setSiteError(String(err?.response?.data?.detail || err?.message || err))
        })
        .finally(() => { if (seqRef.current === my) setSitesLoading(false) })
    }, SITE_SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [q])

  /** 两个数据源的结果按组展示：号码候选项（无需请求）与站点候选（并行查询）。 */
  const options = useMemo<UnifiedOption[]>(() => {
    const siteOptions: UnifiedOption[] = sites.map((s) => ({
      value: `site:${s.site_id}`,
      label: (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <EnvironmentOutlined style={{ color: WH.blue, flexShrink: 0 }} />
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {s.site_name || s.site_id}
          </span>
          <Tag style={{ marginLeft: 'auto', fontSize: '0.625rem', flexShrink: 0 }}>
            {s.site_id}
          </Tag>
        </div>
      ),
      site: s,
    }))
    const phoneOptions: UnifiedOption[] = phoneCandidate ? [{
      value: `phone:${phoneCandidate}`,
      label: (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <PhoneOutlined style={{ color: WH.teal, flexShrink: 0 }} />
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {t('loc.unified.queryPhone', { n: phoneCandidate })}
          </span>
        </div>
      ),
      phone: phoneCandidate,
    }] : []

    const groups: UnifiedOption[] = []
    const groupLabel = (text: string) => (
      <span style={{ fontSize: 11, color: WH.textMuted, fontWeight: 600 }}>{text}</span>
    )
    const phoneGroup: UnifiedOption = {
      value: '__group_phones__', label: groupLabel(t('loc.unified.groupPhones')), options: phoneOptions,
    }
    const siteGroup: UnifiedOption = {
      value: '__group_sites__', label: groupLabel(t('loc.unified.groupSites')), options: siteOptions,
    }
    /* 号码形态时号码组在前（回车默认命中号码查询）；站点组始终保留。 */
    if (phoneCandidate && phoneOptions.length) groups.push(phoneGroup)
    if (siteOptions.length) groups.push(siteGroup)
    return groups
  }, [sites, phoneCandidate, t])

  /** 选中号码的唯一出口：清空输入并交给页面走同一个 useVmaxDiagnosis.run()。 */
  const pickPhone = (msisdn: string) => {
    setKw('')
    setOpen(false)
    onPickPhone(msisdn)
  }

  const handleSelect = (_: string, opt: UnifiedOption) => {
    if (opt.phone) {
      // 加载中或同一次 Enter 已触发时忽略，避免重复提交上游查询。
      if (phoneLoading || phoneEnterLockRef.current) return
      pickPhone(opt.phone)
      return
    }
    setKw('')
    setOpen(false)
    if (opt.site) onPickSite(opt.site)
  }

  /* Enter 捕获阶段：号码形态下显式触发号码查询，避免依赖 rc-select 的内部
     高亮状态；同时阻止事件继续冒泡到 rc-select / Leaflet，杜绝重复查询。 */
  const handleKeyDownCapture = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const action = searchEnterAction({
      key: e.key,
      phoneCandidate,
      composing: e.nativeEvent.isComposing || e.keyCode === 229,
      loading: phoneLoading,
      locked: phoneEnterLockRef.current,
      open,
      activeValue: activeValueRef.current,
    })
    if (action === 'pass') return
    /* 输入法组合中：只阻止 rc-select / Leaflet 收到 Enter，不 preventDefault()，
       否则会打断 IME 的确认 / 上屏（旧 PhoneSearchOverlay 同样直接返回）。 */
    if (action === 'composing') {
      e.stopPropagation()
      return
    }
    e.preventDefault()
    e.stopPropagation()
    if (action === 'phone' && phoneCandidate) {
      phoneEnterLockRef.current = true
      pickPhone(phoneCandidate)
    }
  }

  const handleKeyUpCapture = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter') phoneEnterLockRef.current = false
  }

  const notFoundContent = (() => {
    if (!q) return null
    if (sitesLoading) {
      return (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: WH.textMuted }}>
          <Spin size="small" />{t('loc.unified.loading')}
        </span>
      )
    }
    if (siteError) {
      return <span style={{ color: WH.danger }}>{t('loc.unified.siteFailed', { msg: siteError })}</span>
    }
    return <span style={{ color: WH.textMuted }}>{t('loc.unified.noResult')}</span>
  })()

  /* 订阅者查询状态：locmap 没有侧栏，这行反馈是唯一的结果出口。 */
  const phoneStatus = (() => {
    if (phoneLoading) return t('loc.sub.loading')
    if (phoneError && !phoneHasResult) {
      return <span style={{ color: WH.danger }}>{t('loc.phone.failed', { msg: phoneError })}</span>
    }
    if (!phoneSearched) return null
    if (!phoneHasResult) return t('loc.sub.noCells')
    return (
      <>
        {t('loc.sub.cells', { n: cellCount })}
        {missing > 0 ? ` · ${t('loc.sub.missingCoords', { n: missing })}` : ''}
      </>
    )
  })()
  const hasStatus = !!(phoneStatus || siteError)

  return (
    <div
      role="search"
      aria-label={t('loc.unified.placeholder')}
      style={{
        /* left 56：Leaflet 默认缩放条在左上角（容器相对 x 10..44），与人员页
           MapSearch 同一位置约定 —— 留 12px 间隙，宽度同步扣掉左侧多占的 44px。 */
        position: 'absolute', left: 56, top: 12, zIndex: 1000,
        width: 'min(320px, calc(100% - 68px))',
      }}
      onKeyDownCapture={handleKeyDownCapture}
      onKeyUpCapture={handleKeyUpCapture}
      onMouseDown={stop}
      onDoubleClick={stop}
      onWheel={stop}
      onKeyDown={stop}
    >
      <AutoComplete
        value={kw}
        open={open && !!q}
        onOpenChange={(next) => { if (!next) setOpen(false); else if (q) setOpen(true) }}
        onChange={(v) => { setKw(v); setOpen(!!String(v || '').trim()) }}
        onSelect={handleSelect}
        options={options}
        /* 号码形态时开启首项高亮，让下拉的键盘视觉焦点与 Enter 行为一致；
           同时由上面的 Enter 捕获决策兜底（不依赖 rc-select 内部实现）。 */
        defaultActiveFirstOption={!!phoneCandidate}
        onActive={(v) => { activeValueRef.current = v == null ? null : String(v) }}
        notFoundContent={notFoundContent}
        style={{ width: '100%' }}
      >
        <Input
          prefix={<SearchOutlined />}
          name="locationSearch"
          autoComplete="off"
          spellCheck={false}
          placeholder={t('loc.unified.placeholder')}
          aria-label={t('loc.unified.placeholder')}
          aria-describedby={hasStatus ? statusId : undefined}
          aria-invalid={phoneError && !phoneHasResult ? true : undefined}
          status={phoneError && !phoneHasResult ? 'error' : undefined}
          allowClear
          size="small"
          maxLength={48}
          style={{ background: 'var(--wh-card-bg)', backdropFilter: 'blur(6px)' }}
        />
      </AutoComplete>
      {hasStatus && (
        <div
          id={statusId}
          role="status"
          aria-live="polite"
          style={{
            marginTop: 4,
            padding: '3px 7px',
            fontSize: 11,
            lineHeight: 1.5,
            color: WH.textMuted,
            background: WH.cardBg,
            border: WH.cardBorder,
            borderRadius: 4,
          }}
        >
          {phoneStatus && <div>{phoneStatus}</div>}
          {siteError && (
            <div style={{ color: WH.danger }}>{t('loc.unified.siteFailed', { msg: siteError })}</div>
          )}
        </div>
      )}
    </div>
  )
}
