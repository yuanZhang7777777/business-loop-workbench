import React from 'react'
import { Button, Modal, Space, Tag } from 'antd'

interface RoleGuideModalProps {
  open: boolean
  role: string
  onClose: () => void
}

const GUIDE_CONTENT: Record<string, { subtitle: string; steps: { num: string; title: string; desc: string }[] }> = {
  operator: {
    subtitle: '每天只需 3 分钟：先看清自己的店铺和异常，再把整改闭环',
    steps: [
      {
        num: '第 1 步',
        title: '看全量经营看板（只看自己名下数据）',
        desc: '首屏 6 张卡扫一眼营收、死库前/上线双毛利、广告与退款率、正常品亏损和本月清仓进度；切到「店铺与刊登」「亏损订单归因」可直接把本人异常加入待办。',
      },
      {
        num: '第 2 步',
        title: '点开右侧「待办浮窗」逐条处理',
        desc: '点击浮窗里任意待办，左侧看板自动定位到对应店铺、SKU 或亏损订单；调完价、降完广告或清仓后点「提交验收」写明动作，再点「下一条」顺畅过完。',
      },
      {
        num: '第 3 步',
        title: '次日看效果回验，改没改好一目了然',
        desc: '次日 Hermes 数据回流后，在「整改流转与待办」里可直接对比建单基线与最新指标，不用再翻群记录或手工做复盘表。',
      },
    ],
  },
  supervisor: {
    subtitle: '团队全盘风险一眼见底，派单、验收、看成效一条线跑通',
    steps: [
      {
        num: '第 1 步',
        title: '看「经营总览与风险雷达」抓 >2pp 异常',
        desc: '系统自动对比昨日与前 3 日均值，抓出本团队毛利下滑、广告或退款飙升超 2 个点的风险项；点「发起整改」一键派给对应运营并冻结建单基线。',
      },
      {
        num: '第 2 步',
        title: '按「店铺刊登 / 货盘 / 清仓 / 亏损」巡检派单',
        desc: '可勾选亏损店、周刊登不达标店、7 天零单空转店或清仓滞后人员批量发起流转；也支持在流转中心直接粘贴表格批量拆单。',
      },
      {
        num: '第 3 步',
        title: '在右侧浮窗「我要验 / 待批延期」就地闭环',
        desc: '浮窗直接显示运营提交的处理说明与建单基线，支持一键验收或写原因退回；在「延期审批与效果复盘」随时看本组闭环率与改后改善率。',
      },
    ],
  },
  manager: {
    subtitle: '全盘 4 平台体征与主管表现一屏总览，用闭环改善率管结果',
    steps: [
      {
        num: '第 1 步',
        title: '全量看板默认看全盘，按「主管 / 部门」随时下钻',
        desc: '涵盖 4 平台营收、死库前/上线双毛利、五大费率 >2pp 异动雷达、店铺刊登与 7 天利用率、5.5 万 SKU 货盘与 12.2 计提名单（4,229）去化趋势。',
      },
      {
        num: '第 2 步',
        title: '风险项一键派单 + 看「改后真数效果复盘」',
        desc: '所有风险异动、亏损单、清仓督办统一进「整改流转与待办」，不仅看各团队闭环率与超期率，更看整改次日指标有没有真正转正改善。',
      },
      {
        num: '第 3 步',
        title: '右上角「后台治理」管组织账号与 Hermes 数仓哨兵',
        desc: '支持 51 人调主管、一键重置密码解锁、离职交接、无主店铺认领，以及实时查看 Hermes 12 条日更链路是否全部到位。',
      },
    ],
  },
}

export const RoleGuideModal: React.FC<RoleGuideModalProps> = ({ open, role, onClose }) => {
  const key = role === 'operator' ? 'operator' : role === 'supervisor' ? 'supervisor' : 'manager'
  const cfg = GUIDE_CONTENT[key]

  return (
    <Modal
      title="经营闭环工作台 · 3 步上手"
      open={open}
      onCancel={onClose}
      width={560}
      footer={[
        <Button key="ok" type="primary" onClick={onClose}>
          知道了，开始使用
        </Button>,
      ]}
    >
      <div style={{ fontSize: 12, color: 'var(--wb-text-3)', marginBottom: 14 }}>{cfg.subtitle}</div>
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        {cfg.steps.map((s) => (
          <div
            key={s.num}
            style={{
              padding: '10px 12px',
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius-lg)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
              <Tag
                style={{
                  margin: 0,
                  fontWeight: 600,
                  background: 'var(--wb-primary-bg)',
                  borderColor: 'var(--wb-primary-border)',
                  color: 'var(--wb-primary)',
                }}
              >
                {s.num}
              </Tag>
              <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>{s.title}</strong>
            </div>
            <div style={{ fontSize: 12, color: 'var(--wb-text-2)', lineHeight: 1.55 }}>{s.desc}</div>
          </div>
        ))}
      </Space>
    </Modal>
  )
}
