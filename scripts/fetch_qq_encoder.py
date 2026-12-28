"""Explicit, pinned download for local-only Chinese FAQ retrieval."""

import hashlib
from pathlib import Path

import httpx

BASE = "https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781/"
ROOT = Path(__file__).resolve().parents[1] / "data/models/bge-zh"
FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}


def main():
    ROOT.mkdir(exist_ok=True, parents=True)
    for name, expected in FILES.items():
        target = ROOT / Path(name).name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        response = httpx.get(BASE + name, timeout=90, follow_redirects=True)
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {name}")
        temp = target.with_suffix(".part")
        temp.write_bytes(response.content)
        temp.replace(target)


if __name__ == "__main__":
    main()
