"""``GET /api/v1/health`` (MASTER_SPEC §7.2 route 1, FR-15). No auth, no secrets."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from secondlook_shared.config import Provider
from secondlook_shared.contracts import CONTRACT_VERSION

router = APIRouter()


class Workers(BaseModel):
    """Which provider each component uses. Warm/cold worker state arrives with
    the Modal clients (M2-VIS-04, M2-TXT-02)."""

    vision: Provider
    text: Provider
    stt: Provider


class HealthConfig(BaseModel):
    cap_per_min: int
    vision_model: str


class Health(BaseModel):
    status: Literal["ok"]
    # Whether DATABASE_URL is set. A live check arrives with the DB layer (M1-INT-03).
    db: Literal["configured", "not_configured"]
    workers: Workers
    contract_version: str
    config: HealthConfig


@router.get("/health", response_model=Health)
def health(request: Request) -> Health:
    s = request.app.state.settings
    return Health(
        status="ok",
        db="configured" if s.database_url is not None else "not_configured",
        workers=Workers(vision=s.vision_provider, text=s.text_provider, stt=s.stt_provider),
        contract_version=CONTRACT_VERSION,
        config=HealthConfig(cap_per_min=s.qwen_cap_per_min, vision_model=s.vision_model),
    )
