import { useState } from 'react'
import type { ColumnsType } from 'antd/es/table'
import type { SortOrder } from 'antd/es/table/interface'

const collator = new Intl.Collator('zh-CN', { numeric: true })

// Ant Design 会反转降序比较结果，空值提前补偿，确保两种方向都置底。
function missing(a: unknown, b: unknown, order?: SortOrder) {
  const empty = (v: unknown) => v == null || v === '' || Number.isNaN(v)
  return empty(a) || empty(b) ? (Number(empty(a)) - Number(empty(b))) * (order === 'descend' ? -1 : 1) : null
}

export function compareNullableNumber(a?: number | null, b?: number | null, order?: SortOrder) {
  return missing(a, b, order) ?? (Number(a) - Number(b))
}

export function compareNullableText(a?: string | null, b?: string | null, order?: SortOrder) {
  return missing(a, b, order) ?? collator.compare(String(a), String(b))
}

export function compareNullableDate(a?: string | null, b?: string | null, order?: SortOrder) {
  return compareNullableNumber(Date.parse(a ?? ''), Date.parse(b ?? ''), order)
}

export function byNumber<T>(pick: (row: T) => number | null | undefined) {
  return (a: T, b: T, order?: SortOrder) => compareNullableNumber(pick(a), pick(b), order)
}

export function byText<T>(pick: (row: T) => string | null | undefined) {
  return (a: T, b: T, order?: SortOrder) => compareNullableText(pick(a), pick(b), order)
}

export function byDate<T>(pick: (row: T) => string | null | undefined) {
  return (a: T, b: T, order?: SortOrder) => compareNullableDate(pick(a), pick(b), order)
}

export type SortDirection = 'asc' | 'desc'
export interface SortParams { sort_by?: string; sort_dir?: SortDirection }

export function useServerSort(defaultField = '', defaultDirection: SortDirection = 'asc') {
  const [sort, setSort] = useState({ field: defaultField, direction: defaultDirection })
  const params: SortParams = sort.field ? { sort_by: sort.field, sort_dir: sort.direction } : {}
  const choose = (field = defaultField, direction = defaultDirection) => setSort({ field, direction })

  function column(field: string) {
    const sortOrder: SortOrder = sort.field !== field ? null : sort.direction === 'asc' ? 'ascend' : 'descend'
    const sortDirections: SortOrder[] = ['ascend', 'descend', 'ascend']
    return { key: field, sorter: true, sortOrder, sortDirections }
  }

  function columns<T>(cols: ColumnsType<T>, exclude: string[] = []): ColumnsType<T> {
    return cols.map(col => {
      const key = col.key ?? ('dataIndex' in col ? col.dataIndex : undefined)
      return typeof key === 'string' && !exclude.includes(key) ? { ...col, ...column(key) } : col
    })
  }

  function onChange(resetPage?: () => void) {
    type Sorter = { columnKey?: React.Key; order?: SortOrder }
    return (_page: unknown, _filters: unknown, sorter: Sorter | Sorter[], extra: { action: string }) => {
      if (extra.action !== 'sort' || Array.isArray(sorter)) return
      if (sorter.columnKey && sorter.order) choose(String(sorter.columnKey), sorter.order === 'ascend' ? 'asc' : 'desc')
      else choose()
      resetPage?.()
    }
  }
  return { ...sort, params, choose, column, columns, onChange }
}
