// VMAX Top APP 的固定比例，与 public/vmax_cxo_dashboard.html 的 #topApps data-share 保持一致。
// 保留原页顺序作为来源真值；展示顺序由 TOP_APPS_BY_SHARE 按 #464 要求单独派生。
export type AppSpec = { name: string; share: number; category: 'video' | 'social' }

export const TOP_APPS: AppSpec[] = [
  { name: 'Facebook', share: 0.7085, category: 'video' },
  { name: 'TikTok', share: 0.0968, category: 'video' },
  { name: 'YouTube', share: 0.0528, category: 'video' },
  { name: 'WhatsApp', share: 0.0342, category: 'video' },
  { name: 'Instagram', share: 0.1382, category: 'video' },
  { name: 'Netflix', share: 0.035, category: 'video' },
  { name: 'Google Play', share: 0.018, category: 'video' },
  { name: 'Facebook Social', share: 0.042, category: 'social' },
  { name: 'YouTube Social', share: 0.025, category: 'social' },
]

// Summary 中显式标为 Social 的两项单列；其余七项沿用 Video 分组，不根据名称猜测类别。

// #464：卡片按 Summary 比例降序，避免原页顺序看起来像排名。
export const TOP_APPS_BY_SHARE: AppSpec[] = [...TOP_APPS].sort((a, b) => b.share - a.share)

// 九个比例是独立的 Summary 分摊系数、不是互斥分桶；合计 115.05%，仅用于口径说明，不能相加。
export const TOP_APP_SHARE_TOTAL_PERCENT = (TOP_APPS.reduce((sum, app) => sum + app.share, 0) * 100).toFixed(2)

export function formatSharePercent(share: number): string {
  return (share * 100).toFixed(2)
}
