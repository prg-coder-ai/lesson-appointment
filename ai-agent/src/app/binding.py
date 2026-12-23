"""绑定服务：家长—学生 1:N 绑定的写入 / 解绑 / 冲突改绑（Agent 自有库）。

身份可信度来源：企业微信回调签名校验（`external_userid / openid / unionid` 为平台下发，
经 `crypto.verify_signature` 校验），不另走短信验证码；学生归属由业务只读库手机号
（密文 + HMAC 索引）核对。绑定表 `parent_binding` 落在 Agent 自有库，不进业务排期库。

冲突口径：
- 同一微信身份 + 同一学生：重复绑定幂等返回已有记录；
- 一名学生已被**其他**微信身份生效绑定：判定冲突，需人工解绑/改绑，不静默覆盖；
- 同一微信身份绑定多名子女：1:N 允许，逐条新增绑定。
"""
from typing import List, Optional, Dict, Any, Tuple

from . import db
from .config import settings
from .models import BindingRecord


ACTIVE = "active"
UNBOUND = "unbound"
VERIFIED = 1

# 绑定来源
SRC_WECOM_CONTACT = "wecom_contact"  # 企业微信侧校验通过
SRC_ADMIN_IMPORT = "admin_import"    # 后台名册导入
SRC_ADMIN_MANUAL = "admin_manual"    # 教务人工绑定


class BindingError(Exception):
    """绑定业务异常（配置未启用、参数缺失、无记录等）。"""


class BindingConflict(BindingError):
    """身份/学生绑定冲突，需人工介入。"""


# ---------- 内部辅助 ----------

def _identity_tuple(identity: Dict[str, Optional[str]]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    return (
        identity.get("external_userid"),
        identity.get("unionid"),
        identity.get("openid"),
    )


def _identity_where(prefix: str, identity: Dict[str, Optional[str]]) -> Tuple[str, Dict[str, Any]]:
    """生成微信身份匹配条件（OR），仅拼接实际提供的字段；值全部走占位符。"""
    clauses: List[str] = []
    params: Dict[str, Any] = {}
    ext = identity.get("external_userid")
    union = identity.get("unionid")
    openid = identity.get("openid")
    if ext:
        clauses.append(f"{prefix}.external_userid = %(external_userid)s")
        params["external_userid"] = ext
    if union:
        clauses.append(f"{prefix}.wx_unionid = %(unionid)s")
        params["unionid"] = union
    if openid:
        clauses.append(f"{prefix}.wx_openid = %(openid)s")
        params["openid"] = openid
    if not clauses:
        raise BindingError("缺少有效的微信身份标识（external_userid / unionid / openid 至少其一）")
    return " OR ".join(clauses), params


def _record(row: Dict[str, Any]) -> BindingRecord:
    return BindingRecord(
        binding_id=row.get("binding_id"),
        tenant_id=str(row.get("tenant_id") or ""),
        external_userid=row.get("external_userid"),
        wx_openid=row.get("wx_openid"),
        wx_unionid=row.get("wx_unionid"),
        student_id=str(row["student_id"]),
        student_name=row.get("student_name") or "",
        guardian_phone=row.get("guardian_phone"),
        phone_search_idx=row.get("phone_search_idx"),
        verified=int(row.get("verified", VERIFIED)),
        bind_source=row.get("bind_source") or SRC_WECOM_CONTACT,
        status=row.get("status") or ACTIVE,
    )


def _require_enabled() -> None:
    if not settings.agent_db_enabled:
        raise BindingError("Agent 自有库未启用（agent_db_enabled=false），无法执行绑定写操作")


# ---------- 查询 ----------

def list_active_children(identity: Dict[str, Optional[str]]) -> List[BindingRecord]:
    """返回当前微信身份已验证、生效中的绑定子女列表。"""
    if not settings.agent_db_enabled:
        return []
    identity_sql, params = _identity_where("b", identity)
    sql = f"""
        SELECT b.binding_id, b.tenant_id, b.external_userid, b.wx_openid, b.wx_unionid,
               b.student_id, b.student_name, b.guardian_phone, b.phone_search_idx,
               b.verified, b.bind_source, b.status
        FROM parent_binding b
        WHERE b.status = %(status)s AND b.verified = %(verified)s
          AND ({identity_sql})
        ORDER BY b.created_at
    """
    params.update({"status": ACTIVE, "verified": VERIFIED})
    return [_record(r) for r in db.agent_query(sql, params)]


def bindings_for_student(student_id: str) -> List[BindingRecord]:
    """查看某学生的全部绑定（含已解绑），供人工台核对冲突。"""
    if not settings.agent_db_enabled:
        return []
    rows = db.agent_query(
        """
        SELECT b.binding_id, b.tenant_id, b.external_userid, b.wx_openid, b.wx_unionid,
               b.student_id, b.student_name, b.guardian_phone, b.phone_search_idx,
               b.verified, b.bind_source, b.status
        FROM parent_binding b
        WHERE b.student_id = %(student_id)s
        ORDER BY b.created_at
        """,
        {"student_id": student_id},
    )
    return [_record(r) for r in rows]


# ---------- 写入 / 解绑 / 改绑 ----------

def bind(
    identity: Dict[str, Optional[str]],
    student_id: str,
    student_name: str,
    phone: Optional[str] = None,
    phone_search_idx: Optional[str] = None,
    source: str = SRC_WECOM_CONTACT,
    tenant_id: str = "",
) -> BindingRecord:
    """建立绑定；幂等、冲突检测后写入 Agent 自有库。"""
    _require_enabled()
    if not student_id:
        raise BindingError("缺少学生标识 student_id")

    identity_sql, params = _identity_where("b", identity)

    # 1) 同一身份 + 同一学生：已有生效绑定则幂等返回
    existing = db.agent_query(
        f"""
        SELECT b.* FROM parent_binding b
        WHERE b.status = %(status)s AND ({identity_sql}) AND b.student_id = %(student_id)s
        """,
        {**params, "status": ACTIVE, "student_id": student_id},
    )
    if existing:
        return _record(existing[0])

    # 2) 冲突：该学生已被其他微信身份生效绑定
    for rec in bindings_for_student(student_id):
        if rec.status != ACTIVE:
            continue
        if _identity_tuple(identity) != (rec.external_userid, rec.wx_unionid, rec.wx_openid):
            raise BindingConflict(
                f"学生 {student_name or student_id} 已绑定其他微信身份，"
                "请教务老师核对后人工解绑或改绑"
            )

    # 3) 写入新绑定（企业微信侧校验通过，verified=1）
    binding_id = db.agent_execute(
        """
        INSERT INTO parent_binding
            (tenant_id, external_userid, wx_openid, wx_unionid, student_id, student_name,
             guardian_phone, phone_search_idx, verified, bind_source, status)
        VALUES
            (%(tenant_id)s, %(external_userid)s, %(openid)s, %(unionid)s, %(student_id)s,
             %(student_name)s, %(guardian_phone)s, %(phone_search_idx)s, %(verified)s,
             %(source)s, %(status)s)
        """,
        {
            "tenant_id": tenant_id,
            "external_userid": identity.get("external_userid"),
            "openid": identity.get("openid"),
            "unionid": identity.get("unionid"),
            "student_id": student_id,
            "student_name": student_name,
            "guardian_phone": phone,
            "phone_search_idx": phone_search_idx,
            "verified": VERIFIED,
            "source": source,
            "status": ACTIVE,
        },
    )
    return BindingRecord(
        binding_id=binding_id, tenant_id=tenant_id,
        external_userid=identity.get("external_userid"),
        wx_openid=identity.get("openid"), wx_unionid=identity.get("unionid"),
        student_id=student_id, student_name=student_name,
        guardian_phone=phone, phone_search_idx=phone_search_idx,
        verified=VERIFIED, bind_source=source, status=ACTIVE,
    )


def unbind(identity: Dict[str, Optional[str]], student_id: str, admin: bool = False) -> int:
    """解绑指定学生；`admin=True` 时跳过身份匹配（教务人工操作）。返回解绑条数。"""
    _require_enabled()
    if not student_id:
        raise BindingError("缺少学生标识 student_id")

    if admin:
        where = "b.student_id = %(student_id)s AND b.status = %(status)s"
        params: Dict[str, Any] = {"student_id": student_id, "status": ACTIVE}
    else:
        identity_sql, params = _identity_where("b", identity)
        where = f"b.student_id = %(student_id)s AND b.status = %(status)s AND ({identity_sql})"
        params.update({"student_id": student_id, "status": ACTIVE})

    affected = db.agent_execute(
        f"UPDATE parent_binding SET status = %(unbound)s WHERE {where}",
        {**params, "unbound": UNBOUND},
    )
    if not affected:
        raise BindingError("未找到可解绑的生效绑定")
    return affected


def admin_transfer_student(
    student_id: str,
    new_identity: Dict[str, Optional[str]],
    student_name: str = "",
    source: str = SRC_ADMIN_MANUAL,
    tenant_id: str = "",
) -> BindingRecord:
    """冲突改绑：人工把学生从旧微信身份改绑到新身份（先解绑旧绑定，再写新绑定）。"""
    _require_enabled()
    # 旧绑定全部置为已解绑（人工操作，不做身份匹配）
    for rec in bindings_for_student(student_id):
        if rec.status == ACTIVE:
            unbind(new_identity, student_id, admin=True)
            break
    return bind(new_identity, student_id, student_name, source=source, tenant_id=tenant_id)
