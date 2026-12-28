"""家长—学生绑定服务（2C 教务人工审核，Agent 自有库 agent_center）。

身份可信度来源：企业微信回调验签下发的 external_userid / unionid / openid；
学生归属核对：Java /api/v1/agent/verify/guardian（手机号 HMAC 索引），Agent 不持有 AES_KEY。

WP4 修订（P0-4 / P0-8 / 2C）：
- 删除公网可伪造 external_userid / admin=true 的绑定写接口（main.py 同步移除）；
- student_id 收敛为业务库 UUID（36 位）；
- guardian_phone 仅接受与 CryptoUtil 一致的 <hmac>:<aes> 复合格式，删除 phone_search_idx；
- 新绑定一律 verified=0、bind_source='pending_audit'，未审核不可查个人安排；
- 审核通过/改绑必须经 verify_guardian 核对，并写 binding_audit 留痕。
"""
import re
from typing import List, Optional, Dict, Any, Tuple

from . import db
from .adapter import java_query
from .config import settings
from .models import BindingRecord


ACTIVE = "active"
UNBOUND = "unbound"
PENDING = "pending_audit"
VERIFIED_BY_ADMIN = "admin_audit"
VERIFIED_BY_WECOM = "wecom_contact"  # 预留：企微手机号快速验证组件
UNVERIFIED = 0
VERIFIED = 1

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PHONE_RE = re.compile(r"1[3-9]\d{9}")


class BindingError(Exception):
    """绑定业务异常（参数非法、配置缺失、无记录等）。"""


class BindingConflict(BindingError):
    """学生已被其他微信身份生效绑定，需人工改绑。"""


def _require_enabled() -> None:
    if not settings.agent_db_enabled:
        raise BindingError("Agent 自有库未启用（agent_db_enabled=false），无法执行绑定操作")


def _require_tenant(tenant_id: Optional[int]) -> int:
    try:
        tid = int(tenant_id)
    except (TypeError, ValueError) as exc:
        raise BindingError("缺少有效 tenant_id") from exc
    if tid <= 0:
        raise BindingError("缺少有效 tenant_id")
    return tid


def _validate_student_id(student_id: str) -> str:
    sid = (student_id or "").strip()
    if not _UUID_RE.match(sid):
        raise BindingError("student_id 必须为业务库 UUID（36 位）")
    return sid


def _validate_phone_hmac(guardian_phone: Optional[str]) -> str:
    """仅接受 <hmac>:<aes> 复合密文；拒绝明文手机号。"""
    value = (guardian_phone or "").strip()
    if not value or ":" not in value:
        raise BindingError("监护人手机号须为 <hmac>:<aes> 复合密文")
    hmac_part, cipher_part = value.split(":", 1)
    if not hmac_part or not cipher_part or _PHONE_RE.search(value):
        raise BindingError("监护人手机号格式非法，禁止提交明文手机号")
    return value


def _identity_where(prefix: str, identity: Dict[str, Optional[str]]) -> Tuple[str, Dict[str, Any]]:
    """生成微信身份匹配条件（OR），仅拼接实际提供的字段；值全部走占位符。"""
    clauses: List[str] = []
    params: Dict[str, Any] = {}
    for key, column in (
        ("external_userid", "external_userid"),
        ("unionid", "wx_unionid"),
        ("openid", "wx_openid"),
    ):
        value = identity.get(key)
        if value:
            clauses.append(f"{prefix}.{column} = %({key})s")
            params[key] = value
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
        verified=int(row.get("verified", UNVERIFIED)),
        bind_source=row.get("bind_source") or PENDING,
        status=row.get("status") or ACTIVE,
    )


# ---------- 查询（严格带 tenant_id） ----------

def list_active_children(tenant_id: Optional[int], identity: Dict[str, Optional[str]]) -> List[BindingRecord]:
    """返回当前租户、当前微信身份已核对且生效中的绑定子女。"""
    if not settings.agent_db_enabled:
        return []
    tid = _require_tenant(tenant_id)
    identity_sql, params = _identity_where("b", identity)
    sql = f"""
        SELECT b.binding_id, b.tenant_id, b.external_userid, b.wx_openid, b.wx_unionid,
               b.student_id, b.student_name, b.guardian_phone,
               b.verified, b.bind_source, b.status
        FROM parent_binding b
        WHERE b.tenant_id = %(tenant_id)s AND b.status = %(status)s AND b.verified = %(verified)s
          AND ({identity_sql})
        ORDER BY b.created_at
    """
    params.update({"tenant_id": tid, "status": ACTIVE, "verified": VERIFIED})
    return [_record(r) for r in db.agent_query(sql, params)]


def pending_bindings(tenant_id: Optional[int]) -> List[BindingRecord]:
    """待教务审核的绑定申请（内部服务函数，管理端走 Java JWT 端点）。"""
    if not settings.agent_db_enabled:
        return []
    tid = _require_tenant(tenant_id)
    rows = db.agent_query(
        """
        SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid,
               student_id, student_name, guardian_phone, verified, bind_source, status
        FROM parent_binding
        WHERE tenant_id = %(tenant_id)s AND status = %(status)s AND verified = %(verified)s
        ORDER BY created_at
        """,
        {"tenant_id": tid, "status": ACTIVE, "verified": UNVERIFIED},
    )
    return [_record(r) for r in rows]


def bindings_for_student(tenant_id: Optional[int], student_id: str) -> List[BindingRecord]:
    tid = _require_tenant(tenant_id)
    sid = _validate_student_id(student_id)
    rows = db.agent_query(
        """
        SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid,
               student_id, student_name, guardian_phone, verified, bind_source, status
        FROM parent_binding
        WHERE tenant_id = %(tenant_id)s AND student_id = %(student_id)s
        ORDER BY created_at
        """,
        {"tenant_id": tid, "student_id": sid},
    )
    return [_record(r) for r in rows]


# ---------- 提交绑定（2C：一律 pending_audit） ----------

def submit_binding(
    tenant_id: Optional[int],
    identity: Dict[str, Optional[str]],
    student_id: str,
    guardian_phone_hmac: str,
    student_name: str = "",
) -> BindingRecord:
    """家长发起绑定申请；身份仅来自已验签回调，verified 恒为 0，等待教务审核。"""
    _require_enabled()
    tid = _require_tenant(tenant_id)
    sid = _validate_student_id(student_id)
    phone = _validate_phone_hmac(guardian_phone_hmac)
    identity_sql, params = _identity_where("b", identity)

    existing = db.agent_query(
        f"""
        SELECT b.binding_id, b.tenant_id, b.external_userid, b.wx_openid, b.wx_unionid,
               b.student_id, b.student_name, b.guardian_phone,
               b.verified, b.bind_source, b.status
        FROM parent_binding b
        WHERE b.tenant_id = %(tenant_id)s AND b.status = %(status)s
          AND ({identity_sql}) AND b.student_id = %(student_id)s
        """,
        {**params, "tenant_id": tid, "status": ACTIVE, "student_id": sid},
    )
    if existing:
        return _record(existing[0])

    for rec in bindings_for_student(tid, sid):
        if rec.status != ACTIVE:
            continue
        current = (rec.external_userid, rec.wx_unionid, rec.wx_openid)
        incoming = (identity.get("external_userid"), identity.get("unionid"), identity.get("openid"))
        if current != incoming:
            raise BindingConflict(
                f"学生 {student_name or sid} 已绑定其他微信身份，请教务老师核对后人工解绑或改绑"
            )

    binding_id = db.agent_execute(
        """
        INSERT INTO parent_binding
            (tenant_id, external_userid, wx_openid, wx_unionid, student_id, student_name,
             guardian_phone, verified, bind_source, status)
        VALUES
            (%(tenant_id)s, %(external_userid)s, %(openid)s, %(unionid)s, %(student_id)s,
             %(student_name)s, %(guardian_phone)s, %(verified)s, %(source)s, %(status)s)
        """,
        {
            "tenant_id": tid,
            "external_userid": identity.get("external_userid"),
            "openid": identity.get("openid"),
            "unionid": identity.get("unionid"),
            "student_id": sid,
            "student_name": student_name,
            "guardian_phone": phone,
            "verified": UNVERIFIED,
            "source": PENDING,
            "status": ACTIVE,
        },
    )
    _write_audit(tid, binding_id, sid, identity.get("external_userid"),
                 "submit", "wecom_callback", None, "家长提交绑定申请，待教务审核")
    return BindingRecord(
        binding_id=binding_id, tenant_id=str(tid),
        external_userid=identity.get("external_userid"),
        wx_openid=identity.get("openid"), wx_unionid=identity.get("unionid"),
        student_id=sid, student_name=student_name, guardian_phone=phone,
        verified=UNVERIFIED, bind_source=PENDING, status=ACTIVE,
    )


# ---------- 教务审核（内部服务；管理端须经 JWT 授权调用） ----------

def _write_audit(
    tenant_id: int,
    binding_id: Any,
    student_id: str,
    external_userid: Optional[str],
    action: str,
    reviewer: str,
    phone_match: Optional[bool],
    reason: str,
) -> None:
    db.agent_execute(
        """
        INSERT INTO binding_audit
            (tenant_id, binding_id, student_id, external_userid, action, reviewer, phone_match, reason)
        VALUES
            (%(tenant_id)s, %(binding_id)s, %(student_id)s, %(external_userid)s,
             %(action)s, %(reviewer)s, %(phone_match)s, %(reason)s)
        """,
        {
            "tenant_id": tenant_id,
            "binding_id": binding_id,
            "student_id": student_id,
            "external_userid": external_userid,
            "action": action,
            "reviewer": reviewer or "",
            "phone_match": None if phone_match is None else int(phone_match),
            "reason": reason or "",
        },
    )


def audit_binding(
    tenant_id: Optional[int],
    binding_id: int,
    action: str,
    reviewer: str,
    reason: str = "",
    student_id: Optional[str] = None,
) -> BindingRecord:
    """审核绑定：approve / reject / unbind / rebind。

    approve 与 rebind 必须先经 Java verify_guardian 核对手机号 HMAC；
    不匹配时自动转为驳回并写审计，绝不置 verified=1。
    """
    _require_enabled()
    tid = _require_tenant(tenant_id)
    if action not in ("approve", "reject", "rebind", "unbind"):
        raise BindingError("不支持的审核动作")
    rows = db.agent_query(
        """
        SELECT binding_id, tenant_id, external_userid, wx_openid, wx_unionid,
               student_id, student_name, guardian_phone, verified, bind_source, status
        FROM parent_binding
        WHERE binding_id = %(binding_id)s AND tenant_id = %(tenant_id)s
        """,
        {"binding_id": binding_id, "tenant_id": tid},
    )
    if not rows:
        raise BindingError("未找到该租户下的绑定记录")
    rec = _record(rows[0])
    target_student = _validate_student_id(student_id) if student_id else rec.student_id

    phone_match: Optional[bool] = None
    if action in ("approve", "rebind"):
        phone_hmac = (rec.guardian_phone or "").split(":", 1)[0]
        if not phone_hmac or not rec.guardian_phone:
            phone_match = False
        else:
            try:
                phone_match = java_query.verify_guardian(tid, target_student, phone_hmac=phone_hmac)
            except java_query.JavaQueryError as exc:
                raise BindingError("手机号归属核对服务不可用，已拒绝审核") from exc
        if not phone_match:
            action = "reject"
            reason = (reason + "；" if reason else "") + "手机号归属核对不通过，自动驳回"

    if action == "approve":
        db.agent_execute(
            """
            UPDATE parent_binding
               SET student_id = %(student_id)s, verified = %(verified)s,
                   bind_source = %(source)s, status = %(status)s
             WHERE binding_id = %(binding_id)s AND tenant_id = %(tenant_id)s
            """,
            {"student_id": target_student, "verified": VERIFIED,
             "source": VERIFIED_BY_ADMIN, "status": ACTIVE,
             "binding_id": binding_id, "tenant_id": tid},
        )
        rec.student_id = target_student
        rec.verified = VERIFIED
        rec.bind_source = VERIFIED_BY_ADMIN
    elif action in ("reject", "unbind"):
        db.agent_execute(
            """
            UPDATE parent_binding SET verified = %(verified)s, status = %(status)s
             WHERE binding_id = %(binding_id)s AND tenant_id = %(tenant_id)s
            """,
            {"verified": UNVERIFIED, "status": UNBOUND,
             "binding_id": binding_id, "tenant_id": tid},
        )
        rec.verified = UNVERIFIED
        rec.status = UNBOUND
    elif action == "rebind":
        # 与 Java auditBinding 对齐：排他解绑新旧学生下的其他已核对绑定，再置本条已核对
        for sid in dict.fromkeys([target_student, rec.student_id]):
            db.agent_execute(
                """
                UPDATE parent_binding SET verified = %(verified)s, status = %(unbound)s
                 WHERE tenant_id = %(tenant_id)s AND student_id = %(student_id)s
                   AND binding_id <> %(binding_id)s AND status = %(active)s
                """,
                {"verified": UNVERIFIED, "unbound": UNBOUND, "tenant_id": tid,
                 "student_id": sid, "binding_id": binding_id, "active": ACTIVE},
            )
        db.agent_execute(
            """
            UPDATE parent_binding
               SET student_id = %(student_id)s, verified = %(verified)s,
                   bind_source = %(source)s, status = %(status)s
             WHERE binding_id = %(binding_id)s AND tenant_id = %(tenant_id)s
            """,
            {"student_id": target_student, "verified": VERIFIED,
             "source": VERIFIED_BY_ADMIN, "status": ACTIVE,
             "binding_id": binding_id, "tenant_id": tid},
        )
        rec.student_id = target_student
        rec.verified = VERIFIED
        rec.bind_source = VERIFIED_BY_ADMIN

    _write_audit(tid, binding_id, rec.student_id, rec.external_userid,
                 action, reviewer, phone_match, reason)
    return rec
