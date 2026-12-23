"""会话编排：身份解析 → NLU → 工具查询 → 回复模板 → 转人工。"""
from typing import List, Dict, Any

from . import identity, nlu, tools
from .models import Reply, ScheduleRow


def _fmt_time(start: str, end: str) -> str:
    return f"{start[5:16]}–{end[11:16]}"


def _format_schedule(title: str, rows: List[ScheduleRow]) -> Reply:
    if not rows:
        return Reply(
            text="暂未查询到相关安排，可能是该时段课表尚未公布；您也可以回复「转人工」由老师确认。"
        )
    lines = [f"已为您查询到{title}的安排："]
    for r in rows:
        note = f"（{r.note}）" if r.note else ""
        lines.append(
            f"· {_fmt_time(r.start_time, r.end_time)}　{r.course_name}　"
            f"{r.room_name}　{r.teacher_name}{note}"
        )
    return Reply(text="\n".join(lines), rows=rows)


def _format_my(grouped: List[Dict[str, Any]]) -> Reply:
    if not grouped:
        return Reply(text="暂未查询到您名下孩子的课程安排。")
    blocks: List[str] = []
    all_rows: List[ScheduleRow] = []
    for group in grouped:
        lines = [f"孩子（{group['child_name']}）："]
        for r in group["rows"]:
            lines.append(f"· {_fmt_time(r.start_time, r.end_time)}　{r.course_name}　{r.room_name}　{r.teacher_name}")
            all_rows.append(r)
        blocks.append("\n".join(lines))
    return Reply(text="\n\n".join(blocks), rows=all_rows)


def handle(external_userid: str, text: str) -> Reply:
    """处理一条家长消息，返回组装好的回复。"""
    result = nlu.classify(text)

    # 1. 重名歧义：列候选让家长选择，不擅自认定
    if result.intent == nlu.TEACHER_SCHEDULE and len(result.candidates) > 1:
        names = "、".join(
            f"{c['name']}（{c['subject']}·{c['campus']}）" for c in result.candidates
        )
        return Reply(text=f"机构有多位同名老师：{names}。请问您想查哪一位？")

    # 2. 转人工类意图：不自动改库，生成工单
    if result.intent in (nlu.CHANGE_REQUEST, nlu.COMPLAINT, nlu.ENROLL_REQUEST):
        reason = {
            nlu.CHANGE_REQUEST: "请假/调课",
            nlu.COMPLAINT: "投诉建议",
            nlu.ENROLL_REQUEST: "报名咨询",
        }[result.intent]
        ticket_id = tools.create_ticket(result.intent, {"raw": result.raw})
        return Reply(
            text=f"好的，{reason}已为您登记（工单编号：{ticket_id}），"
                 f"教务老师会在工作时间内联系您，请留意消息。",
            handoff=True,
            ticket_id=ticket_id,
        )

    # 3. 个人安排：先校验身份（绑定表解析子女，未绑定只给公共信息）
    if result.intent == nlu.MY_SCHEDULE:
        children = identity.resolve_children(external_userid)
        if not children:
            return Reply(text="为保护孩子信息，请先完成手机号绑定后再查询个人安排。")
        grouped = tools.query_my(children, result)
        return _format_my(grouped)

    # 4. 公共课表查询
    if result.intent in (nlu.TEACHER_SCHEDULE, nlu.COURSE_SCHEDULE):
        grouped = tools.query_schedule(result, None)
        rows = grouped[0]["rows"] if grouped else []
        title = result.slots.teacher_name or result.slots.course_name or "相关课程"
        return _format_schedule(title, rows)

    # 5. 闲聊 / 未识别
    if result.intent == nlu.CHITCHAT:
        return Reply(text="您好，我可以查询老师课表、课程时间与地点，有问题请直接说明。")

    return Reply(
        text="抱歉，我暂时没理解您的问题。您可以换个说法，或回复「转人工」由老师跟进。",
        handoff=True,
    )
