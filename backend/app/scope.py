from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import ShipmentDailyMetric, User
from .security import is_manager_or_admin


@dataclass(frozen=True)
class DataScope:
    level: str  # all | team | self
    tier_label: str
    label: str
    user_ids: set[int] | None  # None = 全事业部
    display_names: set[str] | None  # None = 全事业部
    visible_user_count: int
    subordinate_count: int

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "tier_label": self.tier_label,
            "label": self.label,
            "visible_user_count": self.visible_user_count,
            "subordinate_count": self.subordinate_count,
        }


def resolve_data_scope(db: Session, user: User, mine_only: bool = False) -> DataScope:
    """全站唯一极简 3 层数据权限裁决器（不做字段隐藏）：
    1. 管理层（经理 / HR / 管理员）-> all（全事业部完整数据）
    2. 主管 -> team（本人 + 名下递归下属完整数据）
    3. 运营 -> self（仅本人完整数据）
    """
    if mine_only:
        return DataScope(
            level="self",
            tier_label="仅本人",
            label=f"仅本人（{user.display_name}）",
            user_ids={user.id},
            display_names={user.display_name},
            visible_user_count=1,
            subordinate_count=0,
        )

    if is_manager_or_admin(user):
        total_active = db.scalar(select(func.count(User.id)).where(User.employment_status == "active")) or 0
        return DataScope(
            level="all",
            tier_label="管理层视角",
            label=f"全事业部（{total_active} 人）",
            user_ids=None,
            display_names=None,
            visible_user_count=int(total_active),
            subordinate_count=max(0, int(total_active) - 1),
        )

    if user.role == "supervisor":
        all_users = list(db.scalars(select(User)))
        children_by_sup: dict[int, list[User]] = {}
        for u in all_users:
            if u.supervisor_id is not None:
                children_by_sup.setdefault(u.supervisor_id, []).append(u)

        visited_ids: set[int] = {user.id}
        visited_names: set[str] = {user.display_name}
        frontier = [user.id]
        while frontier:
            cur = frontier.pop()
            for child in children_by_sup.get(cur, []):
                if child.id not in visited_ids:
                    visited_ids.add(child.id)
                    visited_names.add(child.display_name)
                    frontier.append(child.id)

        sub_cnt = sum(u.id != user.id and u.id in visited_ids and u.employment_status == "active" for u in all_users)
        return DataScope(
            level="team",
            tier_label="主管视角",
            label=f"本团队（本人 + {sub_cnt} 人）",
            user_ids=visited_ids,
            display_names=visited_names,
            visible_user_count=sub_cnt + 1,
            subordinate_count=sub_cnt,
        )

    return DataScope(
        level="self",
        tier_label="个人视角",
        label=f"仅本人（{user.display_name}）",
        user_ids={user.id},
        display_names={user.display_name},
        visible_user_count=1,
        subordinate_count=0,
    )


def allowed_shop_names(db: Session, scope: DataScope) -> set[str] | None:
    if scope.display_names is None:
        return None
    shops = list(
        db.scalars(
            select(ShipmentDailyMetric.shop_name)
            .where(ShipmentDailyMetric.operator_name.in_(scope.display_names))
            .distinct()
        )
    )
    return set(shops)
