import React from 'react'
import { CloseOutlined, LockOutlined } from '@ant-design/icons'
import { Tooltip } from 'antd'
import { useGlobalFilter } from '../../context/GlobalFilterContext'

export const SupervisorContextBanner: React.FC = () => {
  const { lockedSupervisor, supervisorLockedBySelf, clearSupervisor } = useGlobalFilter()

  if (!lockedSupervisor) return null

  return (
    <Tooltip
      title={
        supervisorLockedBySelf
          ? '业务主管账号默认锁定查看本团队数据'
          : '已锁定该主管上下文，切换至其他数据页面自动生效，点击右侧清除'
      }
    >
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 5,
          padding: '2px 9px',
          borderRadius: 99,
          background: 'var(--wb-primary-bg)',
          border: '1px solid var(--wb-primary-border)',
          color: 'var(--wb-primary)',
          fontSize: 12,
          fontWeight: 600,
          whiteSpace: 'nowrap',
          flexShrink: 0,
        }}
      >
        <LockOutlined style={{ fontSize: 11 }} />
        <span>主管：{lockedSupervisor}</span>
        {!supervisorLockedBySelf && (
          <button
            type="button"
            aria-label="清除主管上下文锁定"
            onClick={clearSupervisor}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: 'none',
              background: 'transparent',
              color: 'var(--wb-primary)',
              cursor: 'pointer',
              padding: 0,
              marginLeft: 2,
            }}
          >
            <CloseOutlined style={{ fontSize: 10 }} />
          </button>
        )}
      </span>
    </Tooltip>
  )
}
