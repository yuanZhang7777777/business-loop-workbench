import { message } from 'antd'
import { useGlobalFilter } from '../../../context/GlobalFilterContext'
import type { CockpitPeriod } from '../../../types/cockpit'

// 每个榜单用自身响应中的实际周期。切换筛选时不得用旧行拼接新条件。
export function useShopDrill(period: CockpitPeriod | undefined, operator: string | undefined, pending: boolean) {
  const { navigate } = useGlobalFilter()
  return (shop: string) => {
    if (pending || !period) {
      message.info('正在更新榜单，请稍后再查看店铺')
      return
    }
    const range = { date: period.anchor_date, granularity: period.granularity, operator: operator || '' }
    const history = window.history
    history.replaceState({ ...history.state, wbCockpit: range }, '')
    navigate('perf.shops', { q: shop, from: 'cockpit', ...range })
  }
}
