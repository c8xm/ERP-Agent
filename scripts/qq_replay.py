"""Local M51 evaluation. Optional gap staging writes only fixed, blank questions."""

import argparse
import asyncio
import json
from collections import Counter
from types import SimpleNamespace

from erp_agent.channels.approved_reply import blocked, choose_document, normalized
from erp_agent.learning.faq import identity
from erp_agent.learning.qq_gaps import stage
from erp_agent.learning.qq_semantic import candidates, contact_request, encoder
from erp_agent.learning.trial_privacy import scrub

if __package__:
    from scripts.ktr_audit import OUT, snapshot
else:
    from ktr_audit import OUT, snapshot


async def main(apply):
    if encoder() is None:
        raise RuntimeError("Install local model first")
    rows, live = snapshot()
    samples = json.loads((OUT / "m50-sample.json").read_text(encoding="utf8"))
    drafts = [
        (r.question, r.answer)
        for r in rows
        if r.status == "pending" and r.answer and r.note.startswith("日常咨询")
    ]
    lines = [
        "# M51 本地检索回放",
        "",
        "首位相关仅反映主题。草稿模拟使用同一批开发样本，未调豆包，不发送。",
        "",
    ]
    for label, items in [("正式库", list(live)), ("模拟加入日常草稿", [*live, *drafts])]:
        docs = [SimpleNamespace(title=t, content=a, id=str(i)) for i, (t, a) in enumerate(items)]
        counts = Counter()
        lines.append(f"## {label}（{len(items)} 条）")
        for group, raw, target in samples:
            query = scrub(raw)
            pick = None
            top = None
            if (
                (not blocked(query) or contact_request(query))
                and 4 <= len(query) <= 200
                and "\n" not in query
            ):
                ranked = await candidates(normalized(query), [d.title for d in docs])
                if ranked and ranked[0][0] >= 0.65:
                    top = ranked[0]
                pick = await choose_document(docs, "nap-trial", normalized(query), False)
            if target:
                counts[group + "有标注"] += 1
                if top and identity(top[1]) == identity(target):
                    counts[group + "相关"] += 1
            else:
                counts["无答案"] += 1
            if pick and pick.document:
                counts[
                    "正确原文"
                    if target and identity(docs[int(pick.document)].title) == identity(target)
                    else "错误原文"
                ] += 1
            elif pick and pick.answer:
                counts["澄清"] += 1
            lines.extend(
                [
                    "",
                    f"### {group} · {query}",
                    "",
                    "标注　" + (target or "无对应知识"),
                    "",
                    "候选　" + (f"{top[1]}（{top[0]}）" if top else "未召回"),
                    "",
                    "知识或澄清草稿　"
                    + (pick.answer if pick and pick.answer else "无，需人工复核"),
                ]
            )
        print(label, len(items), dict(counts))
    (OUT / "m51-replay.md").write_text("\n".join(lines), encoding="utf8")
    if apply:
        if __package__:
            from scripts.nap_trial import make_app
        else:
            from nap_trial import make_app
        from erp_agent.db.session import get_engine, get_session_factory

        make_app()
        async with get_session_factory()() as db:
            print("gaps", await stage(db, [text for _, text, target in samples if not target]))
        await get_engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-gaps", action="store_true")
    asyncio.run(main(parser.parse_args().stage_gaps))
