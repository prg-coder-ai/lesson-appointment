"""身份解析：微信/企业微信联系人 → 已绑定的学生（子女）。

绑定模型（1:N，见《方案设计》5.1.2）：
- 绑定表 `parent_binding` 落在 **Agent 自有库**（与业务排期库物理隔离）；
- 微信身份匹配：`wx_unionid` → `external_userid` → `wx_openid`，仅取已验证、生效绑定；
- `agent_db_enabled=true` 时经 `binding` 服务查 Agent 库，否则回退内存演示映射；
- 未绑定 / 未验证：只可查询公共课表，不返回任何个人安排。

说明：现网 `wx_userid` 是「微信 → 系统账号」的 1:1 绑定；家长—子女是 1:N 关系，
不复用 `wx_userid`，由独立绑定表承载（DDL 见 `sql/agent_schema.sql`）。
"""
from typing import Optional, Dict, Any, List

from . import binding
from .config import settings


# ---------- 演示绑定（兜底；agent_db_enabled=false 时使用） ----------

# external_userid → 家长档案（含子女列表）
PARENTS: Dict[str, Dict[str, Any]] = {
    "wu_001": {"parent_id": "p001", "children": [
        {"student_id": "s001", "name": "小明"},
    ]},
    "wu_002": {"parent_id": "p002", "children": [
        {"student_id": "s002", "name": "小红"},
    ]},
}

# 绑定状态
BINDING_ACTIVE = binding.ACTIVE
BINDING_UNBOUND = binding.UNBOUND


def resolve(external_userid: str) -> Optional[Dict[str, Any]]:
    """按外部联系人 ID 解析家长档案；未绑定返回 None。

    保留原返回结构：{parent_id, children:[{student_id, name}]}，供上层兼容。
    """
    if not external_userid:
        return None
    children = resolve_children(external_userid)
    if not children:
        return None
    return {"parent_id": external_userid, "children": children}


def parent_id(parent: Optional[Dict[str, Any]]) -> Optional[str]:
    """取家长 ID。"""
    return parent["parent_id"] if parent else None


def resolve_children(
    external_userid: Optional[str],
    unionid: Optional[str] = None,
    openid: Optional[str] = None,
) -> List[Dict[str, str]]:
    """返回已验证、生效中的子女列表：`[{student_id, name}]`；无绑定返回空列表。

    参数：
    - external_userid：企业微信外部联系人 ID；
    - unionid：开放平台跨端统一身份（优先匹配，可空）；
    - openid：公众号/小程序 openid（可空）。
    """
    identity = {
        "external_userid": external_userid,
        "unionid": unionid,
        "openid": openid,
    }
    if settings.agent_db_enabled:
        return [
            {"student_id": rec.student_id, "name": rec.student_name}
            for rec in binding.list_active_children(identity)
        ]
    return _demo_children(external_userid)


# ---------- 演示兜底 ----------

def _demo_children(external_userid: Optional[str]) -> List[Dict[str, str]]:
    if not external_userid:
        return []
    parent = PARENTS.get(external_userid)
    if not parent:
        return []
    return [
        {"student_id": c["student_id"], "name": c["name"]}
        for c in parent["children"]
    ]
