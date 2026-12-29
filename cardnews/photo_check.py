"""표지 사진 검사: 완성된 표지 카드를 AI가 직접 보고, 눈에 띄는 문제만 알려 준다."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from .imagegen import PHOTO_CHECK_MARK
from .mark_check import ask_about_image
from .models import Post

MAX_PROBLEMS = 3
MAX_LENGTH = 80
HEIGHT, GAP = 1200, 40
UNCHECKED = f"{PHOTO_CHECK_MARK} AI가 사진을 검사하지 못했어요. 직접 보고 확인해 주세요"

CHECK_PROMPT = """이미지 파일 {{path}} 을 열어서 봐. 왼쪽은 원본 사진, 오른쪽은 그 사진에 제목을 얹은 건강 정보 인스타그램 표지야.
올리기 전에 사진에 문제가 있는지 검사해 줘. 보통 사람이 휴대폰으로 보고 바로 이상하다고 느낄 문제만 적어.

검사할 것
1. 제목과 어울리나: 제목의 상황이 사진에서 떠오르지 않거나 다른 상황으로 보이는가(예: 목욕 이야기인데 세면대에서 손만 씻음).
2. 몸이 자연스러운가: 왼쪽 원본에서 사람마다 머리부터 발까지 차례로 따라가며 봐. 다리나 발이 바닥·가구 속으로 사라지는가, 허리나 가슴 아래에서 몸이 끊기고 배경이 보이는가, 손가락 개수나 팔다리가 이상한가, 얼굴이 일그러졌는가.
3. 잘림: 오른쪽 표지에서 정수리(머리카락 맨 위)가 위쪽 끝에 닿거나 조금이라도 잘렸는가, 얼굴이 화면 밖으로 나갔는가, 사진이 중간에 뚝 끊겨 띠나 빈 면이 생겼는가.
4. 가림(오른쪽 표지에서만 확인): 제목 글자가 얼굴이나 꼭 보여야 할 손·물건을 덮었는가.
5. 사진 속 물건에 깨진 글자나 가짜 로고가 크게 보이는가.
6. 노출, 상처, 피처럼 올리기 곤란한 장면인가.

문제가 아닌 것(적지 마): 아래쪽이 어둡거나 몸 아래가 제목 뒤로 가려지는 것, 허리 위만 나오는 구도(사진 맨 아래까지 몸이 이어지면 정상), 채널 이름·쪽 번호·제목 글자, 배경이 흐린 것, 거울에 비친 모습의 각도, 취향이나 더 좋은 구도 제안, 확실하지 않은 의심.

[제목]
{title}

[부탁한 사진 설명]
{prompt}

문제가 없으면 빈 목록으로 답해. 문제는 하나당 한국어 한 문장(40자 이하)으로 쉽게 써.
JSON 하나만 출력해: {{{{"problems": ["..."]}}}}
"""


def _valid(obj) -> bool:
    items = obj.get("problems")
    return isinstance(items, list) and all(isinstance(x, str) for x in items)


def _escape(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")  # ask_about_image가 한 번 더 format 한다


def _side_by_side(photo: Path, card: Path, out: Path) -> None:
    """제목 뒤 어두운 곳에 가려진 문제(없는 다리 등)도 보이게 원본과 표지를 나란히 붙인다."""
    with Image.open(photo) as a, Image.open(card) as b:
        parts = [im.convert("RGB").resize((round(im.width * HEIGHT / im.height), HEIGHT)) for im in (a, b)]
    sheet = Image.new("RGB", (parts[0].width + GAP + parts[1].width, HEIGHT), "white")
    sheet.paste(parts[0], (0, 0))
    sheet.paste(parts[1], (parts[0].width + GAP, 0))
    sheet.save(out)


def check_cover(photo: Path, card: Path, post: Post, runner=subprocess.run, which=shutil.which) -> list[str] | None:
    """문제 목록(없으면 []). AI가 답하지 못하면 None."""
    prompt = CHECK_PROMPT.format(title=_escape(post.title.replace("**", "")),
                                 prompt=_escape(post.cover_photo_prompt))
    with tempfile.TemporaryDirectory() as tmp:
        sheet = Path(tmp) / "cover.png"
        _side_by_side(photo, card, sheet)
        obj = ask_about_image(sheet, prompt, _valid, runner, which)
    if obj is None:
        return None
    return [x.strip()[:MAX_LENGTH] for x in obj["problems"] if x.strip()][:MAX_PROBLEMS]


def redraw_prompt(prompt: str, problems: list[str]) -> str:
    return f"{prompt} 지난번 그림에는 이런 문제가 있었으니 이번에는 꼭 피해 줘: {' / '.join(problems)}."
