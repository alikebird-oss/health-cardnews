"""사진형 카드 렌더러: 표지(사진 + 아래 제목) + 흐리고 어둡게 한 표지 사진 위에 흰 글씨를 바로 올린 글 카드 1~2장."""
from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .imagegen import photo_dir
from .renderer import RenderResult, _font, _load_background, _save, drawable, fit_text, wrap_text
from .safety import DISCLAIMER

SOLID = (58, 58, 58)
YELLOW = (242, 201, 76)
WHITE = (255, 255, 255)
PAD = 64
LINE = 1.45
TITLE_LINE = 1.22   # 표지 제목은 줄 사이를 좁혀 한 덩어리로 보이게
TITLE_STROKE = 0.5  # 사진 위에서 잘 보이게 아주 조금만 두껍게(더 키우면 '를', '글'의 속이 뭉개진다)
TITLE_UP = 0.05  # 프로필 목록에서 인스타가 왼쪽 아래(높이 91.5%부터)에 얹는 조회수를 피해 제목을 올리는 비율
BLUR, SHADE = 24, 175  # 흰 패널 없이 글씨를 올리므로 더 어둡게
PANEL_TOP = 140   # 글 영역 위쪽(쪽번호 아래)
INNER = 56        # 글 영역 안쪽 여백
BODY, FOOT, DISC = 44, 26, 22
MIN_BODY = 40  # 조금 넘칠 때 한 장에 담으려고 줄일 수 있는 가장 작은 글자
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


def balance_lines(text: str, font, max_w: int, n: int, nobreak=frozenset()) -> list[str]:
    """띄어쓰기 단위로 n줄에 나눈다. 줄 길이를 비슷하게 맞추고, 쉼표·물음표 뒤에서 끊는 것을 우선한다.

    nobreak: 끊지 않을 자리(k = k번째 낱말 앞). 노란 강조처럼 한 줄에 둘 말에 쓴다. 다른 나눔이
    없을 때만 거기서 끊는다. 모든 줄이 max_w 안에 드는 나눔이 없으면 원래 글 한 줄을 돌려준다.
    """
    return _balance(text, font, max_w, n, nobreak)[0]


def _balance(text: str, font, max_w: int, n: int, nobreak=frozenset()) -> tuple[list[str], float]:
    """balance_lines의 속: (줄들, 비용). 비용은 max_w를 1로 본 값이고 작을수록 좋다."""
    words = text.split()
    if n <= 1 or len(words) <= 1:
        return [text], 0.0
    best, best_cost = None, None
    for cuts in combinations(range(1, len(words)), min(n, len(words)) - 1):
        bounds = (0, *cuts, len(words))
        lines = [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]
        widths = [font.getlength(x) for x in lines]
        if max(widths) > max_w:
            continue
        cost = max(widths) - min(widths)
        cost -= sum(0.25 * max_w for x in lines[:-1] if x[-1] in ",?!.·")  # 문장부호 뒤 끊기 우대
        cost += sum(2 * max_w for c in cuts if c in nobreak)  # 강조한 말 가운데서 끊기는 피한다
        if best_cost is None or cost < best_cost:
            best, best_cost = lines, cost
    return (best, best_cost / max_w) if best else ([text], float("inf"))


def _mark_gaps(plain: str, marks: set[int]) -> set[int]:
    """강조한 말 안쪽의 띄어쓰기 자리(k = k번째 낱말 앞). plain은 띄어쓰기가 한 칸씩이다."""
    spaces = [i for i, ch in enumerate(plain) if ch == " "]
    return {k for k, i in enumerate(spaces, start=1) if i in marks}


def _cut_points(lines: list[str]) -> set[int]:
    """줄을 나눈 자리(k = k번째 낱말 앞)."""
    out, k = set(), 0
    for line in lines[:-1]:
        k += len(line.split())
        out.add(k)
    return out


def cover_title_lines(plain: str, marks: set[int], font_path: str, max_w: int, max_h: int):
    """표지 제목 줄 나누기: (줄들, 글꼴). 노란 강조는 한 줄에 둔다.

    그러려고 글자를 조금(16pt까지) 줄이고, 그래도 안 되면 한 줄을 더 쓴다."""
    lines, f = fit_text(plain, font_path, max_w, max_h, 96, 60)
    gaps = _mark_gaps(plain, marks)
    if gaps and len(lines) > 1:
        for n in (len(lines), len(lines) + 1):
            best = None
            for size in range(f.size, max(f.size - 16, 60) - 1, -4):
                if n * size * LINE > max_h:
                    continue
                font = _font(font_path, size)
                b, cost = _balance(plain, font, max_w, n, nobreak=gaps)
                cost += (f.size - size) * 0.02  # 글자를 줄일수록 조금씩 손해
                if len(b) == n and not (_cut_points(b) & gaps) and (best is None or cost < best[0]):
                    best = (cost, b, font)
            if best:
                return best[1], best[2]
    balanced = balance_lines(plain, f, max_w, len(lines), nobreak=gaps)
    if len(balanced) == len(lines):  # 균형 나눔이 들어갈 때만 바꾼다
        lines = balanced
    return lines, f


def _title_marks(title: str) -> tuple[str, set[int]]:
    """표지 제목의 (표시 뺀 글, 노랗게 칠할 글자 위치).

    Claude가 '**2층 계단**'처럼 감싼 부분을 칠한다. 표시가 없는 옛 제목은 숫자만 칠한다.
    """
    marked = " ".join(title.split())
    if "**" not in marked:
        return marked, {i for i, ch in enumerate(marked) if ch.isdigit()}
    plain, marks, on, i = [], set(), False, 0
    while i < len(marked):
        if marked.startswith("**", i):
            on, i = not on, i + 2
            continue
        if on:
            marks.add(len(plain))
        plain.append(marked[i])
        i += 1
    return "".join(plain), marks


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
    top = int(H * 0.35)
    for yy in range(top, H):  # 위는 투명, 아래로 갈수록 어둡게
        sd.line([(0, yy), (W, yy)], fill=(0, 0, 0, int(170 * ((yy - top) / (H - top)) ** 0.8)))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    bold, regular = settings.font_bold, settings.font_regular
    max_w = W - 2 * PAD
    plain, marks = _title_marks(post.title or post.topic)
    lines, f = cover_title_lines(plain, marks, bold, max_w, int(H * 0.30))
    step = int(f.size * TITLE_LINE)
    y = H - PAD - int(H * TITLE_UP) - len(lines) * step
    cf = _font(bold, 32)
    d.ellipse((PAD, y - 40, PAD + 16, y - 24), fill=YELLOW)
    d.text((PAD + 28, y - 52), drawable(settings.channel_name, cf), font=cf, fill=WHITE)
    pos = 0
    for line in lines:
        start = plain.find(line, pos)
        start = pos if start < 0 else start
        pos = start + len(line)
        x = PAD
        for k, ch in enumerate(line):
            color = YELLOW if (start + k) in marks else WHITE
            d.text((x, y), ch, font=f, fill=color, stroke_width=TITLE_STROKE, stroke_fill=color)
            x += f.getlength(ch)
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


def _fonts(settings, size=BODY):
    return _font(settings.font_regular, size), _font(settings.font_bold, size)


def _inner(settings) -> tuple[int, int]:
    W, H = settings.card_size
    return W - 2 * PAD - 2 * INNER, (H - PAD) - PANEL_TOP - 2 * INNER


def _point_h(text, settings, size=BODY) -> int:
    r, b = _fonts(settings, size)
    return len(_rich_wrap(drawable(text, b), r, b, _inner(settings)[0] - 36)) * int(size * LINE)


def _footer_h(settings) -> int:
    w = _inner(settings)[0]
    f, df = _font(settings.font_regular, FOOT), _font(settings.font_regular, DISC)
    return (40 + len(wrap_text(FOOTER, f, w)) * int(FOOT * LINE) + 12
            + len(wrap_text(DISCLAIMER, df, w)) * int(DISC * LINE))


def _fill(points, start: int, cap: int, settings, size=BODY) -> int:
    """start부터 cap 높이에 들어가는 문장 수(최소 1)."""
    used, n = 0, 0
    for p in points[start:]:
        h = _point_h(p, settings, size) + (POINT_GAP if n else 0)
        if n and used + h > cap:
            break
        used, n = used + h, n + 1
    return n


def split_points(points: list[str], settings) -> tuple[list[list[str]], bool, int]:
    """글 카드 1~2장으로 나눈 문장 묶음, 잘림 여부, 본문 글자 크기.

    한 장에 조금 넘치면 글자를 MIN_BODY까지 줄여 한 장에 담는다. 그래도 안 되면 BODY 크기로 두 장.
    마지막 카드는 맨 아래 안내 자리를 뺀다.
    """
    if not points:
        return [[]], False, BODY
    full = _inner(settings)[1]
    last = full - _footer_h(settings)
    for size in range(BODY, MIN_BODY - 1, -2):
        if _fill(points, 0, last, settings, size) == len(points):
            return [points], False, size
    # 안내 문구가 들어갈 마지막 카드에 최소 1문장은 남긴다
    first = min(_fill(points, 0, full, settings), len(points) - 1)
    second = _fill(points, first, last, settings)
    groups = [points[:first]] + ([points[first:first + second]] if second else [])
    return groups, first + second < len(points), BODY


def _text_card(post, pts, pool, settings, n: int, total: int, last: bool, size: int = BODY) -> Image.Image:
    W, H = settings.card_size
    bg = _photo(post, post.cover_photo, pool, settings, (W, H)).filter(ImageFilter.GaussianBlur(BLUR))
    img = Image.alpha_composite(bg.convert("RGBA"), Image.new("RGBA", (W, H), (0, 0, 0, SHADE)))
    d = ImageDraw.Draw(img, "RGBA")
    regular, bold = _fonts(settings, size)
    x0, y = PAD + INNER, PANEL_TOP + INNER
    max_w = _inner(settings)[0]
    step = int(size * LINE)
    for p in pts:
        d.ellipse((x0, y + step // 2 - 8, x0 + 14, y + step // 2 + 6), fill=YELLOW)
        for line in _rich_wrap(drawable(p, bold), regular, bold, max_w - 36):
            x = x0 + 36
            for t, b in line:
                f = bold if b else regular
                d.text((x, y + (step - size) // 2 - 4), t, font=f, fill=YELLOW if b else WHITE)
                x += f.getlength(t)
            y += step
        y += POINT_GAP
    if last:
        f, df = _font(settings.font_regular, FOOT), _font(settings.font_regular, DISC)
        fl, dl = wrap_text(FOOTER, f, max_w), wrap_text(DISCLAIMER, df, max_w)
        fy = H - PAD - INNER - len(dl) * int(DISC * LINE) - 12 - len(fl) * int(FOOT * LINE)
        d.line((x0, fy - 24, x0 + max_w, fy - 24), fill=(120, 120, 120), width=2)
        for line in fl:
            d.text((x0, fy), line, font=f, fill=(225, 225, 225))
            fy += int(FOOT * LINE)
        fy += 12
        for line in dl:
            d.text((x0, fy), line, font=df, fill=(185, 185, 185))
            fy += int(DISC * LINE)
    _page_label(img, n, total, settings)
    return img


def render_photo_post(post, pool, settings, out_dir: Path) -> RenderResult:
    """표지 + 글 카드 1~2장. 글이 넘쳐 잘리면 post.warnings에 TRUNCATED를 넣는다(그 외엔 뺀다)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("card_*.jpg"):
        old.unlink()
    groups, cut, size = split_points(post_points(post), settings)
    post.warnings = [w for w in post.warnings if w != TRUNCATED] + ([TRUNCATED] if cut else [])
    total = len(groups) + 1
    images = [_cover(post, pool, settings, total)]
    images += [_text_card(post, g, pool, settings, i + 2, total, i == len(groups) - 1, size)
               for i, g in enumerate(groups)]
    files = []
    for n, img in enumerate(images, start=1):
        files.append(out_dir / f"card_{n:02d}.jpg")
        _save(img, files[-1])
    return RenderResult(files=files, background=None, used_fallback=False)
