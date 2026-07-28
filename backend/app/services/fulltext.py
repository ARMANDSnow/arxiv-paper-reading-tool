from __future__ import annotations

import re


def normalize_fulltext(text: str) -> str:
    lines = [
        re.sub(r"[ \t]+", " ", line).strip()
        for line in text.replace("\r", "\n").splitlines()
    ]
    return "\n".join(line for line in lines if line).strip()
