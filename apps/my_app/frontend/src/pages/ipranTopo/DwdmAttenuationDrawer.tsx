/* DWDM 链路光衰明细（下钻抽屉，2026-12-08；2026-12-09 表格拆成共用组件）。
 *
 * 从右栏「DWDM 链路光衰」卡进入，也可用 `&drill=attenuation` 深链直接打开
 * （门户 DWDM 卡自 2026-12-09 起改开 ?page=dwdm 专页，不再走这条深链）。
 * 表格本体见 `DwdmAttenuationTable.tsx` —— `?page=dwdm`（门户 DWDM 卡的新落点）
 * 把同一份表格常驻在页面上，两处共用一份，避免口径与列定义分叉。
 */
import { Drawer } from 'antd'

import { useI18n } from '../../i18n'
import DwdmAttenuationTable from './DwdmAttenuationTable'
import type { OpticalDesignMeta } from './types'

interface Props {
  open: boolean
  onClose: () => void
  design?: OpticalDesignMeta | null
  /** 光功率还没取回来（设计值校验要等 ?optical=1 的响应）：先转圈，不要先报错 */
  loading?: boolean
  sampledAt: string | null
}

export default function DwdmAttenuationDrawer({ open, onClose, design, loading, sampledAt }: Props) {
  const { t } = useI18n()

  return (
    <Drawer
      placement="right"
      width="min(96vw, 72rem)"
      open={open}
      onClose={onClose}
      destroyOnClose
      title={t('ipranTopo.design.drawerTitle')}
    >
      <DwdmAttenuationTable design={design} loading={loading} sampledAt={sampledAt} />
    </Drawer>
  )
}
