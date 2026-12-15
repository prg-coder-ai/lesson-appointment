# -*- coding: utf-8 -*-
"""E05_S07 数据准备：造一条「未来开始 + 已占满」的演示排期，让候补按钮真正出现。

背景（5-7 录制清单：'满额数据提前造好，确保名额为 0'）：
    候补按钮 #waitBtn 的显示条件是 canWaitlist && isScheduleFull()：
      - isScheduleFull() = availableSites - countByScheduleId <= 0
      - canWaitlist      = 当前学生在该排期无有效预订
    实测演示数据里 3 条排期 availableSites 都是 5，student1 在 3 条排期上各有一条
    booked —— 两个条件都不满足。而且这 3 条排期首课次都在 2026-11 月，
    BookingService.create 的「首课次已开始不受理新预订」闸门会拒绝候补提交
    （现象：点了候补预订却提示「重试：候补失败」）。

    因此不能只把现有排期调成满额，必须造一条**首课次在未来**的排期。

本脚本只调既有 REST 接口、不连数据库、不写动作表、不落画面：
  1. 以演示教师身份换取令牌（/auth/login，免认证端点，不写 localStorage）；
  2. 幂等清理：删掉上次遗留的同名临时排期及其预订（含上次录制产生的 waiting）；
  3. 创建一条未来开始的排期（availableSites=1），挂在「英语-B2初级-小班课-1」下；
  4. 以教师代订方式给同租户另一位学生下一条 booked，占满唯一席位；
  5. 复核 countByScheduleId == availableSites 且 student1 无记录、首课次未开始。

    学生端「课程预约」→ 课程卡 index 1 → 排期下拉第 1 条即这条临时排期
    （selectByCourseId 按创建时间倒序返回），动作表 selectIndex=1 正好选中。

幂等：重复运行会先清残留再重建，录制失败可放心重跑。
录完（或放弃演示）跑 --restore 清理临时排期并恢复原始排期席位。

用法（用仓库根 .venv-video 的 Python）：
    python prepare_full_schedule.py             # 造满额（录制前跑一次）
    python prepare_full_schedule.py --check     # 只体检，不改任何数据
    python prepare_full_schedule.py --restore   # 清理临时排期、恢复原始排期
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

BASE_DEFAULT = "https://152.136.254.127"
# 演示教师初始口令：与「添加管理员/学生」表单默认初始密码、种子数据一致（非生产凭据）
SEED_ACCOUNT = "teacher1"
SEED_PASSWORD = "123456"
SEED_TENANT = "demo"

COURSE_ID = "670f913ba7cd4c62873e7863d31c8bc7"   # 英语-B2初级-小班课-1（课程卡 index 1）
TEMP_NAME = "演示满额候补排期（临时）"
TEACHER_ID = "460948ab26bc4c72b0c9fb21e237fa5f"
STUDENT_ID = "f19bf4a7051b460589b69de13f48556c"          # student1：录制时登录的账号
OTHER_STUDENT_ID = "f9c96b3ab03d4ff2b331ead56e5d624a"     # 同租户另一学生：代订占位用

# 原始排期（英语-B2初级-小班课-1 · 周一 · 02:00），仅 --restore 用于把席位调回
LEGACY_SCHEDULE_ID = "f7303001dd9649709e5d8d3655bb39ba"
LEGACY_SITES = 5
# 与后端 BookingStatus.NON_OCCUPYING 一致：候补/已取消/被拒/已删除不占席位
NON_OCCUPYING = {"waiting", "cancelled", "canceled", "rej-booking", "frozen"}

_CTX = ssl._create_unverified_context()


def _base() -> str:
    p = Path(__file__).with_name("config.local.json")
    try:
        return (json.loads(p.read_text(encoding="utf-8-sig")).get("url") or BASE_DEFAULT).rstrip("/")
    except Exception:
        return BASE_DEFAULT


def _request(method: str, path: str, body=None, token: str = "") -> tuple[int, dict | str]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(_base() + path, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    # 代理偶发 502 Bad Gateway（Tunnel connection failed）属瞬断，重试 2 次；
    # HTTPError 是业务响应，不重试。
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, context=_CTX, timeout=25) as resp:
                text = resp.read().decode("utf-8")
            return resp.status, (json.loads(text) if text.strip().startswith("{") else text)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(text)
            except Exception:
                return exc.code, text[:400]
        except urllib.error.URLError as exc:
            if attempt == 2:
                raise
            time.sleep(0.6 * (attempt + 1))


def _ok(code: int, data, what: str) -> dict:
    if code != 200 or not isinstance(data, dict) or str(data.get("code")) != "200":
        raise RuntimeError(f"{what} 失败：HTTP {code}，{str(data)[:300]}")
    return data


def teacher_token() -> str:
    code, data = _request("POST", "/api/v1/auth/login", {
        "account": SEED_ACCOUNT, "password": SEED_PASSWORD,
        "tenantCode": SEED_TENANT, "role": "tenant",
    })
    return _ok(code, data, "演示教师登录")["data"]["token"]


def schedules(token: str) -> list[dict]:
    code, data = _request("GET", f"/api/v1/schedule/selectByCourseId/{COURSE_ID}?status=active",
                          token=token)
    return _ok(code, data, "读取课程排期")["data"] or []


def find_temp(token: str) -> dict | None:
    for s in schedules(token):
        if s.get("name") == TEMP_NAME:
            return s
    return None


def bookings(token: str, sid: str) -> list[dict]:
    code, data = _request("GET", f"/api/v1/course/booking/ListByScheduleId/{sid}", token=token)
    return _ok(code, data, "读取排期预订")["data"] or []


def delete_booking(token: str, bid: str) -> None:
    code, data = _request("POST", "/api/v1/course/booking/updateStatus",
                          {"id": bid, "status": "delete"}, token=token)
    try:
        _ok(code, data, f"删除预订 {bid[:8]}")
    except RuntimeError:
        # 已被前端撤销/删除时接口返回 500，视为幂等成功（下面复核列表）
        pass


def delete_temp(token: str, sid: str) -> int:
    rows = bookings(token, sid)
    for b in rows:
        delete_booking(token, b["bookingId"])
    remaining = bookings(token, sid)
    if remaining:
        raise RuntimeError(f"临时排期仍有 {len(remaining)} 条预订未清理")
    code, data = _request("DELETE", f"/api/v1/schedule/delete/{sid}", token=token)
    try:
        _ok(code, data, f"删除临时排期 {sid[:8]}")
    except RuntimeError:
        # 删除端点失败码不统一，最终以列表复核为准
        if find_temp(token) is not None:
            raise
    return len(rows)


def create_temp(token: str) -> str:
    start = date.today() + timedelta(days=5)
    end = start + timedelta(days=30)
    body = {
        "courseId": COURSE_ID,
        "startDate": start.isoformat(), "startTime": "02:00:00",
        "endDate": end.isoformat(), "endTime": "02:50:00",
        "repeatType": 2, "repeatInterval": 1, "repeatDays": [1, 2, 3],
        "availableSites": 1, "status": "active", "timeZone": "Asia/Shanghai",
        "name": TEMP_NAME, "languageType": "english", "workLanguage": "",
        "classDuration": 60,
    }
    code, data = _request("POST", "/api/v1/schedule/create", body, token=token)
    sid = _ok(code, data, "创建临时排期")["data"]["Id"]
    # 教师代订：给同租户另一位学生占满唯一席位（学生自己不能替别人下单）
    code, data = _request("POST", "/api/v1/course/booking/create", {
        "scheduleId": sid, "studentId": OTHER_STUDENT_ID,
        "teacherId": TEACHER_ID, "status": "booked",
    }, token=token)
    _ok(code, data, "代订占位")
    return sid


def inc_site(token: str, sid: str, delta: int) -> None:
    if delta == 0:
        return
    code, data = _request("POST", "/api/v1/schedule/incSite",
                          {"scheduleId": sid, "inc": delta}, token=token)
    _ok(code, data, f"席位调整 {delta:+d}")


def legacy_sites(token: str) -> int:
    code, data = _request("GET", f"/api/v1/schedule/detail/{LEGACY_SCHEDULE_ID}", token=token)
    return int(_ok(code, data, "读取原始排期")["data"]["availableSites"])


def verify(token: str) -> dict:
    temp = find_temp(token)
    if temp is None:
        return {"tempSchedule": None, "waitBtnReady": False, "reason": "临时排期不存在"}
    sid = temp["scheduleId"]
    rows = bookings(token, sid)
    code, data = _request("GET", f"/api/v1/course/booking/countByScheduleId/{sid}", token=token)
    count = int(_ok(code, data, "复核占位计数")["data"])
    mine = [(b["bookingId"][:8], b.get("status")) for b in rows if b.get("studentId") == STUDENT_ID]
    sites = int(temp["availableSites"])
    return {"tempSchedule": sid[:8], "startDate": temp.get("startDate"),
            "sites": sites, "countApi": count, "remaining": sites - count,
            "myRecords": mine, "waitBtnReady": sites - count <= 0 and not mine}


def main() -> int:
    ap = argparse.ArgumentParser(description="E05_S07 满额候补数据准备")
    ap.add_argument("--check", action="store_true", help="只体检，不改数据")
    ap.add_argument("--restore", action="store_true", help="清理临时排期并恢复原始排期席位")
    args = ap.parse_args()

    token = teacher_token()
    print(f"目标课程：{COURSE_ID}（英语-B2初级-小班课-1，课程卡 index 1）")

    if args.check:
        state = verify(token)
        state["legacySites"] = legacy_sites(token)
        print("体检：", json.dumps(state, ensure_ascii=False))
        return 0

    if args.restore:
        temp = find_temp(token)
        if temp:
            n = delete_temp(token, temp["scheduleId"])
            print(f"  已清理临时排期及其预订 {n} 条")
        cur = legacy_sites(token)
        inc_site(token, LEGACY_SCHEDULE_ID, LEGACY_SITES - cur)
        print(f"  原始排期席位 {cur} → {LEGACY_SITES}")
        print("恢复后：", json.dumps(verify(token), ensure_ascii=False))
        return 0

    before = verify(token)
    print("准备前：", json.dumps(before, ensure_ascii=False))
    temp = find_temp(token)
    if temp:
        n = delete_temp(token, temp["scheduleId"])
        print(f"  清理上次临时排期及其预订 {n} 条")
    sid = create_temp(token)
    print(f"  新建临时排期 {sid[:8]}（席位 1 + 代订占位 1）")
    # 原始排期保持初始状态，避免影响其它镜头
    cur = legacy_sites(token)
    if cur != LEGACY_SITES:
        inc_site(token, LEGACY_SCHEDULE_ID, LEGACY_SITES - cur)
        print(f"  原始排期席位 {cur} → {LEGACY_SITES}")
    after = verify(token)
    print("准备后：", json.dumps(after, ensure_ascii=False))
    if not after["waitBtnReady"]:
        raise RuntimeError("数据准备未完成：候补按钮仍不会显示")
    print("✔ 满额且首课次在未来、student1 无预订；下拉第 1 条即该排期，可直接录制 E05_S07")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"✘ {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
