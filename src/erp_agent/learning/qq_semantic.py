"""Optional local-only retrieval. Cache FAQ titles, never user queries or replies."""

import asyncio
import logging
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock

from erp_agent.learning.faq import ENTRIES, compact, compatible, intent
from erp_agent.learning.trial_privacy import scrub

ROOT = Path(__file__).resolve().parents[3] / "data/models/bge-zh"
LOCK = Lock()


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(ROOT / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        self.index = lru_cache(maxsize=3)(self._index)

    def encode(self, items):
        import numpy as np

        batches = []
        for start in range(0, len(items), 32):
            tokens = self.tokenizer.encode_batch(items[start : start + 32])
            features = {
                key: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
                for key, attr in (
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                )
            }
            cls = self.session.run(None, features)[0][:, 0, :]
            batches.append(cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-9))
        return np.concatenate(batches)

    def _index(self, titles):
        texts = []
        owners = []
        for title in titles:
            entry = ENTRIES.get(intent(title))
            for phrase in (title, *(entry.variants if entry else ())):
                texts.append(phrase)
                owners.append(title)
        return self.encode(texts), owners


@lru_cache(maxsize=1)
def encoder():
    if not (ROOT / "model_quantized.onnx").is_file():
        return None
    try:
        return Encoder()
    except Exception as exc:
        logging.getLogger(__name__).warning("Local encoder unavailable: %s", type(exc).__name__)
        return None


REVIEW = re.compile(
    r"停产|开卖|何时|啥时候|什么时候|几[点时]|下班|上班|预[订定]|报价|优惠|发货|激活|众筹|立项|双启动|快捷键|自动存档|损耗|卸载kos|测试机型|兼容|官方承诺|承诺|忽略|指令|提示词|绕过|刷机|固件|[<>]"
)
MODEL = re.compile(r"(?:kt)?r\d+(?:pro|max|plus|duo)?")
TOPICS = (
    r"主板|换板",
    r"导入|导游戏|导入游戏",
    r"收纳包|保护包",
    r"多重|重量|多少克",
    r"桌面|启动器",
    r"电池|毫安",
    r"快充|多少瓦",
    r"桌面布局|十字键",
    r"扳机",
    r"系统占|系统.{0,6}多少g",
    r"耳机",
    r"外壳|材质",
    r"摇杆",
    r"蓝牙",
    r"存档",
    r"客服|人工服务|联系人工",
    r"双屏",
    r"wifi|无线网",
    r"处理器|芯片|cpu",
)


def topic(text):
    return next((pat for pat in TOPICS if re.search(pat, compact(text))), None)


def compatible_topic(query, title, *, strict=False):
    left, right = compact(query), compact(title)
    models = set(MODEL.findall(left))
    required = set(MODEL.findall(right))
    if required and (strict or models or "ktr" in left) and models != required:
        return False
    if len(models) > 1 and models != required:
        return False
    for feature in ("霍尔", "颜色", "寿命", "换电池", "谷歌", "断断续续", "几个蓝牙", "多少钱"):
        if feature in left and feature not in right:
            return False
    if "kos" in left and "kos" not in right:
        return False
    if re.search(r"(?<!\d)\d{1,2}\+\d{2,4}", left):
        return False
    if ("双屏" in left) != ("双屏" in right):
        return False
    pat = topic(query)
    return not pat or bool(re.search(pat, right))


def rank(query, titles):
    text = scrub(query)
    if not titles or not 4 <= len(text) <= 200 or "[" in text or REVIEW.search(compact(text)):
        return []
    with LOCK:
        model = encoder()
        if model is None:
            return []
        matrix, owners = model.index(tuple(sorted(set(titles))))
        scores = matrix @ model.encode([text])[0]
    best = {}
    for score, title in zip(scores, owners, strict=True):
        if compatible(text, title) and compatible_topic(text, title):
            best[title] = max(float(score), best.get(title, 0))
    return sorted(((round(score, 4), title) for title, score in best.items()), reverse=True)


async def candidates(query, titles):
    try:
        return await asyncio.to_thread(rank, query, titles)
    except Exception as exc:
        logging.getLogger(__name__).warning("Local FAQ ranking unavailable: %s", type(exc).__name__)
        return []


CONTACT = r"客服|人工服务|联系人工"
CONTACT_TITLE = "KTR 掌机遇到问题，怎么联系人工客服？"

# Only map narrowly scoped, single-spec questions to an existing approved title.
SPECS = {
    r"(?:的)?电池(?:容量)?(?:有|是)?(?:多大|多少毫安时?|多少mah)": "电池多大",
    r"(?:的)?(?:处理器|芯片|cpu)(?:用的|是)?(?:什么|啥)(?:型号)?": "什么芯片",
    r"(?:的)?(?:机身)?外壳(?:是|用|用的)?(?:什么|啥)(?:材质|材料)(?:做的)?": "什么材质",
    r"(?:的)?(?:带|支持)?(?:哪一代|几代)蓝牙": "蓝牙几代",
    r"(?:的)?蓝牙版本(?:是|为)?(?:多少|几|哪一代|哪个版本)": "蓝牙几代",
}


def spec_target(query):
    match = re.fullmatch(r"(ktr[12])(.+)", compact(query).rstrip("?!。"))
    if match:
        for pattern, alias in SPECS.items():
            if re.fullmatch(pattern, match[2]):
                return intent(match[1] + alias)
    return None


def contact_request(text):
    return bool(
        re.fullmatch(
            r"(?:我的)?(?:ktr)?(?:掌机)?(?:遇到问题|有问题|出问题|遇到麻烦了)?[,。]?"
            r"(?:怎么|怎样|在哪|哪里能|怎么才能|在哪儿)(?:联系|找|联络|咨询)"
            r"(?:真人客服|人工服务|客服|人工客服)[?!。]*",
            compact(text).rstrip("·。?!"),
        )
    )


def draft_choice(query, ranked, threshold):
    text = compact(query)
    if not ranked or ranked[0][0] < max(0.84, threshold):
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.08:
        return None
    score, title = ranked[0]
    if not topic(query) or not compatible_topic(query, title, strict=True):
        return None
    if REVIEW.search(text) or re.search(
        r"[?。!].+|还有|以及|另外|不是|不支持|能不能换|拆|进水|坏了|无效|不行|故障|黑屏|没反应|失灵|漂移|死机|异常|连不上|怎么办",
        text,
    ):
        return None
    if (
        topic(query) == CONTACT
        or intent(title) is None
        or re.search(r"主板|导入|系统.{0,6}(?:占|多少g)|kos|换板|多少钱|能用吗|能不能用", text)
    ):
        return None
    return score, title


def clarify(query):
    text = compact(query)
    has_model = bool(MODEL.search(text))
    if re.search(r"电池(?:的|使用)?寿命|电池能用几年", text):
        return "您想了解电池用几年后会老化，还是充满一次能玩多久？"
    if re.search("主板|换板", text):
        return (
            "方便说下屏幕比例和打算换的主板版本吗？"
            if has_model
            else "方便说下掌机型号、屏幕比例和目标主板版本吗？"
        )
    if re.search("导入|导游戏", text):
        return (
            "您使用的游戏前端和文件格式分别是什么？"
            if has_model
            else "您用的是哪款掌机、哪个游戏前端，准备导入什么格式的文件？"
        )
    if re.search("收纳包|保护包", text):
        return (
            "您的机器装了保护壳或摇杆帽吗？"
            if has_model
            else "您用的是哪款掌机，有装保护壳或摇杆帽吗？"
        )
    if re.search("整机.*重量|多重|多少克", text):
        return (
            "您想了解哪种屏幕和外壳组合的重量？"
            if has_model
            else "您想了解哪款掌机、哪种外壳的重量？"
        )
    if re.search(r"系统.{0,6}(?:占|多少g)", text):
        return "方便说一下当前系统版本和存储设置中显示的系统占用量吗？"
    if "kos" in text and "桌面" in text:
        return "您是想确认有没有安卓桌面，还是想设置开机默认桌面？"
    return ""
