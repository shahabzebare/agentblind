#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10,<3.13"
# dependencies = [
#   "rapidocr-onnxruntime>=1.3",
#   "pillow>=10.1",
#   "rapidfuzz>=3",
#   "keyring>=24",
# ]
# ///
"""AgentBlind screen guard: black out secrets in screenshots before the model sees them.

  screen_guard.py hook          stdin {"response": ...} -> stdout {"response", "names", "regions"}
  screen_guard.py test IMAGE    redact one image file (writes IMAGE.redacted.png) for checking
  screen_guard.py warmup        install dependencies and load the OCR model ahead of time

Text is read with RapidOCR (runs offline). A line is covered when it contains a
fuzzy match for a stored secret (tolerant of OCR mix-ups such as I/l/1 and O/0)
or, in strict mode, any long random-looking token.
"""

import base64
import importlib.util
import io
import json
import math
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import agentblind_common as bk  # noqa: E402

MIN_PIECE = 10
PAD = 4
READABLE = 0.5      # recognition confidence below this counts as "could not read"
WIDE = 20           # lines wider than WIDE x height are re-read in overlapping chunks
_CONFUSABLE = str.maketrans({
    "O": "0", "o": "0", "Q": "0", "D": "0", "I": "1", "l": "1", "i": "1", "|": "1",
    "!": "1", "L": "1", "S": "5", "s": "5", "Z": "2", "z": "2", "B": "8", "G": "6",
})
_SPLIT = re.compile(r"[\s:=,;'\"`<>()\[\]{}]+")
_SPLIT_STRICT = re.compile(r"[\s/?&#=:,;'\"`<>()\[\]{}|\\]+")  # URL parts checked one by one
_ENGINE = None


def engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _ENGINE = RapidOCR(text_score=0.0)  # keep every detected line; we judge scores ourselves
    return _ENGINE


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"\s+", "", s).translate(_CONFUSABLE).lower()


def entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def looks_random(token: str) -> bool:
    return (
        len(token) >= 20
        and any(c.isdigit() for c in token)
        and any(c.isalpha() for c in token)
        and entropy(token) >= 3.3
    )


def load_secrets(names) -> dict:
    """Read secret values from the keychain via the AgentBlind server module."""
    spec = importlib.util.spec_from_file_location("agentblind_server", ROOT / "server" / "agentblind.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = {}
    for name in names:
        try:
            value = mod.STORE.get(name)
        except Exception:
            value = None
        if value and len(value) >= 8:
            out[name] = norm(value)
    return out


def match_line(text: str, secrets: dict, strict: bool):
    """Return (secret name or 'possible secret', or None) for one OCR line."""
    from rapidfuzz import fuzz

    pieces = [text] + [t for t in _SPLIT.split(text) if len(t) >= MIN_PIECE]
    for piece in pieces:
        t = norm(piece)
        if len(t) < MIN_PIECE:
            continue
        for name, s in secrets.items():
            short, long_ = (t, s) if len(t) <= len(s) else (s, t)
            if len(short) < MIN_PIECE:
                continue
            cutoff = 80 if len(short) >= 16 else 88
            if fuzz.partial_ratio(short, long_, score_cutoff=cutoff):
                return name
    if strict and any(looks_random(t) for t in _SPLIT_STRICT.split(text)):
        return "possible secret"
    return None


def read_line(arr, box, text: str, score: float):
    """All readings of one detected line: the full pass plus overlapping chunks for long or
    low-confidence lines (the recogniser often drops very wide lines). Returns (texts, best)."""
    texts = [text] if text and score >= READABLE else []
    x0, y0 = int(min(p[0] for p in box)), int(min(p[1] for p in box))
    x1, y1 = int(max(p[0] for p in box)), int(max(p[1] for p in box))
    h = max(1, y1 - y0)
    best = score if text else 0.0
    if score < READABLE or not text or (x1 - x0) > WIDE * h:
        width, step, x = 24 * h, 18 * h, x0
        while True:
            crop = arr[max(0, y0 - 2):y1 + 2, max(0, x - 2):min(arr.shape[1], x + width + 2)]
            if crop.size:
                r, _ = engine()(crop, use_det=False, use_cls=False, use_rec=True)
                if r and r[0][0]:
                    best = max(best, r[0][1])
                    if r[0][1] >= READABLE * 0.8:
                        texts.append(r[0][0])
            if x + width >= x1:
                break
            x += step
    return texts, best


def redact_image(raw: bytes, secrets: dict, strict: bool):
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    img = Image.open(io.BytesIO(raw))
    fmt = (img.format or "PNG").upper()
    rgb = img.convert("RGB")
    arr = np.ascontiguousarray(np.array(rgb)[:, :, ::-1])  # RapidOCR expects BGR
    result, _ = engine()(arr)
    boxes, names = [], set()
    for box, text, score in result or []:
        texts, best = read_line(arr, box, text, score)
        hit = None
        for t in texts:
            hit = match_line(t, secrets, strict)
            if hit:
                break
        if not hit and strict and best < READABLE:
            hit = "possible secret"  # can't read it, so don't show it
        if hit:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            boxes.append((min(xs) - PAD, min(ys) - PAD, max(xs) + PAD, max(ys) + PAD))
            names.add(hit)
    if not boxes:
        return None, set(), 0
    img = rgb
    draw = ImageDraw.Draw(img)
    for x0, y0, x1, y1 in boxes:
        draw.rectangle((x0, y0, x1, y1), fill="black")
        h = int(y1 - y0)
        if h >= 14:
            try:
                font = ImageFont.load_default(size=max(10, min(h - 6, 16)))
            except TypeError:
                font = ImageFont.load_default()
            draw.text((x0 + 4, y0 + 2), "hidden by AgentBlind", fill="white", font=font)
    buf = io.BytesIO()
    if fmt in ("JPEG", "JPG"):
        img.save(buf, "JPEG", quality=90)
    elif fmt == "WEBP":
        img.save(buf, "WEBP", quality=90)
    else:
        img.save(buf, "PNG")
    return buf.getvalue(), names, len(boxes)


def image_slots(obj):
    """Yield (container, key) for every base64 image in an MCP/Anthropic-style result."""
    if isinstance(obj, dict):
        if obj.get("type") == "image":
            if isinstance(obj.get("data"), str):
                yield obj, "data"
            src = obj.get("source")
            if isinstance(src, dict) and isinstance(src.get("data"), str):
                yield src, "data"
        for v in obj.values():
            yield from image_slots(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from image_slots(v)


def watched_names(data: dict) -> list:
    mode = bk.screen_guard_mode()
    if mode == "always":
        return sorted(data["secrets"])
    return bk.recent_exposures(data)


def run_hook() -> int:
    payload = json.load(sys.stdin)
    response = payload["response"]
    data = bk.load_index()
    secrets = load_secrets(watched_names(data))
    strict = os.environ.get("AGENTBLIND_SCREEN_STRICT", "on").lower() not in ("0", "off", "false", "no")
    names, regions = set(), 0
    for container, key in list(image_slots(response)):
        raw = base64.b64decode(container[key])
        new, found, n = redact_image(raw, secrets, strict)
        if new is not None:
            container[key] = base64.b64encode(new).decode("ascii")
            names |= found
            regions += n
    json.dump({"response": response, "names": sorted(names), "regions": regions}, sys.stdout)
    return 0


def run_test(path: str) -> int:
    data = bk.load_index()
    secrets = load_secrets(sorted(data["secrets"]))
    raw = Path(path).read_bytes()
    t = time.time()
    new, found, n = redact_image(raw, secrets, strict=True)
    took = time.time() - t
    if new is None:
        print(f"Nothing to hide ({took:.1f}s, checked {len(secrets)} secret(s)).")
        return 0
    out = Path(path).with_suffix(".redacted.png")
    from PIL import Image

    Image.open(io.BytesIO(new)).save(out)
    print(f"Covered {n} region(s) showing: {', '.join(sorted(found))} ({took:.1f}s). Saved {out}")
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "hook":
        return run_hook()
    if mode == "test" and len(sys.argv) > 2:
        return run_test(sys.argv[2])
    if mode == "warmup":
        engine()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
