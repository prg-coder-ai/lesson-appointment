"""T1 数据访问层离线测试：桩掉数据库连接，校验 SQL 参数化与结果映射。"""
from app import repository, db
from app.config import settings


def setup_function():
    settings.db_enabled = False


def test_db_branch_routes_to_query(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return [{"user_id": "u-101", "name": "张桂兰", "subject": "english", "account": "zhang"}]

    monkeypatch.setattr(db, "query", fake_query)
    settings.db_enabled = True

    result = repository.find_teacher_candidates("张老师")
    assert result[0]["teacher_id"] == "u-101"
    # 教师来自 user 表，角色 teacher、账号激活
    assert "user" in captured["sql"]
    assert "role = 'teacher'" in captured["sql"]
    # 参数化：姓名进占位符，不进 SQL 文本
    assert "张老师" not in captured["sql"]
    assert captured["params"]["name"] == "张老师"
    assert captured["params"]["like"] == "%张老师%"


def test_db_teacher_schedule_row_mapping(monkeypatch):
    captured = {}

    def fake_query(sql, params=None):
        captured["params"] = params
        return [{
            "start_time": "2026-12-26 10:00", "end_time": "2026-12-26 11:30",
            "course_name": "少儿围棋提高班", "teacher_name": "张桂兰",
            "status": "active", "schedule_name": "周六上午班",
        }]

    monkeypatch.setattr(db, "query", fake_query)
    settings.db_enabled = True

    rows = repository.get_teacher_schedule("u-101", "2026-12-21", "2026-12-27")
    assert len(rows) == 1
    assert rows[0].course_name == "少儿围棋提高班"
    assert rows[0].teacher_name == "张桂兰"
    # 日期型上界补到当日结束时间，作为排他上界
    assert captured["params"]["end"] == "2026-12-27 23:59:59"


def test_db_my_child_schedule_grouped(monkeypatch):
    def fake_query(sql, params=None):
        # 占用预订与可见课次状态枚举必须出现在 SQL 中（常量内联）
        assert "'booked'" in sql and "'waiting'" not in sql
        assert "'active'" in sql and "'cancelled'" not in sql
        return [
            {"student_name": "小明", "course_name": "围棋", "start_time": "2026-12-26 10:00",
             "end_time": "2026-12-26 11:30", "teacher_name": "张桂兰",
             "status": "active", "class_index": 1},
            {"student_name": "小明", "course_name": "书法", "start_time": "2026-12-27 14:00",
             "end_time": "2026-12-27 15:30", "teacher_name": "王磊",
             "status": "noted1", "class_index": 2},
        ]

    monkeypatch.setattr(db, "query", fake_query)
    settings.db_enabled = True

    grouped = repository.get_my_child_schedule("s-001", None, None)
    assert len(grouped) == 1
    assert grouped[0]["child_name"] == "小明"
    assert len(grouped[0]["rows"]) == 2


def test_db_teacher_profile(monkeypatch):
    def fake_query(sql, params=None):
        return [{"name": "张桂兰", "subject": "english", "title": "英语教师-张桂兰", "bio_text": "八年教龄"}]

    monkeypatch.setattr(db, "query", fake_query)
    settings.db_enabled = True

    profile = repository.get_teacher_profile("u-101")
    assert profile["name"] == "张桂兰"
    assert profile["subject"] == "english"
    assert profile["title"] == "英语教师-张桂兰"


def test_fallback_when_db_disabled():
    # 未启用数据库时走演示数据，不触碰 db.query
    result = repository.find_teacher_candidates("张老师")
    assert result[0]["teacher_id"] == 101
