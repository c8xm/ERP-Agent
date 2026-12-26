"""Manual source audit for exact question and answer revisions. Never infer from a URL alone."""

import hashlib
from collections import Counter
from pathlib import Path

from erp_agent.learning.faq import identity
from erp_agent.learning.pii_redactor import redact_pii
from erp_agent.learning.pipeline import reusable

R1 = "https://ktpocket.com/detail/1"
R2 = ["https://ktpocket.com/d/6", "https://ktpocket.com/detail/7"]
SOURCES = {"1": [R1], "2": R2, "12": [R1, *R2]}
CHECKED = {}
for line in Path(__file__).with_suffix(".txt").read_text(encoding="utf-8").splitlines():
    source, title, digest = line.split("|")
    CHECKED[title] = (source, digest)


def assess(row):
    def hold(why):
        return {
            "group": "单独核实"
            if row.answer.strip() and (row.note or "").startswith("日常咨询")
            else "其他待审",
            "reason": why,
            "links": [],
        }

    if not row.answer.strip():
        return hold("尚无答案")
    if "故障案例" in row.sources:
        return hold("个案须逐条审核")
    if row.question in CHECKED:
        code, stamp = CHECKED[row.question]
        if hashlib.sha256(row.answer.encode()).hexdigest()[:24] != stamp:
            return hold("答案与已核对版本不同")
        if (
            not reusable(row.question, row.answer)
            or redact_pii(row.question + row.answer).redaction_count
        ):
            return hold("需复核脱敏或知识范围")
        if code in SOURCES:
            return {
                "group": "KTPocket 官网",
                "reason": "仅适用于商品页所列版本和选项",
                "links": SOURCES[code],
            }
        product = {"11183305": "accessibility/android", "2651367": "googleplay"}.get(
            code, "android"
        )
        return {
            "group": "Android 通用",
            "reason": "Google 帮助支持通用操作，具体菜单随系统版本变化",
            "links": [f"https://support.google.com/{product}/answer/{code}?hl=zh-Hans"],
        }
    label = " ".join(row.sources)
    if "实机" in label:
        return hold("需用相应机型、游戏或模拟器复现")
    if "历史群聊" in label:
        return hold("群友经验或追问话术，缺少厂商结论")
    if "安卓" in label:
        return hold("通用资料未完整覆盖操作细节或适用条件")
    if "评测" in label or "交叉核对" in label or "两代机型" in label:
        return hold("涉及评测参数，需厂商规格表确认")
    return hold("选购建议、推断或缺少直接依据")


def assess_all(rows):
    counts = Counter(identity(r.question) for r in rows)
    return {
        r.id: assess(r)
        if counts[identity(r.question)] == 1
        else {
            "group": "单独核实"
            if r.answer.strip() and (r.note or "").startswith("日常咨询")
            else "其他待审",
            "reason": "同题有多个版本，请逐条核对",
            "links": [],
        }
        for r in rows
    }
