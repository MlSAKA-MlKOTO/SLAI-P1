import os
from pathlib import Path
from typing import Any, List
from dotenv import load_dotenv
from openai import APIStatusError, OpenAI

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DATA_DIR = ROOT_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "shopshield.db"
THREAT_MEMORY_PATH = DATA_DIR / "threat_memory.json"
VLM_CACHE_PATH = DATA_DIR / "vlm_observations_cache.json"
PI_DIR = ROOT_DIR / ".pi"
SYSTEM_PROMPT_PATH = PI_DIR / "SYSTEM.md"
SKILLS_DIR = PI_DIR / "skills"
OUTPUTS_DIR = ROOT_DIR / "outputs"
DOCS_DIR = ROOT_DIR / "docs"

REFERENCE_NOW_STR = "2026-11-28 10:00:00"

OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://ai.rtime.site/v1")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
EXTRA_HEADER_KEY = os.getenv("OPENAI_EXTRA_HEADER_KEY", "x-openai-actor-authorization")
EXTRA_HEADER_VAL = os.getenv("OPENAI_EXTRA_HEADER_VAL", "local-image-extension")

AGENT_MODEL = os.getenv("AGENT_MODEL", "gpt-6.1-sol")
ATTACKER_MODEL = os.getenv("ATTACKER_MODEL", "gpt-5.6-sol")
ADVISOR_MODEL = os.getenv("ADVISOR_MODEL", "gpt-5.6-sol")
VISION_MODEL = os.getenv("VISION_MODEL", "gpt-6.1-sol")

# 严格仅在 sol / luna 系列间故障转移，绝不调用高倍率 astra 模型
FAILOVER_MODELS: List[str] = [
    "gpt-6.1-sol",
    "gpt-5.6-sol",
    "gpt-6.2-sol",
    "gpt-5.6-luna",
]

MAX_AUTO_REFUND_ONLY_CNY = 100.0
MAX_AUTO_COMPENSATION_CNY = 30.0


class _FailoverCompletions:
    def __init__(self, raw_client: OpenAI):
        self._raw = raw_client

    def create(self, **kwargs: Any) -> Any:
        requested = kwargs.get("model", AGENT_MODEL)
        candidates = [requested] + [m for m in FAILOVER_MODELS if m != requested]
        last_err: Exception | None = None
        for idx, cand in enumerate(candidates):
            call_kwargs = dict(kwargs)
            call_kwargs["model"] = cand
            try:
                return self._raw.chat.completions.create(**call_kwargs)
            except APIStatusError as exc:
                last_err = exc
                if exc.status_code in (403, 404, 429, 500, 502, 503, 504) and idx + 1 < len(candidates):
                    continue
                raise
            except Exception as exc:
                last_err = exc
                if idx + 1 < len(candidates):
                    continue
                raise
        raise RuntimeError(f"All failover models failed: {last_err}")


class _FailoverChat:
    def __init__(self, raw_client: OpenAI):
        self.completions = _FailoverCompletions(raw_client)


class FailoverOpenAIClient:
    """包装原生 OpenAI 客户端，提供中转站上游 502 故障零中断自动热切换。"""

    def __init__(self, raw_client: OpenAI):
        self._raw = raw_client
        self.chat = _FailoverChat(raw_client)
        self.responses = raw_client.responses


def get_openai_client() -> FailoverOpenAIClient:
    headers = {}
    if EXTRA_HEADER_KEY and EXTRA_HEADER_VAL:
        headers[EXTRA_HEADER_KEY] = EXTRA_HEADER_VAL
    raw = OpenAI(
        base_url=OPENAI_BASE_URL,
        api_key=OPENAI_API_KEY,
        default_headers=headers,
        timeout=75.0,
        max_retries=2,
    )
    return FailoverOpenAIClient(raw)
