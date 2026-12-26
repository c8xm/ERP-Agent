"""Opt in to two bounded replies for the previously verified trial friend."""

import asyncio
import json
import re
import secrets
import string
import time

from nap_trial import LAB, configuration, make_app

from erp_agent.channels.ingestion import ids
from erp_agent.channels.smart_friend import catalog
from erp_agent.core.config import get_settings
from erp_agent.db.session import get_session_factory


async def arm():
    folder = LAB / "friend-test"
    path = folder / "grant.json"
    old = json.loads(path.read_text(encoding="utf8"))
    now = int(time.time())
    if old.get("mode") == "smart":
        raise ValueError("Already armed. Do not replay.")
    if old["account"] != configuration().account or now < old["until"]:
        raise ValueError("Check trial account or prior expiry")
    if not re.fullmatch("[A-Z]{6}", old["code"]) or not re.fullmatch(r"[1-9]\d{4,11}", old["peer"]):
        raise ValueError("Invalid scope")
    if not re.fullmatch(
        r"acknowledged:-?[1-9]\d*", (folder / (old["code"] + ".result")).read_text()
    ):
        raise ValueError("Missing previous test receipt")
    make_app(doubao=True)
    cfg = get_settings()
    if old["peer"] == old["account"] or any(
        old["peer"] in ids(value)
        for value in (cfg.qq_internal_ids, cfg.qq_system_ids, cfg.qq_staff_ids, cfg.qq_self_ids)
    ):
        raise ValueError("Excluded")
    async with get_session_factory()() as db:
        docs = await catalog(db)
    if not docs:
        raise ValueError("No approved answers")
    code = "".join(secrets.choice(string.ascii_uppercase) for _ in range(6))
    if code == old["code"] or any(folder.glob(code + "*")):
        raise ValueError("Code collision")
    grant = dict(
        account=old["account"],
        peer=old["peer"],
        code=code,
        mode="smart",
        start=now,
        until=now + 1800,
        answers={key: item["answer"] for key, item in docs.items()},
    )
    temp = path.with_suffix(".new")
    with temp.open("x", encoding="utf8") as f:
        json.dump(grant, f, ensure_ascii=False)
    temp.replace(path)
    print(code, len(docs), time.strftime("%H:%M:%S", time.localtime(grant["until"])))


if __name__ == "__main__":
    asyncio.run(arm())
