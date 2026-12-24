import React, { useEffect, useState } from 'react'
import { Alert, Form, Input, InputNumber, Modal, Select, Space, Tag, message } from 'antd'
import { apiFetch } from '../../api/client'
import { useAuth } from '../../context/AuthContext'
import type { DispatchDraft, PageKey } from '../../types/navigation'

interface AssigneeOption {
  id: number
  display_name: string
  role: string
  supervisor_name?: string
}

export interface DispatchModalProps {
  open: boolean
  targets: DispatchDraft[]
  sourceTab: PageKey
  onClose: () => void
  onDone: (itemIds: number[]) => void
}

export const DispatchModal: React.FC<DispatchModalProps> = ({
  open,
  targets,
  sourceTab,
  onClose,
  onDone,
}) => {
  const { user } = useAuth()
  const [form] = Form.useForm()
  const [submitting, setSubmitting] = useState(false)
  const [assignees, setAssignees] = useState<AssigneeOption[]>([])
  const [overrideAssignee, setOverrideAssignee] = useState<string>('')

  const isSingle = targets.length === 1
  const canPickOther = Boolean(user && user.role !== 'operator')

  useEffect(() => {
    if (!open) return
    form.setFieldsValue({
      deadline_days: 1,
      extra_note: '',
      assignee_name: isSingle ? targets[0]?.assignee_name || '' : '',
    })
    setOverrideAssignee('')

    if (canPickOther) {
      apiFetch<{ items: AssigneeOption[] }>('/api/tasks/assignees')
        .then((res) => setAssignees(res.items || []))
        .catch(() => setAssignees([]))
    }
  }, [open, targets, isSingle, canPickOther, form])

  const handleSubmit = async () => {
    const vals = await form.validateFields()
    const extraNote = (vals.extra_note || '').trim()
    const singleAssignee = isSingle && vals.assignee_name ? String(vals.assignee_name).trim() : ''

    const payloadTargets = targets.map((t) => {
      const mergedNote = [t.note, extraNote].filter(Boolean).join('；')
      const resolvedAssignee = isSingle
        ? singleAssignee || t.assignee_name
        : overrideAssignee || t.assignee_name
      return {
        assignee_name: resolvedAssignee,
        title: t.title,
        source_category: t.source_category,
        shop_name: t.shop_name || '',
        sku: t.sku || '',
        country: t.country || '',
        platform: t.platform || '',
        note: mergedNote,
        baseline_metric_label: t.baseline_metric_label || '',
        baseline_metric_value: t.baseline_metric_value || '',
        sku_record_id: t.sku_record_id ?? null,
        loss_order_id: t.loss_order_id ?? null,
        ref_key: t.ref_key || '',
        data_page: t.data_page || sourceTab,
        highlight_key: t.highlight_key || '',
        extra: t.sku_record_id != null || t.loss_order_id != null
          ? { ...t.extra, record_owner: t.extra?.record_owner ?? t.assignee_name, record_reassigned: resolvedAssignee !== t.assignee_name }
          : t.extra,
      }
    })

    setSubmitting(true)
    try {
      const res = await apiFetch<{
        created_count: number
        item_ids?: number[]
        created_ids?: number[]
        skipped_duplicates: string[]
      }>('/api/dashboard/dispatch', {
        method: 'POST',
        body: {
          source_tab: sourceTab,
          deadline_days: vals.deadline_days ?? 1,
          targets: payloadTargets,
        },
      })
      if (res.created_count > 0) {
        const skipNote = res.skipped_duplicates?.length
          ? `（自动跳过 ${res.skipped_duplicates.length} 条已在流转项）`
          : ''
        message.success(`已发起 ${res.created_count} 条整改待办${skipNote}`)
      } else if (res.skipped_duplicates?.length) {
        message.info(`所选 ${res.skipped_duplicates.length} 条均已在整改流转中，未重复派发`)
      }
      onDone(res.item_ids || res.created_ids || [])
      onClose()
    } catch (e: any) {
      message.error(e?.message || '发起整改待办失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={isSingle ? '发起整改待办' : `批量发起整改待办（共 ${targets.length} 条）`}
      open={open}
      onCancel={onClose}
      onOk={handleSubmit}
      okText="确认派发"
      cancelText="取消"
      confirmLoading={submitting}
      width={560}
      destroyOnClose
    >
      <div style={{ marginBottom: 12 }}>
        <div
          style={{
            maxHeight: 160,
            overflowY: 'auto',
            border: '1px solid var(--wb-border)',
            borderRadius: 'var(--wb-radius)',
            padding: '8px 10px',
            background: 'var(--wb-surface-subtle)',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
          }}
        >
          {targets.slice(0, 12).map((t, idx) => (
            <div
              key={`${t.ref_key || t.title}-${idx}`}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 8,
                fontSize: 12,
              }}
            >
              <span style={{ color: 'var(--wb-text)', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {t.title}
              </span>
              <Space size={4} style={{ flexShrink: 0 }}>
                {t.baseline_metric_value && (
                  <Tag style={{ margin: 0, fontSize: 11 }}>{t.baseline_metric_value}</Tag>
                )}
                <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>
                  {overrideAssignee || t.assignee_name || '待指定'}
                </Tag>
              </Space>
            </div>
          ))}
          {targets.length > 12 && (
            <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>
              … 其余 {targets.length - 12} 条将一并提交
            </div>
          )}
        </div>
      </div>

      {!canPickOther && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="当前为一线运营身份，提交后将加入你的「我的待办」清单。"
        />
      )}

      <Form form={form} layout="vertical" size="small">
        {isSingle && canPickOther && (
          <Form.Item
            name="assignee_name"
            label="指派责任人"
            rules={[{ required: true, message: '请选择或输入责任人姓名' }]}
          >
            <Select
              showSearch
              placeholder="选择在职责任人"
              optionFilterProp="label"
              options={assignees.map((a) => ({
                value: a.display_name,
                label: `${a.display_name}${a.supervisor_name ? `（主管：${a.supervisor_name}）` : ''}`,
              }))}
            />
          </Form.Item>
        )}

        {!isSingle && canPickOther && (
          <Form.Item label="统一改派责任人（留空则按每行默认责任人派发）">
            <Select
              allowClear
              showSearch
              placeholder="默认沿用各行对应责任人"
              value={overrideAssignee || undefined}
              onChange={(v) => setOverrideAssignee(v || '')}
              optionFilterProp="label"
              options={assignees.map((a) => ({
                value: a.display_name,
                label: `${a.display_name}${a.supervisor_name ? `（主管：${a.supervisor_name}）` : ''}`,
              }))}
            />
          </Form.Item>
        )}

        <Form.Item
          name="deadline_days"
          label="要求完成时限（北京时间目标日 23:59 截止）"
          rules={[{ required: true, type: 'integer', min: 1, max: 14, message: '请输入 1–14 的整数天数' }]}
        >
          <InputNumber min={1} max={14} addonAfter="天内" style={{ width: 160 }} />
        </Form.Item>

        <Form.Item name="extra_note" label="补充整改说明（可选）">
          <Input.TextArea rows={2} maxLength={300} placeholder="例如：请优先处理高亏单或退出活动后重试调价" />
        </Form.Item>
      </Form>
    </Modal>
  )
}
