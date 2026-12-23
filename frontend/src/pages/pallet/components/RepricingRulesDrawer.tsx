import React from 'react'
import { Drawer, Tag } from 'antd'
import { useRepricingRules } from '../../../api/hooks/usePallet'
import { EmptyState, ErrorState, PageSkeleton } from '../../../components/shared'

export interface RepricingRulesDrawerProps {
  open: boolean
  onClose: () => void
}

export const RepricingRulesDrawer: React.FC<RepricingRulesDrawerProps> = ({ open, onClose }) => {
  const { data, isLoading, isError, error, refetch } = useRepricingRules(open)

  return (
    <Drawer
      title="定位、自动调价与月度计提规则速查"
      placement="right"
      width={560}
      open={open}
      onClose={onClose}
      extra={
        data?.updated_at ? (
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
            规则更新：{data.updated_at}
          </span>
        ) : null
      }
    >
      {isLoading ? (
        <PageSkeleton variant="table" />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => refetch()} title="规则速查加载失败" />
      ) : !data || !data.sections?.length ? (
        <EmptyState title="暂无规则说明目录" hint="请稍后重试或联系管理员检查规则配置。" />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {data.sections.map((sec) => (
            <div
              key={sec.key}
              className="wb-surface-card"
              style={{ padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 8 }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 6,
                }}
              >
                <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
                  {sec.title}
                </span>
                <Tag style={{ margin: 0, fontSize: 11 }} className="wb-num">
                  生效日 {sec.effective_date || '—'}
                </Tag>
              </div>
              <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>
                规则来源：{sec.source || '—'}
              </div>

              <div
                style={{
                  borderTop: '1px solid var(--wb-divider)',
                  paddingTop: 8,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                {(sec.items || []).map((it, idx) => (
                  <div
                    key={`${sec.key}-${idx}`}
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'minmax(120px, 160px) 1fr',
                      gap: 10,
                      fontSize: 12,
                      padding: '4px 6px',
                      borderRadius: 'var(--wb-radius-sm)',
                      background: idx % 2 === 0 ? 'var(--wb-surface-subtle)' : 'transparent',
                    }}
                  >
                    <span style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{it.label}</span>
                    <div style={{ color: 'var(--wb-text-2)', lineHeight: 1.55 }}>
                      <span className="wb-num" style={{ color: 'var(--wb-text)' }}>
                        {it.value}
                      </span>
                      {it.note && <div style={{ fontSize: 11, marginTop: 2 }}>{it.note}</div>}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </Drawer>
  )
}
