/* ============================================================================
 * location/LocationSearchBox —— 位置页地图左上角的站点搜索框
 * ============================================================================
 * 2026-12-09 用户要求：位置页（`?page=location`）地图上加一个搜索框，
 * 「简单一点，只要搜索框就行」，样式与交互参考人员页地图上的搜索框
 * （`personmap/MapSearch.tsx`）。
 *
 * **为什么是「站点搜索」而不是人员 + 站点**：人员页有人员针，所以要搜人；
 * 位置页的语义是「先选一个位置，再看它周围」，地图上没有人员针。这里搜
 * 全量站点（`GET /api/gis/sites/search`，与人员页同一个接口），选中后由
 * 页面把它当作位置点 —— 与手输经纬度 / 问答助手走同一个 `applyLocation()`，
 * 右侧「最近一圈站点」、MW / 光纤链路与地图取景随之重算。
 *
 * **刻意保持最小**（用户原话「只要搜索框就行」）：不另做结果列表面板、
 * 不加时间窗 / 筛选 / 图例，只留一个输入框 + 下拉候选。只挂完整页；
 * `?maponly=1` / `?page=coverage` / CCH 的 `?locmap=1` 仍走各自入口，
 * 判定见 `location/locationEmbed.ts::locationShowsSiteSearch`。
 * ========================================================================== */
import { useEffect, useMemo, useRef, useState } from 'react'
import { AutoComplete, Input, Tag } from 'antd'
import { EnvironmentOutlined, SearchOutlined } from '@ant-design/icons'

import api from '../../api'
import { useI18n } from '../../i18n'
import { WH } from '../../theme'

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

/** 关键字防抖（毫秒）。与人员页 MapSearch 同值：太短会在每次击键都打后端。 */
const DEBOUNCE_MS = 250

export function LocationSearchBox({ onPick }: {
  /** 选中一个站点：调用方把它作为位置点（地图取景 / 半径圈 / 列表重算）。 */
  onPick: (site: SearchSite) => void
}) {
  const { t } = useI18n()
  const [kw, setKw] = useState('')
  const [remote, setRemote] = useState<SearchSite[]>([])
  const [loading, setLoading] = useState(false)
  /** 请求序号：只接受最后一次请求的响应，避免快速输入时旧结果盖住新关键字。 */
  const seqRef = useRef(0)

  useEffect(() => {
    const q = kw.trim()
    // 清空关键字也要递增序号：否则清空前发出的请求返回时序号仍然匹配，
    // 会把旧关键字的结果写回空下拉（注释里承诺的「防陈旧响应」不成立）。
    if (!q) { seqRef.current++; setRemote([]); setLoading(false); return }
    const my = ++seqRef.current
    setLoading(true)
    const timer = setTimeout(() => {
      api.get('/gis/sites/search', { params: { q, limit: 20 } })
        .then(res => {
          if (seqRef.current !== my) return          // 陈旧响应，丢弃
          setRemote((res.data as SiteSearchResp).sites || [])
        })
        .catch(err => {
          console.error('[LocationSearchBox] sites search failed:', err?.response?.status, err?.response?.data || err)
          if (seqRef.current === my) setRemote([])
        })
        .finally(() => { if (seqRef.current === my) setLoading(false) })
    }, DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [kw])

  /** 后端已按关键字过滤并排好序；这里只做展示映射，不再二次筛选。 */
  const options = useMemo(() => remote.map(s => ({
    value: s.site_id,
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
  })), [remote])

  const handleSelect = (_: string, opt: { site: SearchSite }) => {
    onPick(opt.site)
    // 选完清空输入，避免下拉继续遮住地图（与人员页同一处理）
    setKw('')
  }

  return (
    <div style={{
      /* left 56：Leaflet 默认缩放条在左上角（容器相对 x 10..44），与人员页
         MapSearch 同一位置约定 —— 留 12px 间隙，宽度同步扣掉左侧多占的 44px。 */
      position: 'absolute', left: 56, top: 12, zIndex: 1000,
      width: 'min(320px, calc(100% - 68px))',
    }}>
      <AutoComplete
        value={kw}
        onChange={setKw}
        onSelect={handleSelect}
        options={options}
        style={{ width: '100%' }}
        notFoundContent={kw.trim() && !loading ? t('loc.siteSearch.noResult') : null}
      >
        <Input
          prefix={<SearchOutlined />}
          placeholder={t('loc.siteSearch.placeholder')}
          aria-label={t('loc.siteSearch.placeholder')}
          allowClear
          size="small"
          style={{ background: 'var(--wh-card-bg)', backdropFilter: 'blur(6px)' }}
        />
      </AutoComplete>
    </div>
  )
}
