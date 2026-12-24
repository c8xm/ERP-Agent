"""Single-process, operator-bound private QQ view. No persistent desktop grants."""

from dataclasses import dataclass
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.api.v1.connectors import VisibleMessage, shared_silence_guard, uia_event
from erp_agent.channels.delivery_policy import persist_silence
from erp_agent.channels.ingestion import ids
from erp_agent.core.config import get_settings
from erp_agent.db.session import get_db_session
from erp_agent.learning.desktop import Page, extract

Nonce = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Account = Annotated[str, Field(pattern=r"^[1-9][0-9]{4,11}$")]


class Pulse(BaseModel):
    state: Literal["no_qq", "no_account", "no_private", "unavailable", "ready", "unsupported"]
    view: Nonce | None = None


class Binding(BaseModel):
    view: Nonce
    self_id: Account
    peer: Account


class Change(BaseModel):
    display_name: str = Field(default="", max_length=80)
    view: Nonce
    grant: Nonce
    message_id: Nonce
    own: bool
    text: str = Field(default="", max_length=8000)


@dataclass
class Watch:
    last: float = 0
    view: str | None = None
    state: str = "offline"
    binding: Binding | None = None
    grant: str | None = None
    result: str | None = None
    study_view: str | None = None
    study_kind: str | None = None
    study_last: float = 0
    study_grant: str | None = None
    aliases: tuple[str, ...] = ()
    pages: int = 0
    created: int = 0

    def clear(self):
        self.binding = self.grant = self.result = None

    def status(self):
        fresh = monotonic() - self.study_last < 12
        return dict(
            state=self.state,
            view=self.view,
            bound=bool(self.binding),
            result=self.result,
            study_view=self.study_view if fresh else None,
            study_kind=self.study_kind if fresh else None,
            learning=bool(self.study_grant and fresh),
            pages=self.pages,
            created=self.created,
        )


async def current(request: Request, tenant: str = Depends(get_tenant_id)) -> Watch:
    if tenant != get_settings().default_tenant_id:
        raise HTTPException(403, "Local desktop belongs to the default tenant")
    watch = getattr(request.app.state, "qq_watch", None)
    if watch is None or monotonic() - watch.last > 45:
        watch = request.app.state.qq_watch = Watch()
    return watch


router = APIRouter(prefix="/channels/uia/watch", dependencies=[Depends(require_internal_auth)])


@router.get("")
async def status(watch: Watch = Depends(current)):
    return watch.status()


@router.post("/heartbeat")
async def heartbeat(data: Pulse, watch: Watch = Depends(current)):
    if bool(data.view) != (data.state in {"ready", "unsupported"}):
        raise HTTPException(422, "Invalid desktop snapshot")
    if data.view != watch.view:
        watch.clear()
    watch.last, watch.view, watch.state = monotonic(), data.view, data.state
    return {"grant": watch.grant}


def check_binding(data: Binding):
    cfg = get_settings()
    denied = ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids) | ids(cfg.qq_staff_ids)
    owners = ids(cfg.qq_self_ids)
    if (
        not ids(cfg.qq_internal_ids)
        or data.peer in denied | owners | {data.self_id}
        or data.self_id in (ids(cfg.qq_internal_ids) | ids(cfg.qq_system_ids))
        or (owners and data.self_id not in owners)
        or cfg.qq_reply_mode != "draft"
        or cfg.auto_reply_enabled
    ):
        raise HTTPException(403, "Private chat not eligible for draft monitoring")


@router.post("/bind")
async def bind(data: Binding, watch: Watch = Depends(current)):
    if watch.view != data.view or watch.binding or monotonic() - watch.last > 5:
        raise HTTPException(409, "Desktop changed or unavailable")
    check_binding(data)
    watch.binding, watch.grant = data, uuid4().hex
    return watch.status()


@router.post("/stop")
async def stop(watch: Watch = Depends(current)):
    watch.clear()
    return watch.status()


@router.post("/change")
async def change(
    data: Change, watch: Watch = Depends(current), db: AsyncSession = Depends(get_db_session)
):
    bound = watch.binding
    if (
        not bound
        or data.view != watch.view
        or data.grant != watch.grant
        or monotonic() - watch.last > 5
    ):
        raise HTTPException(409, "Inactive binding")
    check_binding(bound)
    cfg = get_settings()
    if data.own:
        # The desktop never forwards the operator's text. Only start the silence guard.
        conversation = f"private:{bound.peer}"
        ttl = await shared_silence_guard.activate_silence(cfg.default_tenant_id, "qq", conversation)
        await persist_silence(db, cfg.default_tenant_id, "qq", conversation, ttl)
        result = "human_takeover_activated"
    else:
        if not data.text.strip():
            raise HTTPException(422, "Expected a customer message")
        event = VisibleMessage(
            display_name=data.display_name,
            kind="private",
            peer=bound.peer,
            sender=bound.peer,
            self_id=bound.self_id,
            message_id=data.message_id,
            text=data.text,
        )
        # Restrict this operator attestation to the single call. Never change global QQ IDs.
        local = cfg.model_copy(update={"qq_self_ids": bound.self_id, "qq_learn_private": False})
        reply = await uia_event(event, db, local)
        result = reply["status"] if isinstance(reply, dict) else reply.status
    if watch.grant == data.grant:
        watch.result = result
    return {"status": result}


class StudyPulse(BaseModel):
    view: Nonce | None = None
    kind: Literal["private", "group"] | None = None


class StudyPermission(Binding):
    aliases: str = Field(default="", max_length=500)


class StudyPage(Page):
    view: Nonce
    grant: Nonce


@router.post("/study/pulse")
async def study_pulse(data: StudyPulse, watch: Watch = Depends(current)):
    if (data.view, data.kind) != (
        watch.study_view,
        watch.study_kind,
    ) or monotonic() - watch.study_last > 12:
        watch.study_grant = None
        watch.aliases = ()
    watch.study_view, watch.study_kind = data.view, data.kind
    watch.study_last = monotonic()
    return {"grant": watch.study_grant}


@router.post("/study/start")
async def study_start(data: StudyPermission, watch: Watch = Depends(current)):
    cfg = get_settings()
    if (
        not cfg.learning_enabled
        or data.view != watch.study_view
        or monotonic() - watch.study_last > 8
    ):
        raise HTTPException(409, "View expired")
    check_binding(data)
    aliases = tuple(ids(data.aliases.replace("，", ",")))
    if watch.study_kind == "group":
        groups = ids(cfg.qq_allowed_group_ids)
        if (groups and data.peer not in groups) or len(aliases) < len(ids(cfg.qq_internal_ids)):
            raise HTTPException(403, "Check group and exclusions")
    elif watch.study_kind != "private" or (watch.binding and watch.binding.peer != data.peer):
        raise HTTPException(409, "Wrong conversation")
    watch.aliases = aliases
    watch.study_grant = uuid4().hex
    watch.pages = watch.created = 0
    return watch.status()


@router.post("/study/stop")
async def study_stop(watch: Watch = Depends(current)):
    watch.study_grant = None
    watch.aliases = ()
    return watch.status()


@router.post("/study/page")
async def study_page(
    data: StudyPage, watch: Watch = Depends(current), db: AsyncSession = Depends(get_db_session)
):
    if (data.view, data.kind, data.grant) != (
        watch.study_view,
        watch.study_kind,
        watch.study_grant,
    ) or monotonic() - watch.study_last > 8:
        raise HTTPException(409, "Inactive study")
    try:
        result = await extract(db, data, watch.aliases)
    except ValueError:
        raise HTTPException(403, "Excluded") from None
    watch.pages += 1
    watch.created += result["created"]
    return result
