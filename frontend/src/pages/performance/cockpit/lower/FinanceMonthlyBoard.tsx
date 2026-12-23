import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { CompressOutlined, ExpandOutlined } from '@ant-design/icons'
import { Button, Segmented, Select, Space } from 'antd'
import { useCockpitFinanceMonthly } from '../../../../api/hooks/useCockpit'
import { EmptyState, ErrorState, PageSkeleton } from '../../../../components/shared'
import type { FinanceNode } from '../../../../types/cockpit'
import { FinanceTreeTable } from './FinanceTreeTable'

export interface FinanceMonthlyBoardProps {
  operator?: string
}

type FinanceDimension = 'platform' | 'department'

function collectExpandableKeys(nodes: FinanceNode[], out: Set<string>): void {
  for (const node of nodes) {
    if (Array.isArray(node.children) && node.children.length > 0) {
      out.add(node.key)
      collectExpandableKeys(node.children, out)
    }
  }
}

export const FinanceMonthlyBoard: React.FC<FinanceMonthlyBoardProps> = ({
  operator,
}) => {
  const [selectedMonth, setSelectedMonth] = useState<string | undefined>(undefined)
  const [dimension, setDimension] = useState<FinanceDimension>('platform')
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(
    () => new Set(['total']),
  )

  const { data, isLoading, isFetching, isError, error, refetch } =
    useCockpitFinanceMonthly({
      month: selectedMonth,
      dimension,
      operator,
    })

  // 仅在维度或月份切换时恢复默认展开：total 根展开至小计层（避免后台刷新重置用户展开态）
  const resolvedMonth = data?.month
  useEffect(() => {
    if (!resolvedMonth) return
    setExpandedKeys(new Set(['total']))
  }, [dimension, resolvedMonth])

  const allExpandableKeys = useMemo(() => {
    const set = new Set<string>()
    if (data?.roots) {
      collectExpandableKeys(data.roots, set)
    }
    return set
  }, [data?.roots])

  const isAllExpanded =
    allExpandableKeys.size > 0 &&
    Array.from(allExpandableKeys).every((k) => expandedKeys.has(k))
  const isAllCollapsed = expandedKeys.size === 0

  const handleToggleKey = useCallback((key: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(key)) {
        next.delete(key)
      } else {
        next.add(key)
      }
      return next
    })
  }, [])

  const handleExpandAll = () => {
    setExpandedKeys(new Set(allExpandableKeys))
  }

  const handleCollapseAll = () => {
    setExpandedKeys(new Set())
  }

  const monthSelectOptions = useMemo(
    () =>
      (data?.month_options ?? []).map((opt) => ({
        value: opt.month,
        label: opt.label,
      })),
    [data?.month_options],
  )

  const currentMonthMeta = useMemo(
    () =>
      (data?.month_options ?? []).find(
        (opt) => opt.month === (selectedMonth || data?.month),
      ),
    [data?.month_options, data?.month, selectedMonth],
  )

  return (
    <section
      className="cockpit-lower-section"
      aria-label="月度财报树形表"
    >
      <div className="cockpit-finance-toolbar">
        <div className="cockpit-lower-title-group">
          <h3 className="cockpit-lower-title">月度财报树形表</h3>
          {currentMonthMeta && (
            <span
              className={`cockpit-lower-pill wb-num${currentMonthMeta.is_partial ? ' cockpit-lower-pill-primary' : ''}`}
            >
              {currentMonthMeta.label}
            </span>
          )}
          <span className="cockpit-lower-pill">
            单列全宽 · 人民币 ¥ · 上行金额 / 下行占比
          </span>
          {isFetching && data && (
            <span className="cockpit-lower-updating">数据更新中...</span>
          )}
        </div>

        <div className="cockpit-finance-controls">
          <Select
            size="small"
            style={{ minWidth: 168 }}
            value={selectedMonth || data?.month}
            options={monthSelectOptions}
            placeholder="选择财报月份"
            loading={isLoading && !data}
            disabled={!monthSelectOptions.length}
            aria-label="选择财报月份"
            onChange={(val) => setSelectedMonth(val)}
          />

          <Segmented<FinanceDimension>
            size="small"
            value={dimension}
            options={[
              { label: '平台维度', value: 'platform' },
              { label: '部门维度', value: 'department' },
            ]}
            onChange={(val) => setDimension(val)}
          />

          <Space size={4}>
            <Button
              size="small"
              icon={<ExpandOutlined />}
              disabled={isAllExpanded || !data?.roots.length}
              onClick={handleExpandAll}
            >
              全部展开
            </Button>
            <Button
              size="small"
              icon={<CompressOutlined />}
              disabled={isAllCollapsed || !data?.roots.length}
              onClick={handleCollapseAll}
            >
              仅看汇总
            </Button>
          </Space>
        </div>
      </div>

      {isLoading && !data ? (
        <PageSkeleton variant="table" />
      ) : isError && !data ? (
        <ErrorState
          error={error}
          onRetry={() => refetch()}
          title="月度财报树形表加载失败"
        />
      ) : !data || data.roots.length === 0 ? (
        <EmptyState
          title="当月暂无财报数据"
          hint="当前筛选范围或所选月份下没有可汇总的财务记录，请切换月份或放宽筛选条件。"
        />
      ) : (
        <FinanceTreeTable
          columns={data.columns}
          roots={data.roots}
          expandedKeys={expandedKeys}
          onToggleKey={handleToggleKey}
        />
      )}
    </section>
  )
}
