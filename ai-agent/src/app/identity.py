"""身份解析：企业微信回调验签身份 → 已核对生效的绑定学生（子女）。

v1.1 / WP4：
- 绑定表 parent_binding 落 Agent 自有库 agent_center；
- 仅返回 verified=1 且 status=active 的绑定（2C：pending_audit 不可查个人安排）；
- 严格按 tenant_id 隔离；未绑定 / 未审核 / 未启用 Agent 库时返回空列表，
  handler 只对公共课表作答，不泄露任何个人安排。
"""
from typing import Optional, Dict, Any, List

from . import binding
from .config import settings


BINDING_ACTIVE = binding.ACTIVE
BINDING_UNBOUND = binding.UNBOUND


def resolve(external_userid: str, tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """按外部联系人 ID 解析家长档案；未绑定返回 None。"""
    if not external_userid:
        return None
    children = resolve_children(external_userid, tenant_id=tenant_id)
    if not children:
        return None
    return {"parent_id": external_userid, "children": children}


def parent_id(parent: Optional[Dict[str, Any]]) -> Optional[str]:
    return parent["parent_id"] if parent else None


def resolve_children(
    external_userid: Optional[str],
    tenant_id: Optional[int] = None,
    unionid: Optional[str] = None,
    openid: Optional[str] = None,
) -> List[Dict[str, str]]:
    """返回已核对、生效中的子女列表：`[{student_id, name}]`；无绑定返回空列表。"""
    if not settings.agent_db_enabled:
        return []
    identity = {
        "external_userid": external_userid,
        "unionid": unionid,
        "openid": openid,
    }
    try:
        return [
            {"student_id": rec.student_id, "name": rec.student_name}
            for rec in binding.list_active_children(tenant_id, identity)
        ]
    except binding.BindingError:
        return []
