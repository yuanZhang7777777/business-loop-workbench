import React, { useMemo, useState } from 'react'
import { CopyOutlined, KeyOutlined, LockOutlined, SafetyCertificateOutlined, UserOutlined } from '@ant-design/icons'
import { Alert, Button, Card, Divider, Form, Input, Space, Tag, Typography, message } from 'antd'
import { useAuth } from '../context/AuthContext'
import { insecureConnection } from '../api/auth'

const ROLE_META: Record<string, { label: string; color: string }> = {
  manager: { label: '事业部经理 · 全盘 + 管理设置', color: 'blue' },
  hr: { label: 'HRBP · 全盘 + 管理设置', color: 'purple' },
  supervisor: { label: '业务主管 · 本团队视角', color: 'cyan' },
  operator: { label: '一线运营 · 仅本人视角', color: 'default' },
}

export const LoginPage: React.FC = () => {
  const { login, devSwitch, devQuickLogin, demoDefaultPassword, backendOffline, devUsers } = useAuth()
  const [form] = Form.useForm()
  const [submitting, setSubmitting] = useState(false)

  const quickPick = useMemo(() => {
    const picked = []
    for (const role of ['manager', 'hr', 'supervisor', 'operator']) {
      const match = devUsers.find((u) => u.role === role)
      if (match) picked.push(match)
    }
    return picked
  }, [devUsers])

  const onFinish = async (values: { login_name: string; password: string }) => {
    setSubmitting(true)
    try {
      await login(values.login_name, values.password)
      message.success('登录成功')
    } catch (e: any) {
      message.error(e.message || '登录失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleQuick = async (uid: number) => {
    setSubmitting(true)
    try {
      await devSwitch(uid)
    } catch (e: any) {
      message.error(e.message || '切换失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleFillDemoPassword = () => {
    if (!demoDefaultPassword) return
    const currentName = form.getFieldValue('login_name')
    const sampleName = quickPick.find((u) => u.role === 'operator')?.login_name || quickPick[0]?.login_name || ''
    form.setFieldsValue({
      ...(currentName ? {} : sampleName ? { login_name: sampleName } : {}),
      password: demoDefaultPassword,
    })
    message.success(currentName ? '已填入本地演示默认密码' : `已填入示例账号（${sampleName}）与默认密码`)
  }

  const handleCopyDemoPassword = () => {
    if (!demoDefaultPassword) return
    navigator.clipboard?.writeText(demoDefaultPassword)
    message.success(`已复制默认密码：${demoDefaultPassword}`)
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--wb-rail)',
        padding: 20,
      }}
    >
      <Card style={{ width: 472, borderRadius: 10, border: '1px solid var(--wb-border)', boxShadow: 'var(--wb-shadow-float)' }}>
        <div style={{ textAlign: 'center', marginBottom: 20 }}>
          <div
            style={{
              width: 42,
              height: 42,
              borderRadius: 10,
              background: 'var(--wb-text)',
              color: '#fff',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 19,
              fontWeight: 700,
              marginBottom: 10,
            }}
          >
            经
          </div>
          <Typography.Title level={4} style={{ margin: 0 }}>
            经营闭环工作台 · 集团事业一部
          </Typography.Title>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {devQuickLogin
              ? 'v1.0 · 独立工作台账号登录（登录后可在右上角修改密码）'
              : '账号为本人中文姓名；初始密码为姓名拼音首字母小写 + 123456（如张三：zs123456），登录后可在右上角随时修改个人密码。'}
          </Typography.Text>
        </div>

        {backendOffline && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 14, fontSize: 12 }}
            message="本地后端服务未启动（127.0.0.1:18092）"
            description="请双击项目根目录的「双击启动工作台.bat」或先启动 FastAPI 后端，再刷新本页。"
          />
        )}

        <Form form={form} layout="vertical" onFinish={onFinish}>
          <Form.Item
            name="login_name"
            label={devQuickLogin ? '登录账号（员工姓名）' : '登录账号（本人中文姓名）'}
            rules={[{ required: true, message: '请输入登录账号' }]}
          >
            <Input
              prefix={<UserOutlined />}
              placeholder={
                devQuickLogin && quickPick.length > 0
                  ? `请输入在职员工姓名（如：${quickPick.map((u) => u.login_name).slice(0, 2).join('、')}）`
                  : '请输入本人中文姓名（如：张三）'
              }
              size="large"
            />
          </Form.Item>
          <Form.Item name="password" label="登录密码" rules={[{ required: true, message: '请输入登录密码' }]}>
            <Input.Password
              prefix={<LockOutlined />}
              placeholder={
                devQuickLogin && demoDefaultPassword
                  ? `请输入密码（本地演示默认：${demoDefaultPassword}）`
                  : '首登：拼音首字母小写+123456（如 zs123456）'
              }
              size="large"
            />
          </Form.Item>
          {!devQuickLogin && insecureConnection && (
            <div style={{ color: 'var(--wb-warning-fg)', textAlign: 'center', marginBottom: 12 }}>
              当前连接未加密，请勿使用其他系统的密码。
            </div>
          )}
          <Button type="primary" htmlType="submit" block size="large" loading={submitting} disabled={backendOffline}>
            登 录
          </Button>
          <div style={{ marginTop: 8, textAlign: 'center', fontSize: 11, color: 'var(--wb-text-3)' }}>
            忘记密码或账号锁定？请联系管理员在「管理设置」中一键重置并解锁
          </div>
        </Form>

        {devQuickLogin && (demoDefaultPassword || quickPick.length > 0) && (
          <>
            <Divider style={{ fontSize: 12, color: 'var(--wb-text-3)', margin: '16px 0 12px' }}>本地演示体验 · 账号与角色切换</Divider>

            {demoDefaultPassword && (
              <div
                style={{
                  marginBottom: 12,
                  padding: '10px 12px',
                  borderRadius: 'var(--wb-radius)',
                  background: 'var(--wb-primary-bg)',
                  border: '1px solid var(--wb-primary-border)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <div style={{ fontSize: 12, color: 'var(--wb-text)' }}>
                    <KeyOutlined style={{ color: 'var(--wb-primary)', marginRight: 6 }} />
                    本地演示默认密码：
                    <Typography.Text code style={{ fontSize: 13, fontWeight: 700, marginLeft: 2 }}>
                      {demoDefaultPassword}
                    </Typography.Text>
                  </div>
                  <Space size={4}>
                    <Button size="small" type="link" style={{ padding: '0 4px', fontSize: 12 }} onClick={handleFillDemoPassword}>
                      一键填入
                    </Button>
                    <Button
                      size="small"
                      type="text"
                      icon={<CopyOutlined />}
                      style={{ padding: '0 4px', fontSize: 12 }}
                      onClick={handleCopyDemoPassword}
                    >
                      复制
                    </Button>
                  </Space>
                </div>
                <div style={{ marginTop: 4, fontSize: 11, color: 'var(--wb-text-2)' }}>
                  可输入任意 51 名在职同事姓名 + 默认密码登录，或直接点下方快捷切换视角；正式部署关闭开发开关后此区块自动隐藏。
                </div>
              </div>
            )}

            {quickPick.length > 0 && (
              <Space direction="vertical" style={{ width: '100%' }} size={8}>
                {quickPick.map((u) => {
                  const meta = ROLE_META[u.role] || { label: u.role, color: 'default' }
                  return (
                    <Button
                      key={u.id}
                      block
                      onClick={() => handleQuick(u.id)}
                      loading={submitting}
                      style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', height: 38 }}
                    >
                      <span style={{ fontWeight: 600 }}>{u.display_name}</span>
                      <Tag color={meta.color} style={{ margin: 0 }}>
                        {meta.label}
                      </Tag>
                    </Button>
                  )
                })}
              </Space>
            )}

            <div style={{ marginTop: 12, textAlign: 'center', fontSize: 11, color: 'var(--wb-text-3)' }}>
              <SafetyCertificateOutlined style={{ color: 'var(--wb-success-fill)', marginRight: 4 }} />
              本地开发试运行模式：派单与审批提醒仅记队列，不外发真实同事
            </div>
          </>
        )}
      </Card>
    </div>
  )
}
