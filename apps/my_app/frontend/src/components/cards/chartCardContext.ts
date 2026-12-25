/**
 * ChartCard 与内部 ECharts 的轻量注册通道。
 *
 * 页面把外层 CardBase/Card 换成 ChartCard 即可：被包在里面的 ReactECharts 会通过
 * ChartCardContext 注册实例 getter，ChartCard 的工具栏无需每页再手写 ref 与
 * getChart。显式传入 ChartCard 的 getChart 仍优先（NativeBoard 等已接入页继续使用）。
 */
import { createContext } from 'react'
import type { ChartImageSource } from '../../utils/chartImage'

export type ChartGetter = () => ChartImageSource | null | undefined
export type RegisterChart = (getter: ChartGetter) => () => void

export const ChartCardContext = createContext<RegisterChart | null>(null)
