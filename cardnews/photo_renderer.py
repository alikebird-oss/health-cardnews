"""사진형 카드 렌더러: 표지(사진 + 아래 제목), 항목(위 사진 + 크림 패널), 맺음(크림 배경)."""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw

from .imagegen import photo_dir
from .renderer import (LINE, RenderResult, _draw_lines, _font, _load_background, _save, drawable,
                       fit_text, last_card_lines)

CREAM = (250, 246, 238)
SOLID = (217, 210, 195)
TEXT = (34, 34, 34)
SUB = (88, 88, 88)
YELLOW = (242, 201, 76)
WHITE = (255, 255, 255)
PHOTO_RATIO = 0.58
PAD = 64
# (진한 색, 연한 색) — 항목 순서대로 돌아가며 쓴다
PALETTE = [("#3B7A3A", "#E3EFD8"), ("#9A6B1F", "#F5E9D3"), ("#9B2C5A", "#F6E1EA"),
           ("#2D6A8E", "#DDEBF3"), ("#6B4FA0", "#E9E3F5")]


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _labels(post) -> tuple[str, str]:
    """음식 주제는 '핵심 성분/섭취 TIP', 그 밖의 주제는 '핵심 키워드/실천 TIP'."""
    if post.category == "음식·영양제":
        return "핵심 성분", "섭취 TIP"
    return "핵심 키워드", "실천 TIP"


def _split_digits(text: str) -> list[tuple[str, bool]]:
    parts = [(m, bool(re.fullmatch(r"\d+", m))) for m in re.split(r"(\d+)", text) if m]
    return parts or [(text, False)]


def _photo(post, name: str, pool, settings, size) -> Image.Image:
    img = None
    if name:
        img = _load_background(photo_dir(settings, post.id) / name, size)
    if img is None and pool is not None:
        picked = pool.pick()
        if picked is not None:
            img = _load_background(picked, size)
    return img if img is not None else Image.new("RGB", size, SOLID)


def _page_label(img: Image.Image, n: int, total: int, settings) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    f = _font(settings.font_bold, 30)
    label = f"{n} / {total}"
    w = int(f.getlength(label)) + 40
    x1 = img.width - PAD
    d.rounded_rectangle((x1 - w, PAD - 10, x1, PAD + 42), radius=26, fill=(0, 0, 0, 110))
    d.text((x1 - w + 20, PAD - 2), label, font=f, fill=WHITE)


def _cover(post, pool, settings, total: int) -> Image.Image:
    W, H = settings.card_size
    img = _photo(post, post.cover_photo, pool, settings, (W, H)).convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    top = int(H * 0.42)
    for yy in range(top, H):  # 위는 투명, 아래로 갈수록 어둡게
        sd.line([(0, yy), (W, yy)], fill=(0, 0, 0, int(170 * ((yy - top) / (H - top)) ** 0.8)))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    bold, regular = settings.font_bold, settings.font_regular
    max_w = W - 2 * PAD
    lines, f = fit_text(post.title or post.topic, bold, max_w, int(H * 0.30), 96, 60)
    step = int(f.size * LINE)
    y = H - PAD - len(lines) * step
    cf = _font(regular, 32)
    d.ellipse((PAD, y - 62, PAD + 16, y - 46), fill=YELLOW)
    d.text((PAD + 28, y - 74), drawable(settings.channel_name, cf), font=cf, fill=WHITE)
    for line in lines:
        x = PAD
        for part, is_num in _split_digits(line):
            d.text((x, y), part, font=f, fill=YELLOW if is_num else WHITE)
            x += f.getlength(part)
        y += step
    _page_label(img, 1, total, settings)
    return img


def _item(post, i: int, card, pool, settings, total: int) -> Image.Image:
    W, H = settings.card_size
    dark, light = (_rgb(c) for c in PALETTE[i % len(PALETTE)])
    ph = int(H * PHOTO_RATIO)
    img = Image.new("RGBA", (W, H), CREAM + (255,))
    img.paste(_photo(post, card.photo, pool, settings, (W, ph)), (0, 0))
    d = ImageDraw.Draw(img)
    bold, regular = settings.font_bold, settings.font_regular
    x, y = PAD, ph + 48
    # 1행: 번호 배지 + 항목명 + 핵심 성분 알약
    d.ellipse((x, y, x + 64, y + 64), fill=dark)
    nf = _font(bold, 30)
    num = f"{i + 1:02d}"
    d.text((x + 32 - nf.getlength(num) / 2, y + 14), num, font=nf, fill=WHITE)
    pill_w = 0
    if card.key_term:
        pf, pb = _font(regular, 28), _font(bold, 28)
        label, term = _labels(post)[0] + " ", drawable(card.key_term, pb)
        pill_w = int(pf.getlength(label) + pb.getlength(term)) + 48
        px = W - PAD - pill_w
        d.rounded_rectangle((px, y + 6, W - PAD, y + 58), radius=26, fill=light)
        d.text((px + 24, y + 16), label, font=pf, fill=SUB)
        d.text((px + 24 + pf.getlength(label), y + 16), term, font=pb, fill=dark)
    head_w = W - PAD - (x + 88) - (pill_w + 24 if pill_w else 0)
    hl, hf = fit_text(card.heading, bold, head_w, 70, 60, 40)
    d.text((x + 88, y + 32 - hf.size * 0.62), hl[0], font=hf, fill=TEXT)
    # 2행: 근거
    tip_h = 96 if card.tip else 0
    body_top = y + 96
    body_bottom = H - PAD - (tip_h + 28 if tip_h else 0)
    bl, bf = fit_text(card.body, regular, W - 2 * PAD, body_bottom - body_top, 40, 30)
    _draw_lines(d, bl, bf, x, body_top, (60, 60, 60))
    # 맨 아래: 섭취 TIP 띠
    if card.tip:
        top = H - PAD - tip_h
        d.rounded_rectangle((PAD, top, W - PAD, H - PAD), radius=20, fill=light)
        tf = _font(bold, 28)
        tag = _labels(post)[1]
        tw = int(tf.getlength(tag)) + 36
        d.rounded_rectangle((PAD + 24, top + 26, PAD + 24 + tw, top + 70), radius=22, fill=dark)
        d.text((PAD + 42, top + 32), tag, font=tf, fill=WHITE)
        tl, tlf = fit_text(card.tip, regular, W - 2 * PAD - tw - 72, 48, 32, 24)
        d.text((PAD + 48 + tw, top + 48 - tlf.size * 0.62), tl[0], font=tlf, fill=TEXT)
    _page_label(img, i + 2, total, settings)
    return img


def _closing(post, settings, total: int) -> Image.Image:
    W, H = settings.card_size
    img = Image.new("RGBA", (W, H), CREAM + (255,))
    d = ImageDraw.Draw(img)
    bold, regular = settings.font_bold, settings.font_regular
    lines = last_card_lines(post)
    max_w = W - 2 * PAD
    y = PAD + 140
    tl, tf = fit_text(lines[0], bold, max_w, 260, 68, 44)
    y = _draw_lines(d, tl, tf, PAD, y, TEXT) + 50
    rest = lines[1:-1]
    if rest:
        rl, rf = fit_text("\n".join(rest), regular, max_w, 420, 38, 28)
        y = _draw_lines(d, rl, rf, PAD, y, SUB) + 30
    dl, df = fit_text(lines[-1], regular, max_w, H - PAD - y, 34, 26)
    _draw_lines(d, dl, df, PAD, max(y, H - PAD - len(dl) * int(df.size * LINE)), SUB)
    _page_label(img, total, total, settings)
    return img


def render_photo_post(post, pool, settings, out_dir: Path) -> RenderResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    total = len(post.cards) + 2
    images = [_cover(post, pool, settings, total)]
    images += [_item(post, i, c, pool, settings, total) for i, c in enumerate(post.cards)]
    images.append(_closing(post, settings, total))
    files = []
    for n, img in enumerate(images, start=1):
        files.append(out_dir / f"card_{n:02d}.jpg")
        _save(img, files[-1])
    return RenderResult(files=files, background=None, used_fallback=False)
