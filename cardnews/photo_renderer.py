"""사진형 카드 렌더러: 표지(사진 + 아래 제목) + 흐린 표지 사진 위 글 카드 1~2장."""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .imagegen import photo_dir
from .renderer import RenderResult, _font, _hex, _load_background, _save, drawable, fit_text, wrap_text
from .safety import DISCLAIMER

SOLID = (58, 58, 58)
TEXT = (34, 34, 34)
SUB = (96, 96, 96)
YELLOW = (242, 201, 76)
WHITE = (255, 255, 255)
PAD = 64
LINE = 1.45
BLUR, SHADE, PANEL_ALPHA, PANEL_RADIUS = 24, 140, 235, 36
PANEL_TOP = 140   # 쪽번호 아래
INNER = 56        # 패널 안쪽 여백
BODY, FOOT, DISC = 44, 26, 22
POINT_GAP = 34
FOOTER = "도움이 되셨다면 저장하고 공유해 주세요 · 팔로우하고 건강 소식 받아보세요"
TRUNCATED = "글이 길어 일부가 잘렸습니다"


def footer_lines() -> list[str]:
    return [FOOTER, DISCLAIMER]


def post_points(post) -> list[str]:
    """글 카드 문장. 1차안으로 저장된 게시물(points 없음)은 cards로 만든다."""
    if post.points:
        return list(post.points)
    return [f"**{c.heading}** {c.body}" for c in post.cards]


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


def _runs(text: str) -> list[tuple[str, bool]]:
    """'**굵게**' 표시를 (글, 굵게?) 조각으로."""
    return [(t, i % 2 == 1) for i, t in enumerate(text.split("**")) if t]


def _rich_wrap(text: str, regular, bold, max_w: int) -> list[list[tuple[str, bool]]]:
    """띄어쓰기 단위로 줄을 나눈다. 각 줄은 (글, 굵게?) 조각 목록."""
    words: list[list[tuple[str, bool]]] = [[]]
    for t, b in _runs(text):
        for k, piece in enumerate(t.split(" ")):
            if k:
                words.append([])
            if piece:
                words[-1].append((piece, b))
    words = [w for w in words if w]

    def width(runs):
        return sum((bold if b else regular).getlength(t) for t, b in runs)

    space = regular.getlength(" ")
    lines: list[list[tuple[str, bool]]] = []
    cur: list[tuple[str, bool]] = []
    for w in words:
        if cur and width(cur) + space + width(w) > max_w:
            lines.append(cur)
            cur = []
        cur = cur + [(" ", False)] + w if cur else list(w)
    if cur:
        lines.append(cur)
    return lines or [[("", False)]]


def _fonts(settings):
    return _font(settings.font_regular, BODY), _font(settings.font_bold, BODY)


def _inner(settings) -> tuple[int, int]:
    W, H = settings.card_size
    return W - 2 * PAD - 2 * INNER, (H - PAD) - PANEL_TOP - 2 * INNER


def _point_h(text, settings) -> int:
    r, b = _fonts(settings)
    return len(_rich_wrap(drawable(text, b), r, b, _inner(settings)[0] - 36)) * int(BODY * LINE)


def _footer_h(settings) -> int:
    w = _inner(settings)[0]
    f, df = _font(settings.font_regular, FOOT), _font(settings.font_regular, DISC)
    return (40 + len(wrap_text(FOOTER, f, w)) * int(FOOT * LINE) + 12
            + len(wrap_text(DISCLAIMER, df, w)) * int(DISC * LINE))


def _fill(points, start: int, cap: int, settings) -> int:
    """start부터 cap 높이에 들어가는 문장 수(최소 1)."""
    used, n = 0, 0
    for p in points[start:]:
        h = _point_h(p, settings) + (POINT_GAP if n else 0)
        if n and used + h > cap:
            break
        used, n = used + h, n + 1
    return n


def split_points(points: list[str], settings) -> tuple[list[list[str]], bool]:
    """글 카드 1~2장으로 나눈 문장 묶음과 잘림 여부. 마지막 카드는 맨 아래 안내 자리를 뺀다."""
    if not points:
        return [[]], False
    full = _inner(settings)[1]
    last = full - _footer_h(settings)
    if _fill(points, 0, last, settings) == len(points):
        return [points], False
    # 안내 문구가 들어갈 마지막 카드에 최소 1문장은 남긴다
    first = min(_fill(points, 0, full, settings), len(points) - 1)
    second = _fill(points, first, last, settings)
    groups = [points[:first]] + ([points[first:first + second]] if second else [])
    return groups, first + second < len(points)


def _text_card(post, pts, pool, settings, n: int, total: int, last: bool) -> Image.Image:
    W, H = settings.card_size
    bg = _photo(post, post.cover_photo, pool, settings, (W, H)).filter(ImageFilter.GaussianBlur(BLUR))
    img = Image.alpha_composite(bg.convert("RGBA"), Image.new("RGBA", (W, H), (0, 0, 0, SHADE)))
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(panel).rounded_rectangle((PAD, PANEL_TOP, W - PAD, H - PAD), radius=PANEL_RADIUS,
                                            fill=WHITE + (PANEL_ALPHA,))
    img = Image.alpha_composite(img, panel)
    d = ImageDraw.Draw(img)
    regular, bold = _fonts(settings)
    accent = _hex(settings.accent_color)
    x0, y = PAD + INNER, PANEL_TOP + INNER
    max_w = _inner(settings)[0]
    step = int(BODY * LINE)
    for p in pts:
        d.ellipse((x0, y + step // 2 - 8, x0 + 14, y + step // 2 + 6), fill=accent)
        for line in _rich_wrap(drawable(p, bold), regular, bold, max_w - 36):
            x = x0 + 36
            for t, b in line:
                f = bold if b else regular
                d.text((x, y + (step - BODY) // 2 - 4), t, font=f, fill=accent if b else TEXT)
                x += f.getlength(t)
            y += step
        y += POINT_GAP
    if last:
        f, df = _font(settings.font_regular, FOOT), _font(settings.font_regular, DISC)
        fl, dl = wrap_text(FOOTER, f, max_w), wrap_text(DISCLAIMER, df, max_w)
        fy = H - PAD - INNER - len(dl) * int(DISC * LINE) - 12 - len(fl) * int(FOOT * LINE)
        d.line((x0, fy - 24, x0 + max_w, fy - 24), fill=(220, 220, 220), width=2)
        for line in fl:
            d.text((x0, fy), line, font=f, fill=SUB)
            fy += int(FOOT * LINE)
        fy += 12
        for line in dl:
            d.text((x0, fy), line, font=df, fill=(140, 140, 140))
            fy += int(DISC * LINE)
    _page_label(img, n, total, settings)
    return img


def render_photo_post(post, pool, settings, out_dir: Path) -> RenderResult:
    """표지 + 글 카드 1~2장. 글이 넘쳐 잘리면 post.warnings에 TRUNCATED를 넣는다(그 외엔 뺀다)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    groups, cut = split_points(post_points(post), settings)
    post.warnings = [w for w in post.warnings if w != TRUNCATED] + ([TRUNCATED] if cut else [])
    total = len(groups) + 1
    images = [_cover(post, pool, settings, total)]
    images += [_text_card(post, g, pool, settings, i + 2, total, i == len(groups) - 1)
               for i, g in enumerate(groups)]
    files = []
    for n, img in enumerate(images, start=1):
        files.append(out_dir / f"card_{n:02d}.jpg")
        _save(img, files[-1])
    return RenderResult(files=files, background=None, used_fallback=False)
