import React, { useState } from 'react'
import { DownOutlined, ReloadOutlined, UpOutlined } from '@ant-design/icons'
import { Button, Checkbox, Select, Space } from 'antd'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import { COUNTRY_CN } from '../../utils/format'

export interface FilterBarOptions {
  supervisors?: string[]
  departments?: string[]
  platforms?: string[]
  countries?: string[]
  goods_tiers?: string[]
  warehouse_types?: string[]
}

export type FilterBarHideableField = 'days' | 'platform' | 'warehouse_type' | 'age_bucket' | 'accrual_only'

export interface FilterBarProps {
  options?: FilterBarOptions
  showDays?: boolean
  showSupervisor?: boolean
  showPlatform?: boolean
  showCountry?: boolean
  showPallet?: boolean
  showMore?: boolean
  hideFields?: FilterBarHideableField[]
  extra?: React.ReactNode
}

const DAY_OPTIONS = [
  { value: 1, label: '昨日' },
  { value: 7, label: '7D' },
  { value: 15, label: '15D' },
  { value: 30, label: '30D' },
]

const DEFAULT_PLATFORMS = ['Shopee', 'TikTok', 'Lazada', 'Temu']
const DEFAULT_COUNTRIES = ['TH', 'PH', 'MY', 'VN', 'BR', 'ID']
const DEFAULT_TIERS = ['大货(15+16部)', '深圳小货(17部)', '纯小货']
const DEFAULT_WAREHOUSES = ['海外仓', '国内仓']

export const FilterBar: React.FC<FilterBarProps> = ({
  options,
  showDays = true,
  showSupervisor = true,
  showPlatform = true,
  showCountry = true,
  showPallet = true,
  showMore = true,
  hideFields,
  extra,
}) => {
  const { user } = useAuth()
  const {
    filters,
    setFilters,
    resetFilters,
    lockedSupervisor,
    supervisorLockedBySelf,
    lockSupervisor,
    clearSupervisor,
  } = useGlobalFilter()
  const [moreOpen, setMoreOpen] = useState(false)

  const hidden = new Set<FilterBarHideableField>(hideFields || [])
  const renderDays = showDays && !hidden.has('days')
  const renderPlatform = showPlatform && !hidden.has('platform')
  const renderWarehouse = !hidden.has('warehouse_type')
  const renderAgeBucket = !hidden.has('age_bucket')
  const renderAccrualOnly = !hidden.has('accrual_only')

  const canSelectSupervisor = user && user.role !== 'operator'
  const supList = options?.supervisors || []
  const deptList = options?.departments || []
  const platList = options?.platforms?.length ? options.platforms : DEFAULT_PLATFORMS
  const countryList = options?.countries?.length ? options.countries : DEFAULT_COUNTRIES
  const tierList = options?.goods_tiers?.length ? options.goods_tiers : DEFAULT_TIERS
  const whList = options?.warehouse_types?.length ? options.warehouse_types : DEFAULT_WAREHOUSES

  const handleSupervisorChange = (val: string | undefined) => {
    if (!val) {
      clearSupervisor()
      setFilters({ supervisor: '' })
    } else {
      lockSupervisor(val)
    }
  }

  return (
    <div className="wb-filter-bar" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
        <Space wrap size={8}>
          {renderDays && (
            <div className="wb-seg-group" role="group" aria-label="时间范围">
              {DAY_OPTIONS.map((opt) => {
                const active = filters.days === opt.value
                return (
                  <button
                    key={opt.value}
                    type="button"
                    className={`wb-seg-btn${active ? ' active' : ''}`}
                    aria-pressed={active}
                    onClick={() => setFilters({ days: opt.value })}
                  >
                    {opt.label}
                  </button>
                )
              })}
            </div>
          )}

          {showSupervisor && canSelectSupervisor && (
            <Select
              size="small"
              allowClear={!supervisorLockedBySelf}
              disabled={supervisorLockedBySelf}
              placeholder="全部主管"
              value={(lockedSupervisor || filters.supervisor) || undefined}
              onChange={handleSupervisorChange}
              style={{ width: 128 }}
              showSearch
              options={supList.map((s) => ({ value: s, label: s }))}
            />
          )}

          {renderPlatform && (
            <Select
              size="small"
              allowClear
              placeholder="全部平台"
              value={filters.platform || undefined}
              onChange={(v) => setFilters({ platform: v || '' })}
              style={{ width: 112 }}
              options={platList.map((p) => ({ value: p, label: p }))}
            />
          )}

          {showCountry && (
            <Select
              size="small"
              allowClear
              placeholder="全部站点"
              value={filters.country || undefined}
              onChange={(v) => setFilters({ country: v || '' })}
              style={{ width: 128 }}
              popupMatchSelectWidth={148}
              options={countryList.map((c) => ({ value: c, label: COUNTRY_CN[c] ? `${COUNTRY_CN[c]} (${c})` : c }))}
            />
          )}

          {showPallet && (
            <Select
              size="small"
              value={filters.pallet}
              onChange={(v) => setFilters({ pallet: v })}
              style={{ width: 116 }}
              options={[
                { value: 'all', label: '全部货盘' },
                { value: 'normal', label: '正常货盘' },
                { value: 'clearance', label: '清仓淘汰盘' },
              ]}
            />
          )}

          {showMore && (
            <Button
              size="small"
              type="text"
              style={{ color: moreOpen ? 'var(--wb-primary)' : 'var(--wb-text-2)' }}
              onClick={() => setMoreOpen((v) => !v)}
              icon={moreOpen ? <UpOutlined /> : <DownOutlined />}
            >
              更多筛选
            </Button>
          )}

          <Button
            size="small"
            type="text"
            style={{ color: 'var(--wb-text-3)' }}
            icon={<ReloadOutlined />}
            onClick={resetFilters}
          >
            重置
          </Button>
        </Space>

        {extra && <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>{extra}</div>}
      </div>

      {showMore && moreOpen && (
        <div
          style={{
            paddingTop: 8,
            borderTop: '1px solid var(--wb-divider)',
            display: 'flex',
            flexWrap: 'wrap',
            gap: 8,
            alignItems: 'center',
          }}
        >
          {deptList.length > 0 && (
            <Select
              size="small"
              allowClear
              placeholder="全部部门"
              value={filters.department || undefined}
              onChange={(v) => setFilters({ department: v || '' })}
              style={{ width: 164 }}
              popupMatchSelectWidth={220}
              showSearch
              options={deptList.map((d) => ({ value: d, label: d }))}
            />
          )}

          <Select
            size="small"
            allowClear
            placeholder="大小货"
            value={filters.goods_tier || undefined}
            onChange={(v) => setFilters({ goods_tier: v || '' })}
            style={{ width: 146 }}
            options={tierList.map((t) => ({ value: t, label: t }))}
          />

          {renderWarehouse && (
            <Select
              size="small"
              allowClear
              placeholder="仓库类型"
              value={filters.warehouse_type || undefined}
              onChange={(v) => setFilters({ warehouse_type: v || '' })}
              style={{ width: 112 }}
              options={whList.map((w) => ({ value: w, label: w }))}
            />
          )}

          {renderAgeBucket && (
            <Select
              size="small"
              value={filters.age_bucket}
              onChange={(v) => setFilters({ age_bucket: v })}
              style={{ width: 124 }}
              options={[
                { value: 'all', label: '全部品龄' },
                { value: 'new_60', label: '≤60天新品' },
                { value: 'old_60', label: '>60天老品' },
              ]}
            />
          )}

          {renderAccrualOnly && (
            <Checkbox
              checked={filters.accrual_only}
              onChange={(e) => setFilters({ accrual_only: e.target.checked })}
            >
              仅看 12.2 计提名单 (4,229)
            </Checkbox>
          )}
        </div>
      )}
    </div>
  )
}
