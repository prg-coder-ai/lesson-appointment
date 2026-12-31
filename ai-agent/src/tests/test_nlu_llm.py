"""WP4 NLU 离线契约测试：动态词典校验、编造实体丢弃、降级转人工。"""
from pathlib import Path

from app import nlu, llm
from app.adapter import dict_cache
from app.config import settings

DICT = {
    "teachers": [
        {"id": "uuid-t1", "name": "张桂兰", "aliases": ["张桂兰", "张老师"]},
        {"id": "uuid-t2", "name": "张伟", "aliases": ["张伟", "张老师"]},
    ],
    "courses": [{"id": "c-1", "name": "少儿围棋提高班"}],
    "intents": ["teacher_schedule", "course_schedule", "my_schedule"],
    "degraded": False,
}


def setup_function():
    settings.agent_api_hmac_key = "dGVzdC1hZ2VudC1obWFjLWtleS0zMi1ieXRlcy1sb25nIQ=="
    settings.default_tenant_id = 7
    settings.llm_model = "test-model"
    settings.llm_base_url = "http://127.0.0.1/v1"
    settings.llm_api_key = "test-key"
    settings.llm_confidence_threshold = 0.6
    dict_cache._local_cache.clear()


def teardown_function():
    settings.llm_model = ""
    settings.llm_base_url = ""
    settings.llm_api_key = ""


def _use_dict(monkeypatch, data):
    monkeypatch.setattr(dict_cache, "get_dict", lambda tenant_id: data)


def test_llm_valid_teacher_used(monkeypatch):
    _use_dict(monkeypatch, DICT)
    monkeypatch.setattr(llm, "extract_raw", lambda text: {
        "intent": "teacher_schedule", "confidence": 0.92,
        "slots": {"teacher_name": "张桂兰"},
    })
    result = nlu.classify("张桂兰这周有课吗？")
    assert result.source == "llm"
    assert result.slots.teacher_id == "uuid-t1"


def test_llm_invented_teacher_falls_back(monkeypatch):
    _use_dict(monkeypatch, DICT)
    monkeypatch.setattr(llm, "extract_raw", lambda text: {
        "intent": "teacher_schedule", "confidence": 0.9,
        "slots": {"teacher_name": "王大明"},
    })
    result = nlu.classify("王大明老师什么时候有课？")
    assert result.source == "rules"
    assert result.slots.teacher_id is None


def test_rules_surname_returns_multiple_candidates(monkeypatch):
    _use_dict(monkeypatch, DICT)
    settings.llm_model = ""
    result = nlu.classify("张老师这周有课吗？")
    assert result.intent == nlu.TEACHER_SCHEDULE
    assert len(result.candidates) == 2


def test_llm_course_valid(monkeypatch):
    _use_dict(monkeypatch, DICT)
    monkeypatch.setattr(llm, "extract_raw", lambda text: {
        "intent": "course_schedule", "confidence": 0.88,
        "slots": {"course_name": "少儿围棋提高班"},
    })
    result = nlu.classify("少儿围棋提高班周几上？")
    assert result.source == "llm"
    assert result.slots.course_name == "少儿围棋提高班"


def test_degraded_dict_returns_unknown_for_factual_intent(monkeypatch):
    _use_dict(monkeypatch, {**DICT, "degraded": True})
    settings.llm_model = ""
    result = nlu.classify("张桂兰这周有课吗？")
    assert result.intent == nlu.UNKNOWN
    assert result.source == "degraded"


def test_llm_low_confidence_falls_back(monkeypatch):
    _use_dict(monkeypatch, DICT)
    monkeypatch.setattr(llm, "extract_raw", lambda text: {
        "intent": "teacher_schedule", "confidence": 0.3,
        "slots": {"teacher_name": "张桂兰"},
    })
    assert nlu.classify("张桂兰这周有课吗？").source == "rules"


def test_llm_invalid_intent_falls_back(monkeypatch):
    _use_dict(monkeypatch, DICT)
    monkeypatch.setattr(llm, "extract_raw", lambda text: {"intent": "book_flight", "confidence": 0.9})
    assert nlu.classify("在吗").source == "rules"


def test_mask_phone():
    assert "[手机号]" in llm.mask_sensitive("我家长电话 13812345678")
    assert llm.mask_sensitive("请联系13812345678处理") == "请联系[手机号]处理"
    assert llm.mask_sensitive("订单 12345678901234 不脱敏") == "订单 12345678901234 不脱敏"


def test_nlu_source_has_no_demo_constants():
    src = (Path(__file__).resolve().parents[1] / "app" / "nlu.py").read_text(encoding="utf-8")
    assert "张桂兰" not in src and "少儿围棋提高班" not in src
