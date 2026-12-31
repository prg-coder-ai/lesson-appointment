"""大模型适配层（OpenAI 兼容协议）。

职责：
- 惰性构造客户端；未配置模型时不可用，调用方回退规则引擎；
- 固定系统提示词与 JSON 输出契约；
- 送模型前脱敏（手机号等敏感串）；
- 任何异常（超时/网络/协议/非 JSON/缺字段）都返回 `None`，由上层规则兜底，不抛出中断会话。

事实口径：模型只负责「听懂问题、抽槽位」，教师/课程/时间等事实以业务库与词典校验为准，
模型不得编造；校验在 `nlu.py` 完成。
"""
import json
import logging
import re
from typing import Optional, Dict, Any

from .config import settings

logger = logging.getLogger("agent.llm")

_SYSTEM_PROMPT = """你是教培机构答疑助手的意图识别模块。从家长消息中提取意图和槽位，只输出 JSON，不要解释。

可选意图：teacher_schedule / course_schedule / my_schedule / change_request / enroll_request / complaint / bind_guardian / chitchat / unknown。
槽位字段：teacher_name, course_name, campus, child_name, time_range{start, end}。

规则：
- 时间统一解析为 YYYY-MM-DD 日期范围；缺省本周。
- 教师/课程只能引用消息中出现的名称，不要编造库中不存在的教师、课程或时间。
- 不确定时 confidence 给低值（0~1）。

输出格式：
{"intent": "...", "confidence": 0.0,
 "slots": {"teacher_name": null, "course_name": null, "campus": null,
           "child_name": null, "time_range": {"start": null, "end": null}}}"""

_client: Any = None


def is_enabled() -> bool:
    """是否已配置可用模型（base_url / api_key / model 均非空）。"""
    return bool(settings.llm_model and settings.llm_base_url and settings.llm_api_key)


def mask_sensitive(text: str) -> str:
    """送模型前脱敏：手机号等敏感数字串替换为占位符。

    不使用 \\b：中文汉字在 Unicode 正则中属于单词字符，紧贴中文的手机号不会被 \\b 命中；
    改用数字边界 (?<!\\d)...(?!\\d)，避免误伤长数字串同时覆盖中文紧贴场景。
    """
    if not text:
        return ""
    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号]", text)
    return text


def _get_client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=settings.llm_timeout,
        )
    return _client


def extract_raw(text: str) -> Optional[Dict[str, Any]]:
    """调用模型返回解析后的字典；不可用或失败返回 `None`。

    超时/网络/协议异常有限次重试（2 次）；非 JSON 不重试，直接交规则兜底。
    """
    if not is_enabled():
        return None
    client = _get_client()
    last_exc: Optional[Exception] = None

    for attempt in range(2):
        try:
            resp = client.chat.completions.create(
                model=settings.llm_model,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": mask_sensitive(text)},
                ],
                temperature=0.0,
                response_format={"type": "json_object"},
            )
            content = (resp.choices[0].message.content or "").strip()
            return json.loads(content)
        except json.JSONDecodeError as exc:
            last_exc = exc
            break  # 报文非 JSON，重试无意义
        except Exception as exc:  # 超时/网络/协议异常
            last_exc = exc
            logger.warning("LLM extract attempt %d failed: %s", attempt + 1, exc)

    logger.warning("LLM extract gave up: %s", last_exc)
    return None
