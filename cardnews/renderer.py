"""카드 렌더러: 글씨는 항상 템플릿이 그린다. 배경은 풀 이미지 또는 그라데이션."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .models import strip_bold
from .safety import DISCLAIMER

LINE = 1.45
EDGE_CROP = 0.04
MARGIN = 64
PAD = 56
TEXT = (34, 34, 34)
SUB = (90, 90, 90)
CLOSING_TITLE = "도움이 되셨다면 저장하고 공유해 주세요"


@dataclass
class RenderResult:
    files: list[Path]
    background: str | None
    used_fallback: bool


@lru_cache(maxsize=64)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError as e:
        raise FileNotFoundError(f"폰트 파일을 찾을 수 없습니다: {path}") from e


_NOTDEF_PROBE = "\U000F0000"  # 어떤 폰트에도 없는 문자 → '없는 글자' 모양(네모)의 기준
_ZERO_WIDTH = {"\ufe0f", "\ufe0e", "\u200d"}  # 이모지 조합용 보이지 않는 문자


@lru_cache(maxsize=4096)
def _has_glyph(font_path: str, ch: str) -> bool:
    font = _font(font_path, 40)
    return bytes(font.getmask(ch)) != bytes(font.getmask(_NOTDEF_PROBE))


def drawable(text: str, font: ImageFont.FreeTypeFont) -> str:
    """폰트에 없는 글자(이모지 등)를 빼서 카드에 네모(□)가 찍히지 않게 한다."""
    path = font.path
    kept = "".join(ch for ch in text
                   if ch not in _ZERO_WIDTH and (ch.isspace() or _has_glyph(path, ch)))
    lines = [" ".join(line.split()) for line in kept.split("\n")]
    return "\n".join(lines).strip()


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}" if line else word
            if font.getlength(cand) <= max_width:
                line = cand
                continue
            if line:
                lines.append(line)
            line = ""
            for ch in word:
                if font.getlength(line + ch) <= max_width:
                    line += ch
                else:
                    lines.append(line)
                    line = ch
        lines.append(line)
    return [l for l in lines if l] or [""]


def fit_text(text: str, font_path: str, max_width: int, max_height: int, start_size: int,
             min_size: int) -> tuple[list[str], ImageFont.FreeTypeFont]:
    text = drawable(text, _font(font_path, start_size))
    size = start_size
    while True:
        font = _font(font_path, size)
        lines = wrap_text(text, font, max_width)
        if len(lines) * size * LINE <= max_height:
            return lines, font
        if size <= min_size:
            break
        size = max(min_size, size - 2)
    font = _font(font_path, min_size)
    keep = max(1, int(max_height // (min_size * LINE)))
    lines = lines[:keep]
    last = lines[-1]
    while last and font.getlength(last + "…") > max_width:
        last = last[:-1]
    lines[-1] = last.rstrip() + "…"
    return lines, font


def _hex(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _gradient(size, accent) -> Image.Image:
    w, h = size
    top = tuple(int(a * 0.25 + 255 * 0.75) for a in accent)
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] * (1 - t) + 255 * t) for i in range(3)))
    return img


def _load_background(path: Path, size) -> Image.Image | None:
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            dx, dy = int(w * EDGE_CROP), int(h * EDGE_CROP)
            im = im.crop((dx, dy, w - dx, h - dy))
            return ImageOps.fit(im, size, Image.LANCZOS)
    except Exception:
        return None


def _panel(base: Image.Image, box, alpha=232) -> Image.Image:
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(box, radius=36, fill=(255, 255, 255, alpha))
    return Image.alpha_composite(base.convert("RGBA"), overlay)


def _draw_lines(d, lines, font, x, y, fill) -> int:
    step = int(font.size * LINE)
    for line in lines:
        d.text((x, y), line, font=font, fill=fill)
        y += step
    return y


def last_card_lines(post) -> list[str]:
    lines = [CLOSING_TITLE]
    if post.sources:
        lines.append("참고 자료")
        lines += [f"· {s}" for s in post.sources[:3]]
    lines.append(DISCLAIMER)
    return lines


def _save(img: Image.Image, path: Path) -> None:
    img.convert("RGB").save(path, "JPEG", quality=92, optimize=True)


def render_post(post, pool, settings, out_dir: Path) -> RenderResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    size = tuple(settings.card_size)
    W, H = size
    accent = _hex(settings.accent_color)
    bold, regular = settings.font_bold, settings.font_regular
    text_w = W - 2 * (MARGIN + PAD)

    bg_path = pool.pick() if pool is not None else None
    bg = _load_background(bg_path, size) if bg_path else None
    used_fallback = bg is None
    if bg is None:
        bg = _gradient(size, accent)
    elif pool is not None:
        pool.mark_used(bg_path.name)

    total = len(post.cards) + 2
    files: list[Path] = []

    def page_label(d, n):
        f = _font(bold, 30)
        label = f"{n} / {total}"
        d.text((W - MARGIN - PAD - f.getlength(label), MARGIN + PAD - 4), label, font=f, fill=accent)

    # 표지
    img = _panel(bg, (MARGIN, 660, W - MARGIN, H - MARGIN))
    d = ImageDraw.Draw(img)
    x, y = MARGIN + PAD, 660 + PAD
    d.text((x, y), post.category, font=_font(bold, 36), fill=accent)
    y += 70
    lines, f = fit_text(strip_bold(post.title or post.topic), bold, text_w, H - MARGIN - PAD - y - 60, 88, 52)
    _draw_lines(d, lines, f, x, y, TEXT)
    d.text((x, H - MARGIN - PAD - 34), "옆으로 넘겨 보세요 →", font=_font(regular, 32), fill=SUB)
    files.append(out_dir / "card_01.jpg")
    _save(img, files[-1])

    # 본문
    for i, card in enumerate(post.cards, start=2):
        x, y0 = MARGIN + PAD, MARGIN + PAD + 60
        h_lines, hf = fit_text(card.heading, bold, text_w, 280, 76, 48)
        bar_y = y0 + len(h_lines) * int(hf.size * LINE) + 16
        body_y = bar_y + 60
        b_lines, bf = fit_text(card.body, regular, text_w, H - MARGIN - PAD - body_y, 56, 34)
        body_end = body_y + len(b_lines) * int(bf.size * LINE)
        panel_bottom = min(H - MARGIN, max(MARGIN + 760, body_end + PAD))
        img = _panel(bg, (MARGIN, MARGIN, W - MARGIN, panel_bottom))
        d = ImageDraw.Draw(img)
        page_label(d, i)
        _draw_lines(d, h_lines, hf, x, y0, TEXT)
        d.rectangle((x, bar_y, x + 96, bar_y + 10), fill=accent)
        _draw_lines(d, b_lines, bf, x, body_y, TEXT)
        files.append(out_dir / f"card_{i:02d}.jpg")
        _save(img, files[-1])

    # 마무리
    img = _panel(bg, (MARGIN, MARGIN, W - MARGIN, H - MARGIN))
    d = ImageDraw.Draw(img)
    page_label(d, total)
    x, y = MARGIN + PAD, MARGIN + PAD + 80
    lines, f = fit_text(CLOSING_TITLE, bold, text_w, 260, 68, 44)
    y = _draw_lines(d, lines, f, x, y, TEXT) + 50
    rest = last_card_lines(post)[1:-1]
    if rest:
        lines, f = fit_text("\n".join(rest), regular, text_w, 420, 38, 28)
        y = _draw_lines(d, lines, f, x, y, SUB) + 30
    lines, f = fit_text(DISCLAIMER, regular, text_w, H - MARGIN - PAD - y, 36, 26)
    _draw_lines(d, lines, f, x, max(y, H - MARGIN - PAD - len(lines) * int(f.size * LINE)), SUB)
    files.append(out_dir / f"card_{total:02d}.jpg")
    _save(img, files[-1])

    return RenderResult(files=files, background=None if used_fallback else bg_path.name,
                        used_fallback=used_fallback)


SINGLE_POINTS = 3


def single_card_lines(post) -> list[str]:
    heads = [strip_bold(p) for p in post.points] or [c.heading for c in post.cards]
    return [strip_bold(post.title or post.topic), *[f"· {h}" for h in heads[:SINGLE_POINTS]], DISCLAIMER]


def _prepare(out_dir: Path, pool, settings):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    size = tuple(settings.card_size)
    bg_path = pool.pick() if pool is not None else None
    bg = _load_background(bg_path, size) if bg_path else None
    used_fallback = bg is None
    if bg is None:
        bg = _gradient(size, _hex(settings.accent_color))
    elif pool is not None:
        pool.mark_used(bg_path.name)
    return out_dir, bg, bg_path, used_fallback


def render_single(post, pool, settings, out_dir: Path) -> RenderResult:
    """1장짜리 게시물: 제목 + 핵심 3줄 + 안전 문구."""
    out_dir, bg, bg_path, used_fallback = _prepare(out_dir, pool, settings)
    W, H = tuple(settings.card_size)
    accent = _hex(settings.accent_color)
    bold, regular = settings.font_bold, settings.font_regular
    text_w = W - 2 * (MARGIN + PAD)
    top = 300
    img = _panel(bg, (MARGIN, top, W - MARGIN, H - MARGIN))
    d = ImageDraw.Draw(img)
    x, y = MARGIN + PAD, top + PAD
    d.text((x, y), post.category, font=_font(bold, 34), fill=accent)
    y += 64
    lines, f = fit_text(strip_bold(post.title or post.topic), bold, text_w, 260, 76, 48)
    y = _draw_lines(d, lines, f, x, y, TEXT) + 16
    d.rectangle((x, y, x + 96, y + 10), fill=accent)
    y += 50
    points = single_card_lines(post)[1:-1]
    disc_lines, disc_font = fit_text(DISCLAIMER, regular, text_w, 140, 28, 24)
    disc_h = len(disc_lines) * int(disc_font.size * LINE)
    lines, f = fit_text("\n".join(points), regular, text_w, H - MARGIN - PAD - disc_h - 30 - y, 48, 32)
    _draw_lines(d, lines, f, x, y, TEXT)
    _draw_lines(d, disc_lines, disc_font, x, H - MARGIN - PAD - disc_h, SUB)
    files = [out_dir / "card_01.jpg"]
    _save(img, files[0])
    return RenderResult(files=files, background=None if used_fallback else bg_path.name,
                        used_fallback=used_fallback)


def render_photo_post(post, pool, settings, out_dir: Path) -> RenderResult:
    from .photo_renderer import render_photo_post as impl  # 순환 import 방지
    return impl(post, pool, settings, out_dir)


def render(post, pool, settings, out_dir: Path) -> RenderResult:
    if getattr(post, "format", "carousel") == "single":
        return render_single(post, pool, settings, out_dir)
    if getattr(post, "is_photo_post", False):
        return render_photo_post(post, pool, settings, out_dir)
    return render_post(post, pool, settings, out_dir)
