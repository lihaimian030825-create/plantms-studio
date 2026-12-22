from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .config import AppConfig
from .credential_store import OpenAICredentialStore


ALLOWED_PART_CODES = {
    "fruit",
    "pulp",
    "peel",
    "leaf",
    "root",
    "stem",
    "branch",
    "seed",
    "flower",
    "petal",
    "husk",
    "calyx",
    "processed_product",
}
ANTHOCYANIN_ALIASES = {
    "flower": "present",
    "nonflower": "absent",
    "present": "present",
    "absent": "absent",
    "含花青素": "present",
    "有花青素": "present",
    "花青素": "present",
    "不含花青素": "absent",
    "无花青素": "absent",
    "没有花青素": "absent",
}


@dataclass(frozen=True)
class MetadataNormalization:
    status: str
    source: str
    plant_code: str
    plant_part_code: str
    anthocyanin_state: str
    confidence: float
    reason: str

    @property
    def legacy_flower_state(self) -> str:
        return "flower" if self.anthocyanin_state == "present" else "nonflower"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "status": self.status,
            "source": self.source,
            "plant_code": self.plant_code,
            "plant_part_code": self.plant_part_code,
            "anthocyanin_state": self.anthocyanin_state,
            "legacy_flower_state": self.legacy_flower_state if self.anthocyanin_state in {"present", "absent"} else "",
            "confidence": self.confidence,
            "reason": self.reason,
            "scientific_authority": "metadata_routing_only",
        }


def normalize_with_ai(
    config: AppConfig,
    plant: str,
    plant_part: str,
    anthocyanin_value: str,
    polarity: str,
    *,
    client: Any | None = None,
) -> MetadataNormalization:
    anthocyanin_state = ANTHOCYANIN_ALIASES.get(str(anthocyanin_value or "").strip(), "")
    if client is None:
        api_key, _source = OpenAICredentialStore().get()
        if not api_key:
            return MetadataNormalization(
                "blocked_ai_not_configured",
                "none",
                "",
                "",
                anthocyanin_state,
                0.0,
                "未知中文元数据需要 AI 规范化，但尚未配置 API Key。",
            )
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=config.ai_base_url, timeout=45.0, max_retries=1)

    context = {
        "plant_user_text": str(plant or "")[:120],
        "plant_part_user_text": str(plant_part or "")[:120],
        "anthocyanin_user_text": str(anthocyanin_value or "")[:80],
        "anthocyanin_state_readonly": anthocyanin_state or "unknown",
        "polarity": str(polarity or "")[:12],
        "allowed_part_codes": sorted(ALLOWED_PART_CODES),
    }
    response = client.responses.create(
        model=config.ai_model,
        instructions=(
            "Normalize Chinese plant LC-MS sample metadata. Return one JSON object with exactly: "
            "plant_code, plant_part_code, anthocyanin_state, confidence, reason. "
            "plant_code must be a stable lowercase ASCII botanical/common code using underscores. "
            "plant_part_code must be from allowed_part_codes. anthocyanin_state must be present or absent. "
            "Do not infer chemistry, peaks, compound identity, polarity, or scientific results. "
            "anthocyanin_state_readonly is supplied by the human; copy it unchanged when present or absent. "
            "Use confidence from 0 to 1 and stay below 0.8 when the Chinese description is ambiguous."
        ),
        input=json.dumps(context, ensure_ascii=False),
        store=False,
        max_output_tokens=260,
    )
    try:
        payload = json.loads(str(getattr(response, "output_text", "") or ""))
    except json.JSONDecodeError as exc:
        raise ValueError("AI metadata normalizer returned invalid JSON") from exc
    if set(payload) != {"plant_code", "plant_part_code", "anthocyanin_state", "confidence", "reason"}:
        raise ValueError("AI metadata normalizer returned an invalid schema")
    plant_code = str(payload["plant_code"] or "").strip().lower()
    part_code = str(payload["plant_part_code"] or "").strip().lower()
    ai_anthocyanin = str(payload["anthocyanin_state"] or "").strip().lower()
    confidence = float(payload["confidence"])
    valid = (
        bool(re.fullmatch(r"[a-z][a-z0-9_]{1,63}", plant_code))
        and part_code in ALLOWED_PART_CODES
        and ai_anthocyanin in {"present", "absent"}
        and 0.0 <= confidence <= 1.0
    )
    if not valid:
        raise ValueError("AI metadata normalizer returned values outside the local allowlist")
    reason = str(payload["reason"] or "")[:240]
    if anthocyanin_state and ai_anthocyanin != anthocyanin_state:
        reason += "；模型花色苷建议与人工输入冲突，已保留人工值，模型无权改写。"
    status = "complete_ai_metadata_normalization" if confidence >= 0.8 else "blocked_ai_confirmation_required"
    return MetadataNormalization(
        status,
        "ai",
        plant_code,
        part_code,
        anthocyanin_state or ai_anthocyanin,
        confidence,
        reason[:300],
    )
