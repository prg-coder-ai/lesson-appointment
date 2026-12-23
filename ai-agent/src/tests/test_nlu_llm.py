"""T3 大模型路径离线测试：校验通过采用 LLM，失败/低置信/编造槽位回退规则。"""
from app import nlu, llm, repository
from app.config import settings


def setup_function():
    settings.db_enabled = False
    settings.agent_db_enabled = False
    settings.llm_model = "test-model"
    settings.llm_base_url = "http://127.0.0.1/v1"
    settings.llm_api_key = "test-key"
    settings.llm_confidence_threshold = 0.6


def teardown_function():
    settings.llm_model = ""
    settings.llm_base_url = ""
    settings.llm_api_key = ""


def _enable_raw(monkeypatch, payload):
    monkeypatch.setattr(llm, "extract_raw", lambda text: payload)


def test_llm_valid_teacher_used(monkeypatch):
    _enable_raw(monkeypatch, {
        "intent": "teacher_schedule", "confidence": 0.92,
        "slots": {"teacher_name": "张桂兰"},
    })
    result = nlu.classify("张老师这周有课吗？")
    assert result.source == "llm"
    assert result.intent == nlu.TEACHER_SCHEDULE
    assert result.slots.teacher_id == 101
    assert len(result.candidates) == 1


def test_llm_invented_teacher_falls_back(monkeypatch):
    _enable_raw(monkeypatch, {
        "intent": "teacher_schedule", "confidence": 0.9,
        "slots": {"teacher_name": "王大明"},
    })
    result = nlu.classify("王大明老师什么时候有课？")
    assert result.source == "rules"
    assert result.slots.teacher_name is None or result.slots.teacher_id is None


def test_llm_course_valid(monkeypatch):
    _enable_raw(monkeypatch, {
        "intent": "course_schedule", "confidence": 0.88,
        "slots": {"course_name": "围棋初级班"},
    })
    result = nlu.classify("围棋初级班周几上？")
    assert result.source == "llm"
    assert result.intent == nlu.COURSE_SCHEDULE
    assert result.slots.course_name == "围棋初级班"


def test_llm_malformed_output_falls_back(monkeypatch):
    _enable_raw(monkeypatch, None)
    result = nlu.classify("我家孩子这周末上什么课？")
    assert result.source == "rules"
    assert result.intent == nlu.MY_SCHEDULE


def test_llm_low_confidence_falls_back(monkeypatch):
    _enable_raw(monkeypatch, {
        "intent": "teacher_schedule", "confidence": 0.3,
        "slots": {"teacher_name": "张桂兰"},
    })
    result = nlu.classify("张老师这周有课吗？")
    assert result.source == "rules"


def test_llm_invalid_intent_falls_back(monkeypatch):
    _enable_raw(monkeypatch, {"intent": "book_flight", "confidence": 0.9})
    result = nlu.classify("在吗")
    assert result.source == "rules"


def test_disabled_when_not_configured():
    settings.llm_model = ""
    settings.llm_base_url = ""
    settings.llm_api_key = ""
    assert llm.is_enabled() is False
    result = nlu.classify("张老师这周有课吗？")
    assert result.source == "rules"


def test_mask_phone():
    assert "[手机号]" in llm.mask_sensitive("我家长电话 13812345678")
