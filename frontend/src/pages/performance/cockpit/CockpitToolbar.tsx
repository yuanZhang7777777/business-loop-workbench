import React, { useMemo, useState } from 'react'
import { DatePicker, Segmented, Select, Tag, Tooltip } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import 'dayjs/locale/zh-cn'
import type { CockpitGranularity, CockpitLayout } from '../../../types/cockpit'
import './cockpitToolbar.css'

dayjs.locale('zh-cn')

const DEFAULT_PLATFORMS = ['TikTok', 'Shopee', 'Lazada', 'Temu']

function isSubsequence(needle: string, haystack: string): boolean {
  let pos = 0
  for (let i = 0; i < needle.length; i += 1) {
    const idx = haystack.indexOf(needle[i], pos)
    if (idx === -1) return false
    pos = idx + 1
  }
  return true
}

function fuzzyMatchOperator(input: string, opName: string, supName: string): boolean {
  const q = input.trim().toLowerCase()
  if (!q) return true
  const nameLow = opName.toLowerCase()
  const supLow = supName.toLowerCase()
  const combined = `${nameLow} ${supLow}`.trim()
  const tokens = q.split(/\s+/).filter(Boolean)
  return tokens.every(
    (tok) =>
      combined.includes(tok) ||
      isSubsequence(tok, nameLow) ||
      (supLow.length > 0 && isSubsequence(tok, supLow)) ||
      isSubsequence(tok, combined),
  )
}

interface CockpitToolbarProps {
  platformOptions?: string[]
  activePlatform: string
  onPlatformChange: (platform: string) => void
  granularity: CockpitGranularity
  onGranularityChange: (g: CockpitGranularity) => void
  dateOptions?: string[]
  selectedDate?: string
  latestDate?: string
  onDateChange: (date: string) => void
  operatorOptions?: { name: string; supervisor_name: string }[]
  selectedOperator: string
  onOperatorChange: (operator: string) => void
  hideOperator: boolean
  periodLabel?: string
  layout?: CockpitLayout
  isFetching?: boolean
  summaryLoading?: boolean
  summaryError?: boolean
}

export const CockpitToolbar: React.FC<CockpitToolbarProps> = ({
  platformOptions,
  activePlatform,
  onPlatformChange,
  granularity,
  onGranularityChange,
  dateOptions,
  selectedDate,
  latestDate,
  onDateChange,
  operatorOptions,
  selectedOperator,
  onOperatorChange,
  hideOperator,
  periodLabel,
  layout,
  isFetching,
  summaryLoading,
  summaryError,
}) => {
  // 契约 §2.3.1 固定展示 4 大平台胶囊，额外平台按顺序追加
  const platforms = Array.from(new Set([...DEFAULT_PLATFORMS, ...(platformOptions || [])]))
  const dates = useMemo(() => dateOptions || [], [dateOptions])
  const dateSet = useMemo(() => new Set(dates), [dates])
  const resolvedLatest = latestDate && dateSet.has(latestDate) ? latestDate : dates[0]
  const effectiveDate = selectedDate || resolvedLatest || undefined
  const isLatestDate = Boolean(effectiveDate && resolvedLatest && effectiveDate === resolvedLatest)
  const opOpts = operatorOptions || []

  const [calendarOpen, setCalendarOpen] = useState(false)
  const [panelDate, setPanelDate] = useState<Dayjs>()
  const [keyboardDate, setKeyboardDate] = useState('')
  const pickerValue = effectiveDate && dateSet.has(effectiveDate) ? dayjs(effectiveDate) : null
  const placeholder = summaryError ? '加载失败' : summaryLoading ? '加载中…' : ''
  const toggleCalendar = (open: boolean) => {
    setCalendarOpen(open)
    setKeyboardDate('')
    setPanelDate(undefined)
  }
  const chooseDay = (iso: string) => {
    toggleCalendar(false)
    if (dateSet.has(iso) && iso !== effectiveDate) onDateChange(iso)
  }

  // 只读输入框仍可用键盘选日期。按后端倒序列表移动，跨月时跳过缺数日，确认才发起查询。
  const handleDateKey = (event: React.KeyboardEvent<HTMLSpanElement>) => {
    if (!(event.target instanceof HTMLInputElement) || !dates.length) return
    const { key } = event
    if (key === 'Enter' || key === ' ') {
      event.preventDefault()
      event.stopPropagation()
      if (calendarOpen) chooseDay(keyboardDate || effectiveDate || '')
      else toggleCalendar(true)
      return
    }
    if (!['ArrowLeft', 'ArrowRight', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key)) return
    event.preventDefault()
    event.stopPropagation()
    const current = Math.max(0, dates.indexOf(keyboardDate || effectiveDate || ''))
    const step = key === 'ArrowLeft' || key === 'ArrowUp' ? 1 : -1
    const next = key === 'Home' ? dates.length - 1 : key === 'End' ? 0 : current + step
    const day = dates[Math.max(0, Math.min(dates.length - 1, next))]
    setCalendarOpen(true)
    setKeyboardDate(day)
    setPanelDate(dayjs(day))
  }

  return (
    <div className="wb-cockpit-toolbar" role="toolbar" aria-label="综合看板快捷筛选条">
      <div className="wb-cockpit-toolbar-left">
        {/* 平台胶囊（与全局 filters.platform 双向联动） */}
        <div className="wb-plat-pills" role="group" aria-label="平台筛选">
          <button
            type="button"
            className={`wb-plat-pill ${!activePlatform ? 'active' : ''}`.trim()}
            aria-pressed={!activePlatform}
            onClick={() => onPlatformChange('')}
          >
            全部
          </button>
          {platforms.map((plat) => {
            const active = activePlatform === plat
            return (
              <button
                key={plat}
                type="button"
                className={`wb-plat-pill ${active ? 'active' : ''}`.trim()}
                aria-pressed={active}
                onClick={() => onPlatformChange(active ? '' : plat)}
              >
                {plat}
              </button>
            )
          })}
        </div>

        <span className="wb-toolbar-divider" aria-hidden="true" />

        {/* 日 / 周分段切换 */}
        <Tooltip title="日：所选业务日；周：截至所选日的滚动 7 天">
          <Segmented
            size="small"
            value={granularity}
            onChange={(val) => onGranularityChange(val as CockpitGranularity)}
            options={[
              { value: 'day', label: '日' },
              { value: 'week', label: '周' },
            ]}
          />
        </Tooltip>

        {/* 业务日日历选择（仅启用 meta.date_options 中的有数日期，默认最新日） */}
        <span className="wb-date-picker-group" onKeyDownCapture={handleDateKey}>
          <DatePicker
            size="small"
            inputReadOnly
            disabled={!dates.length}
            open={calendarOpen && dates.length > 0}
            onOpenChange={toggleCalendar}
            allowClear={false}
            showNow={false}
            format="YYYY-MM-DD"
            placeholder={dates.length ? '选择业务日' : placeholder || '暂无业务日'}
            aria-label="选择业务日"
            aria-haspopup="dialog"
            aria-expanded={calendarOpen && dates.length > 0}
            className="wb-cockpit-datepicker"
            style={{ width: 136 }}
            value={pickerValue}
            minDate={dates.length ? dayjs(dates[dates.length - 1]) : undefined}
            maxDate={dates.length ? dayjs(dates[0]) : undefined}
            pickerValue={panelDate ?? pickerValue ?? undefined}
            onPickerValueChange={(d, info) => {
              if (info.source === 'panel') {
                setPanelDate(d)
                setKeyboardDate('')
              }
            }}
            disabledDate={(d) => !dateSet.has(d.format('YYYY-MM-DD'))}
            onChange={(d) => d && chooseDay(d.format('YYYY-MM-DD'))}
            cellRender={(current, info) => {
              if (info.type !== 'date' || typeof current === 'number' || typeof current === 'string') {
                return info.originNode
              }
              const iso = current.format('YYYY-MM-DD')
              if (iso === keyboardDate || iso === resolvedLatest) {
                return (
                  <div
                    className={`ant-picker-cell-inner${iso === resolvedLatest ? ' wb-cal-cell-latest' : ''}${iso === keyboardDate ? ' wb-cal-keyboard-day' : ''}`}
                    title={iso === resolvedLatest ? '最新业务日' : undefined}
                  >
                    {current.date()}
                    {iso === resolvedLatest && <span className="wb-cal-latest-dot" aria-hidden="true" />}
                  </div>
                )
              }
              return info.originNode
            }}
            renderExtraFooter={
              resolvedLatest
                ? () => (
                    <div className="wb-cal-footer" aria-live="polite">
                      {keyboardDate ? (
                        <span className="wb-cal-footer-hint">{keyboardDate} · 回车确认，Esc 取消</span>
                      ) : isLatestDate ? (
                        <span className="wb-cal-footer-hint">当前已选最新业务日 · 仅可选有数日期</span>
                      ) : (
                        <button
                          type="button"
                          className="wb-cal-footer-btn"
                          onClick={() => chooseDay(resolvedLatest)}
                        >
                          回到最新业务日（{resolvedLatest}）
                        </button>
                      )}
                    </div>
                  )
                : undefined
            }
          />
          <button
            type="button"
            className="wb-latest-date-tag"
            disabled={!resolvedLatest || isLatestDate}
            title={isLatestDate ? '当前已是最新业务日' : '回到最新业务日'}
            onClick={() => chooseDay(resolvedLatest)}
          >
            最新
          </button>
        </span>

        {/* 销售员模糊搜索下拉（页内状态，运营角色隐藏） */}
        {!hideOperator && (
          <Select
            size="small"
            allowClear
            showSearch
            className="wb-cockpit-operator-select"
            loading={summaryLoading}
            disabled={!opOpts.length && !selectedOperator}
            placeholder={opOpts.length ? '选择销售员' : placeholder || '暂无可选销售员'}
            aria-label="筛选销售员"
            value={selectedOperator || undefined}
            onChange={(val) => onOperatorChange(val || '')}
            style={{ width: 172 }}
            popupMatchSelectWidth={228}
            filterOption={(input, option) =>
              fuzzyMatchOperator(
                input,
                String(option?.opName ?? option?.value ?? ''),
                String(option?.supName ?? ''),
              )
            }
            optionRender={(option) => (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontWeight: 500, color: 'var(--wb-text)' }}>{option.data.opName}</span>
                {option.data.supName && (
                  <span style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{option.data.supName}</span>
                )}
              </div>
            )}
            options={opOpts.map((op) => ({
              value: op.name,
              label: op.name,
              opName: op.name,
              supName: op.supervisor_name || '',
            }))}
            notFoundContent={opOpts.length ? '未找到匹配的销售员' : placeholder || '暂无可选销售员'}
          />
        )}
      </div>

      <div className="wb-cockpit-toolbar-right wb-num">
        {periodLabel && (
          <span>
            统计期：<strong style={{ color: 'var(--wb-text)' }}>{periodLabel}</strong>
          </span>
        )}
        {layout?.focus_operator && (
          <Tag
            closable={!hideOperator}
            onClose={(e) => {
              e.preventDefault()
              onOperatorChange('')
            }}
            style={{
              margin: 0,
              background: 'var(--wb-primary-bg)',
              borderColor: 'var(--wb-primary-border)',
              color: 'var(--wb-primary)',
              fontWeight: 600,
              borderRadius: 99,
            }}
          >
            个人视图：{layout.focus_operator}
          </Tag>
        )}
        {!layout?.focus_operator && layout?.scope_label && (
          <span style={{ color: 'var(--wb-text-3)' }}>{layout.scope_label}</span>
        )}
        <span role="status" className="wb-toolbar-updating">{isFetching ? '更新中…' : ''}</span>
      </div>
    </div>
  )
}
