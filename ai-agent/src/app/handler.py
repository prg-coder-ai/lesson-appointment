"""会话编排：租户与身份解析 → NLU → 只读问答 API → 回复模板 → 转人工。

事实口径：
- 教师/课程/时间只来自 Java 只读问答 API 与动态词典；API 不可用或词典降级时转人工；
- 两轮澄清仍未收敛自动转人工；
- 未核对绑定的身份只可查公共课表，不返回个人安排；
- 无法回答、调课/请假/报名、投诉一律生成 handoff_ticket 提醒人工接入。
"""
from typing import List, Dict, Any, Optional

from . import identity, nlu, tools
from .adapter import java_query
from .core import session
from .models import Reply, ScheduleRow


def _fmt_time(start: str, end: str) -> str:
    s = (start or "").replace("T", " ")
    e = (end or "").replace("T", " ")
    return f"{s[5:16]}–{e[11:16]}"


def _format_schedule(title: str, rows: List[ScheduleRow]) -> Reply:
    if not rows:
        return Reply(
            text="暂未查询到相关安排，可能是该时段课表尚未公布；您也可以回复「转人工」由老师确认。",
            handoff=True,
        )
    lines = [f"已为您查询到{title}的安排："]
    for r in rows:
        note = f"（{r.note}）" if r.note else ""
        room = f"　{r.room_name}" if r.room_name else ""
        lines.append(
            f"· {_fmt_time(r.start_time, r.end_time)}　{r.course_name}"
            f"{room}　{r.teacher_name}{note}"
        )
    return Reply(text="\n".join(lines), rows=rows)


def _format_my(grouped: List[Dict[str, Any]]) -> Reply:
    if not grouped or not any(g.get("rows") for g in grouped):
        return Reply(
            text="暂未查询到您名下孩子的课程安排；如需核实，回复「转人工」由教务老师确认。",
            handoff=True,
        )
    blocks: List[str] = []
    all_rows: List[ScheduleRow] = []
    for group in grouped:
        lines = [f"孩子（{group['child_name']}）："]
        for r in group["rows"]:
            room = f"　{r.room_name}" if r.room_name else ""
            lines.append(f"· {_fmt_time(r.start_time, r.end_time)}　{r.course_name}{room}　{r.teacher_name}")
            all_rows.append(r)
        blocks.append("\n".join(lines))
    return Reply(text="\n\n".join(blocks), rows=all_rows)


def _handoff(
    tenant_id: int,
    external_userid: str,
    reason: str,
    context: Dict[str, Any],
) -> Reply:
    """生成转人工工单；Agent 库未就绪时不编造工单号，仍标记 handoff。"""
    try:
        ticket_id = tools.create_ticket(tenant_id, context.get("intent") or "unknown",
                                        reason, context, external_userid=external_userid)
    except RuntimeError:
        return Reply(text=f"好的，{reason}已转人工，教务老师会尽快联系您。",
                     handoff=True, handoff_reason=reason)
    return Reply(
        text=f"好的，{reason}已为您登记（工单编号：{ticket_id}），"
             "教务老师会在工作时间内联系您，请留意消息。",
        handoff=True,
        ticket_id=ticket_id,
        handoff_reason=reason,
    )


def handle(
    external_userid: str,
    text: str,
    tenant_id: Optional[int] = None,
    channel: str = "wecom_group",
    msg_id: str = "",
    unionid: Optional[str] = None,
    openid: Optional[str] = None,
    student_id: Optional[str] = None,
    guardian_phone: Optional[str] = None,
) -> Reply:
    """处理一条家长消息，返回组装好的回复。"""
    try:
        tid = java_query.resolve_tenant_id(tenant_id)
    except java_query.JavaQueryError:
        return Reply(text="抱歉，服务尚未完成租户配置，已为您转人工跟进。", handoff=True)

    try:
        result = nlu.classify(text, tid)
    except java_query.JavaQueryError:
        return _handoff(tid, external_userid, "查询服务暂不可用", {"intent": "degraded"})

    # 1. 重名歧义：列候选让家长选择；两轮未收敛转人工
    if result.intent == nlu.TEACHER_SCHEDULE and len(result.candidates) > 1:
        state = session.bump_clarify(tid, external_userid or "", result.candidates)
        if session.should_handoff(state):
            session.clear(tid, external_userid or "")
            return _handoff(tid, external_userid, "多次澄清未确认老师",
                            {"intent": result.intent, "clarify_count": state["clarify_count"]})
        names = "、".join(
            f"{c['name']}（{c['subject']}·{c['campus']}）" if c.get("subject") or c.get("campus")
            else c["name"]
            for c in result.candidates
        )
        return Reply(text=f"机构有多位同名老师：{names}。请问您想查哪一位？")
    session.clear(tid, external_userid or "")

    # 2. 转人工类意图：不自动改库，生成工单
    if result.intent in (nlu.CHANGE_REQUEST, nlu.COMPLAINT, nlu.ENROLL_REQUEST):
        reason = {
            nlu.CHANGE_REQUEST: "请假/调课",
            nlu.COMPLAINT: "投诉建议",
            nlu.ENROLL_REQUEST: "报名咨询",
        }[result.intent]
        return _handoff(tid, external_userid, reason,
                        {"intent": result.intent, "time_range": str(result.slots.time_range)})

    # 2.5 绑定孩子（2C）：仅接受已验签回调携带的平台下发手机号授权密文与学生 UUID
    if result.intent == nlu.BIND_GUARDIAN:
        identity_payload = {
            "external_userid": external_userid,
            "unionid": unionid,
            "openid": openid,
        }
        if any(identity_payload.values()) and student_id and guardian_phone:
            try:
                from . import binding
                binding.submit_binding(tid, identity_payload, student_id, guardian_phone)
                return Reply(text="绑定申请已提交，请等待教务老师核对手机号归属后生效；审核通过前暂不能查询个人安排。")
            except binding.BindingConflict as exc:
                return Reply(text=str(exc))
            except (binding.BindingError, java_query.JavaQueryError):
                return _handoff(tid, external_userid, "绑定申请提交失败", {"intent": result.intent})
        return _handoff(tid, external_userid, "绑定孩子",
                        {"intent": result.intent, "guide": "请联系教务登记绑定，审核通过后即可查询孩子安排"})

    # 3. 个人安排：先校验已核对绑定（未审核/未绑定只给公共信息）
    if result.intent == nlu.MY_SCHEDULE:
        children = identity.resolve_children(external_userid, tenant_id=tid,
                                             unionid=unionid, openid=openid)
        if not children:
            return Reply(text="为保护孩子信息，请先完成手机号绑定并等待教务审核后再查询个人安排。")
        try:
            grouped = tools.query_my(children, result, tid)
        except java_query.JavaQueryError:
            return _handoff(tid, external_userid, "个人安排查询暂不可用", {"intent": result.intent})
        return _format_my(grouped)

    # 4. 公共课表查询
    if result.intent in (nlu.TEACHER_SCHEDULE, nlu.COURSE_SCHEDULE):
        try:
            grouped = tools.query_schedule(result, tid)
        except java_query.JavaQueryError:
            return _handoff(tid, external_userid, "课表查询暂不可用", {"intent": result.intent})
        rows = grouped[0]["rows"] if grouped else []
        title = result.slots.teacher_name or result.slots.course_name or "相关课程"
        return _format_schedule(title, rows)

    # 5. 闲聊 / 未识别（无法回答提醒人工接入）
    if result.intent == nlu.CHITCHAT:
        return Reply(text="您好，我可以查询老师课表、课程时间与地点，有问题请直接说明。")

    return _handoff(tid, external_userid, "暂时无法回答您的问题",
                    {"intent": result.intent, "source": result.source})
