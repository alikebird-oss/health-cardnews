# 항목별 사진 카드뉴스 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 카드뉴스의 표지와 항목 카드마다 Codex가 만든 내용 맞춤 사진을 넣고, 항목 카드를 "사진 + 크림 패널" 틀로 그린다.

**Architecture:** 글쓰기 단계에서 카드별 사진 설명문·핵심 성분·팁을 함께 받는다. 초안은 먼저 대체 사진(배경 풀)으로 즉시 그려 저장하고, 웹 앱의 단일 백그라운드 작업자가 Codex(`$imagegen`)로 사진을 하나씩 만들어 바꿔 끼운 뒤 다시 그린다. 사진이 끝나기 전에는 승인할 수 없다.

**Tech Stack:** Python 3.13, Flask, Pillow, pytest, Codex CLI 0.177.4 (`codex exec`).

**Spec:** `docs/superpowers/specs/2026-12-14-photo-cards-design.md` (참고 스타일: `docs/superpowers/notes/2026-12-14-reference-style-analysis.md`)

## Global Constraints

- 사진은 노트북에서만 만든다. `publish_job.py`/GitHub Actions 쪽 코드는 건드리지 않는다. 게시는 기존처럼 `data/images/<id>/card_NN.jpg`만 쓴다.
- 사진 원본은 `data/photos/<post_id>/`에 두고 커밋하지 않는다(`data/`는 이미 git 무시 대상).
- 옛 게시물(새 필드 없음)은 지금과 똑같이 `render_post`로 그려져야 한다. `format == "single"`은 이번 범위 밖, 기존 그대로.
- 사진 설명문 공통 규칙: 음식·사물 위주, 글자·로고·워터마크·사람 얼굴 클로즈업 금지, 자연광 에디토리얼, 세로 4:5.
- 기본값: 사진 시간 초과 240초, 실패 시 1회 재시도, 하루 상한 30장(`image_daily_limit`).
- 항목 카드 3~5장 (`MIN_CARDS, MAX_CARDS = 3, 5`).
- 화면 문구는 한국어 존댓말. 커밋은 사용자가 허락한 경우에만(사용자 규칙). 각 Task의 "Commit" 단계는 허락이 있을 때 실행한다.
- 테스트는 `.venv/Scripts/python -m pytest -q`. 시작 시점의 전체 통과 상태를 유지한다.

## Review Focus

1. Codex가 없거나 로그인이 풀린 노트북 → 게시물은 대체 사진으로 완성되고, "사진을 만들지 못해 대체 사진을 썼습니다" 경고가 붙고, 승인할 수 있어야 한다. (Task 3, 5 테스트)
2. 사진 만드는 중에 앱을 껐다 켬 → `photos_state`가 "running"으로 남아 승인이 영원히 막히면 안 된다. 앱 시작 시 미완료 게시물을 다시 작업 대기열에 넣는다. (Task 5 테스트)
3. 사진 만드는 중에 사용자가 글을 고치거나 삭제함 → 작업자는 매 장마다 저장소에서 게시물을 다시 읽고 사진 필드만 바꾼다. 고친 글이 덮어써지거나, 삭제(rejected)된 게시물에 계속 사진을 만들면 안 된다. (Task 5 테스트)
4. 하루 상한에 걸림 → 남은 카드는 대체 사진, 경고 "오늘 사진 한도(30장)에 도달" 표시, 다음 날 다시 만들기 가능. (Task 3 테스트)
5. 글 수정 화면 저장 → 새 필드(`tip`, `key_term`, `photo_prompt`, `photo`)가 사라지면 안 된다(지금 `edit`는 `Card(heading, body)`로 새로 만든다). (Task 5 테스트)

---

## File Structure

- Modify `cardnews/models.py` — `Card`, `Post`에 사진·패널 필드 추가.
- Modify `cardnews/config.py` — `image_daily_limit`, `image_timeout`, `channel_name`.
- Modify `cardnews/writer.py` — 프롬프트·검증·파싱 확장, 카드 3~5장.
- Modify `cardnews/safety.py` — `_texts`에 새 글 필드 포함.
- Create `cardnews/imagegen.py` — Codex 호출, 하루 사용량, 게시물 사진 채우기.
- Create `cardnews/photo_renderer.py` — 사진형 표지·항목·맺음 카드 그리기. (`renderer.py`는 286줄이라 분리)
- Modify `cardnews/renderer.py` — `render()` 분기만.
- Modify `cardnews/pipeline.py` — 초안 저장 시 `photos_state="pending"` 표시.
- Create `cardnews/web/photo_worker.py` — 단일 백그라운드 작업자(대기열).
- Modify `cardnews/web/app.py`, `cardnews/web/templates/index.html` — 진행 표시, 다시 만들기, 승인 막기, 편집 보존.
- Tests: `tests/test_writer.py`, `tests/test_imagegen.py`(new), `tests/test_photo_renderer.py`(new), `tests/test_photo_worker.py`(new), `tests/test_web.py`, `tests/test_models.py`는 없으므로 모델 테스트는 `tests/test_store.py`에 추가.

---

### Task 1: 데이터 모델과 설정

**Files:**
- Modify: `cardnews/models.py:23-58`, `cardnews/config.py:13-36`
- Test: `tests/test_store.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `Card(heading: str, body: str, key_term: str = "", tip: str = "", photo_prompt: str = "", photo: str = "", photo_source: str = "")` — `photo`는 `data/photos/<id>/` 안 파일명, `photo_source`는 `""`(아직 없음) / `"codex"` / `"fallback"`.
  - `Post` 새 필드: `cover_photo_prompt: str = ""`, `cover_photo: str = ""`, `cover_photo_source: str = ""`, `photos_state: str = ""` (`""`=사진형 아님, `"pending"`, `"running"`, `"done"`).
  - `Post.is_photo_post` 프로퍼티: `bool(self.cover_photo_prompt)`.
  - `Settings.image_daily_limit: int = 30`, `Settings.image_timeout: int = 240`, `Settings.channel_name: str = "@body_facts.zip"`.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/test_store.py`)

```python
def test_old_post_dict_loads_with_new_defaults():
    d = {"id": "x", "topic": "t", "category": "c", "cards": [{"heading": "h", "body": "b"}]}
    p = Post.from_dict(d)
    assert p.cards[0].tip == "" and p.cards[0].photo_source == ""
    assert p.photos_state == "" and p.is_photo_post is False

def test_photo_fields_round_trip():
    p = Post(id="x", topic="t", category="c", cover_photo_prompt="채소",
             cards=[Card("브로콜리", "근거", key_term="설포라판", tip="잘게 썰기", photo_prompt="브로콜리")])
    q = Post.from_dict(p.to_dict())
    assert q.cards[0].key_term == "설포라판" and q.is_photo_post is True
```

`tests/test_config.py`: `load_settings(빈 파일).image_daily_limit == 30`, `image_timeout == 240`.

- [ ] **Step 2: 실패 확인** — `.venv/Scripts/python -m pytest tests/test_store.py tests/test_config.py -q` → FAIL (`unexpected keyword 'key_term'`).
- [ ] **Step 3: 필드 추가** — `Card`, `Post`에 위 필드(기본값 포함). `is_photo_post`는 `@property`라 `asdict`에 안 들어간다. (`data/`는 이미 `.gitignore`에 있어 사진은 커밋되지 않는다.)
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 테스트 PASS.
- [ ] **Step 5: Commit** — `git add cardnews/models.py cardnews/config.py tests/ .gitignore && git commit -m "feat: 카드에 사진·핵심성분·팁 필드 추가"`

---

### Task 2: 글쓰기 확장 (설명문·핵심 성분·팁)

**Files:**
- Modify: `cardnews/writer.py:12-106`, `cardnews/safety.py:36-38`
- Test: `tests/test_writer.py`, `tests/test_safety.py`

**Interfaces:**
- Consumes: Task 1의 `Card`, `Post` 필드.
- Produces: `generate_post(...)`가 반환하는 `Post`는 `cover_photo_prompt`가 채워지고 `photos_state=""`(pipeline이 "pending"으로 바꿈). 각 `Card`에 `key_term`, `tip`, `photo_prompt`.
- 상수: `MIN_CARDS, MAX_CARDS = 3, 5`, `MAX_KEY_TERM = 12`, `MAX_TIP = 40`, `MAX_PHOTO_PROMPT = 200`.

JSON 형식(프롬프트에 그대로 넣을 문구):

```
{"title": "...", "cover_photo_prompt": "...", "cards": [{"heading": "...", "body": "...", "key_term": "...", "tip": "...", "photo_prompt": "..."}], "caption": "...", "hashtags": ["#..."], "sources": ["..."]}
```

프롬프트 추가 규칙(문구 고정):
- "title에는 '채소 3가지'처럼 숫자를 넣어. 숫자는 카드 수와 맞춰."
- "각 카드: heading은 항목 이름, body는 근거 1~2문장(수치가 있으면 넣기), key_term은 핵심 성분이나 핵심 단어(없으면 빈 문자열), tip은 바로 실천할 한 줄."
- "photo_prompt와 cover_photo_prompt는 그 카드에 어울리는 사진 설명(한국어 한두 문장). 음식·사물 위주로, 글자·로고·사람 얼굴은 넣지 마."

- [ ] **Step 1: 실패하는 테스트**

```python
def test_validate_accepts_five_cards_with_photo_fields(): ...  # 5장 + 새 필드 → 예외 없음
def test_validate_allows_missing_new_fields(): ...             # heading/body만 있는 3장 → 예외 없음
def test_validate_rejects_long_tip():                           # tip 41자 → WriterError("1번 카드 tip")
def test_generate_post_maps_photo_fields(fake_chain):           # Post.cover_photo_prompt, cards[0].tip/key_term/photo_prompt 채워짐, 앞뒤 공백 제거
def test_check_post_scans_tip(): ...                            # tip에 "완치" → check_post 경고 1개 (safety)
```

- [ ] **Step 2: 실패 확인** — `pytest tests/test_writer.py tests/test_safety.py -q` FAIL.
- [ ] **Step 3: 구현** — 프롬프트·검증(새 필드는 없거나 문자열이면 통과, 길이 초과만 거부)·`Card(...)` 생성에 새 필드 매핑(`str(c.get("tip", "")).strip()`). `safety._texts`에 `c.key_term`, `c.tip`을 더하고, 사진 설명문은 `c.photo_prompt`와 `post.cover_photo_prompt`도 포함.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS, 전체 PASS (기존 3~4장 테스트가 있으면 3~5장에 맞게 고친다).
- [ ] **Step 5: Commit** — `"feat: 글쓰기에서 사진 설명문·핵심 성분·팁을 함께 받기"`

---

### Task 3: Codex 사진 생성기

**Files:**
- Create: `cardnews/imagegen.py`
- Test: `tests/test_imagegen.py`

**Interfaces:**
- Consumes: `Settings.image_daily_limit`, `Settings.image_timeout`, `Settings.data_dir`; `BackgroundPool.pick()/mark_used(name)`.
- Produces:
  - `find_codex(which=shutil.which) -> str | None` — `which("codex")`, 없으면 `%LOCALAPPDATA%/Programs/OpenAI/Codex/bin/codex.exe`가 있으면 그 경로.
  - `PHOTO_SUFFIX: str` = `" 에디토리얼 음식·사물 사진, 자연광, 깔끔한 배경, 글자·로고·워터마크·사람 얼굴 없음, 세로 4:5 비율."`
  - `generate_photo(prompt: str, out_path: Path, exe: str, timeout: int, runner=subprocess.run) -> bool` — `out_path.parent`를 cwd로, 입력은 `f"$imagegen {prompt}{PHOTO_SUFFIX} 만든 이미지를 현재 폴더에 {out_path.name} 로 저장해 줘."`, 명령은 `[exe, "exec", "--skip-git-repo-check", "-s", "workspace-write", "-"]`. 성공 = 종료 후 `out_path`가 있고 Pillow로 열림. 시간 초과·예외·파일 없음은 `False`.
  - `class PhotoUsage(path: Path, limit: int)` — `take(today: date) -> bool` (날짜가 바뀌면 0부터, 상한이면 False, 아니면 +1 기록), 파일은 `{"date": "YYYY-MM-DD", "count": n}`.
  - `make_slot_photo(post, slot: int, settings, pool, usage, today, exe, runner=subprocess.run) -> None` — slot 0 = 표지, slot k = `post.cards[k-1]`. 설명문이 비어 있으면 대체. `usage.take`가 False면 대체. `generate_photo`를 최대 2번 시도. 성공이면 필드 `photo`/`cover_photo`에 파일명(`slot_NN.png`), source `"codex"`; 실패면 `pool.pick()` 파일을 `data/photos/<id>/slot_NN<확장자>`로 복사해 source `"fallback"` (풀이 비면 photo `""`, source `"fallback"`).
  - `photo_warnings(post, limit_hit: bool) -> list[str]` — 대체 사진이 하나라도 있으면 `"사진 N장을 만들지 못해 대체 사진을 썼습니다"`, `limit_hit`이면 `f"오늘 사진 한도({limit}장)에 도달해 남은 카드는 대체 사진입니다"` 형태. (limit 값은 호출자가 문구에 넣도록 `photo_warnings(post, limit_hit, limit)`로 받는다.)
  - `photo_dir(settings, post_id) -> Path` = `settings.data_dir / "photos" / post_id`.

- [ ] **Step 1: 실패하는 테스트** — 가짜 `runner`가 `cwd/out_path.name`에 `tests.helpers.make_image`로 그림을 쓰거나 안 쓰거나 `subprocess.TimeoutExpired`를 던진다.

```python
def test_generate_photo_success(tmp_path): ...            # True, 명령 인자에 "exec","-s","workspace-write", 입력에 "$imagegen"
def test_generate_photo_timeout_returns_false(tmp_path): ...
def test_generate_photo_missing_file_returns_false(tmp_path): ...
def test_usage_resets_next_day(tmp_path):                 # limit=2: take×2 True, 3번째 False, 다음 날 True
def test_make_slot_photo_retries_once_then_fallback(tmp_path): # runner 호출 2번, source=="fallback", 풀 사진 복사됨
def test_make_slot_photo_limit_hit_uses_fallback_without_codex(tmp_path): # runner 호출 0번
def test_make_slot_photo_cover_slot_zero(tmp_path):      # post.cover_photo=="slot_00.png", source "codex"
def test_find_codex_falls_back_to_localappdata(tmp_path, monkeypatch)
```

- [ ] **Step 2: 실패 확인** — `pytest tests/test_imagegen.py -q` FAIL (모듈 없음).
- [ ] **Step 3: 구현** — 위 인터페이스대로. `generate_photo`는 `runner(cmd, input=..., cwd=..., capture_output=True, text=True, encoding="utf-8", timeout=timeout)`.
- [ ] **Step 4: 통과 확인** — PASS.
- [ ] **Step 5: 실제 시험 1회(수동, 자동 테스트 아님)** — 브로콜리 설명문으로 `make_slot_photo`를 직접 불러 `data/photos/test/slot_01.png`가 생기는지 확인하고 폴더를 지운다. 이때 걸린 시간을 기록한다.
- [ ] **Step 6: Commit** — `"feat: Codex로 카드 사진 만들기와 하루 한도"`

---

### Task 4: 사진형 카드 렌더러

**Files:**
- Create: `cardnews/photo_renderer.py`
- Modify: `cardnews/renderer.py:283-286`
- Test: `tests/test_photo_renderer.py`

**Interfaces:**
- Consumes: Task 1 필드, `renderer.py`의 `_font`, `fit_text`, `wrap_text`, `_draw_lines`, `_save`, `_load_background`, `RenderResult`, `CLOSING_TITLE`, `last_card_lines`; `safety.DISCLAIMER`(맺음 카드 면책, 기존 `render_post`가 쓰는 것과 같은 상수); `imagegen.photo_dir`.
- Produces: `render_photo_post(post, pool, settings, out_dir: Path) -> RenderResult` — 파일 `card_01.jpg`(표지) … `card_{k+1:02d}.jpg`(항목) … `card_{k+2:02d}.jpg`(맺음). `RenderResult.background=None`, `used_fallback=False`. `render()`는 `format=="single"`→기존, `post.is_photo_post`→`render_photo_post`, 그 외 기존 `render_post`.
- 사진 로드 규칙: 카드 `photo`가 있으면 `photo_dir/파일`을 `_load_background`로 채워 크롭, 없으면 `pool.pick()`(있으면), 그것도 없으면 단색 `#D9D2C3`.

배치 값(1080×1350 기준, 비율로 계산):
- 항목 카드: 사진 영역 위 0~58%(783px), 아래 크림 패널 `#FAF6EE`. 패널 안쪽 여백 64px. 1행: 번호 원(지름 64, 포인트 색, 흰 "01") + 항목명(굵게, 64→44 맞춤) + 오른쪽 알약 "핵심 성분 {key_term}"(key_term 빈 값이면 생략). 2행: 근거(보통 40→30 맞춤, 최대 2~3줄). 맨 아래: 연한 포인트 색 띠(높이 96, 모서리 20) 안에 진한 포인트 색 알약 "섭취 TIP" + tip 한 줄(tip 빈 값이면 띠 생략). 오른쪽 위 쪽번호 "n / total"은 사진 위 반투명 검은 알약.
- 포인트 색 팔레트(순서대로 반복): `[("#3B7A3A", "#E3EFD8"), ("#9A6B1F", "#F5E9D3"), ("#9B2C5A", "#F6E1EA"), ("#2D6A8E", "#DDEBF3"), ("#6B4FA0", "#E9E3F5")]` (진한 색, 연한 색).
- 표지: 사진 전체 + 아래 46% 영역에 검정 알파 115 띠. 왼쪽 아래: 노란 점(`#F2C94C`, 지름 16) + `settings.channel_name`(보통 32), 그 아래 제목(굵게 흰색 96→60 맞춤). 제목 안 숫자(정규식 `\d+`)는 `#F2C94C`로 칠한다.
- 맺음: 사진 없음, 크림 배경. 기존 `render_post`의 맺음 카드 내용(CLOSING_TITLE, `last_card_lines`, DISCLAIMER)을 그대로 그린다.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_photo_post_renders_cover_items_closing(tmp_path, settings):  # 카드 3장 → 파일 5개, 모두 1080x1350
def test_missing_photo_uses_pool_then_solid(tmp_path, settings):     # photo="" + pool 없음 → 예외 없이 그림
def test_empty_tip_and_key_term_skip_blocks(tmp_path, settings):     # 예외 없음(그림 확인은 수동)
def test_render_dispatch(tmp_path, settings):                        # is_photo_post → render_photo_post 호출, 옛 Post → render_post, single → render_single (monkeypatch로 호출 기록)
def test_title_number_split():                                       # _split_digits("채소 3가지") == [("채소 ", False), ("3", True), ("가지", False)]
```

- [ ] **Step 2: 실패 확인** — FAIL.
- [ ] **Step 3: 구현** — 위 배치 값대로. 숫자 강조용 `_split_digits(text) -> list[tuple[str, bool]]`. 제목 줄바꿈은 `fit_text`로 한 뒤 각 줄을 `_split_digits`로 나눠 이어 그린다.
- [ ] **Step 4: 통과 확인** — PASS, 전체 PASS.
- [ ] **Step 5: 눈으로 확인** — 브로콜리 시험 사진(`C:\Users\freef\AppData\Local\Temp\claude\s\546156356205\scratchpad\imgtest\broccoli.png`)을 넣은 샘플 게시물을 그려 사용자에게 `SendUserFile`로 보여 주고 의견을 받는다. 고칠 점은 배치 값 조정으로 반영.
- [ ] **Step 6: Commit** — `"feat: 사진 + 크림 패널 카드 렌더러"`

---

### Task 5: 백그라운드 사진 작업자와 승인 화면

**Files:**
- Create: `cardnews/web/photo_worker.py`
- Modify: `cardnews/pipeline.py:75-90,129-145`, `cardnews/web/app.py` (`create_app`, `edit`, `approve`, 새 라우트), `cardnews/web/templates/index.html:~108`
- Test: `tests/test_photo_worker.py`, `tests/test_web.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: Task 3 `make_slot_photo`, `PhotoUsage`, `find_codex`, `photo_warnings`; Task 4 `render`; `store.get/update/list`.
- Produces:
  - pipeline: `generate_batch`/`make_post_from_reference`는 `post.is_photo_post`면 저장 전에 `post.photos_state = "pending"` (렌더는 지금처럼 바로 해서 대체 사진으로 미리보기가 있다).
  - `class PhotoWorker(store, settings, pool, today_fn, runner=subprocess.run, exe_fn=find_codex)`:
    - `enqueue(post_id: str, slot: int | None = None)` — `None`이면 게시물 전체, 숫자면 그 칸만.
    - `start()` — 데몬 스레드 1개가 대기열을 하나씩 처리. `resume_pending()`을 먼저 실행: `photos_state in ("pending","running")`인 게시물을 전부 enqueue.
    - `process(post_id, slot)` — 테스트에서 직접 부르는 동기 함수. 순서: 게시물 읽기 → `status`가 draft/approved가 아니면 종료 → `photos_state="running"` 저장 → 각 칸마다 [저장소에서 다시 읽기 → rejected면 중단 → `make_slot_photo` → 사진 필드만 현재 게시물에 복사 → 저장] → 끝나면 다시 읽어 `render` + `image_files` 갱신 + 경고 갱신(이전 사진 경고 문구는 지우고 `photo_warnings` 추가) + `photos_state="done"` 저장. `exe_fn()`이 None이면 Codex 없이 전부 대체로 진행.
    - `progress(post_id) -> tuple[int, int] | None` — (끝난 칸 수, 전체 칸 수), 처리 중이 아니면 None.
  - app: `Deps`에 `photo_worker` 추가(테스트에서는 `process`를 즉시 부르는 가짜 또는 None). `build_deps`에서 만들고 `main()`에서 `start()`. `/generate`와 `/trends/<id>/create`, `/references/<name>/create` 뒤에 새 사진형 게시물을 `enqueue`.
  - 새 라우트 `POST /post/<pid>/photo/<int:n>` — n은 카드 번호(1=표지, 2..k+1=항목). 맺음 번호나 범위 밖이면 UserError. draft/approved/failed만 허용. 해당 칸의 photo를 비우고 `photos_state="pending"`, 승인 상태였다면 draft로 되돌리고 `withdraw(was)`, `enqueue(pid, n-1)`.
  - `approve`: `post.photos_state in ("pending", "running")`이면 `UserError("사진을 만드는 중입니다. 다 만들어진 뒤에 승인해 주세요.")`.
  - `edit`: `Card(...)` 새로 만들지 말고 `dataclasses.replace(c, heading=..., body=..., key_term=form.get(f"key_term_{i}", c.key_term).strip(), tip=form.get(f"tip_{i}", c.tip).strip())`. 사진형이면 `rerender`가 `render_photo_post`로 간다.
  - 템플릿: 사진형 게시물 카드에 "사진 만드는 중 (3/6)" 또는 "사진 완료", 썸네일마다(맺음 제외) "다시 만들기" 버튼(form POST), 대체 사진이면 썸네일 아래 "대체 사진". 편집 폼에 핵심 성분·팁 입력칸.

- [ ] **Step 1: 실패하는 테스트** (`tests/test_photo_worker.py`, 가짜 runner로 사진 생성)

```python
def test_process_fills_all_slots_and_renders(tmp_path):        # photos_state "done", 표지+항목 source "codex", image_files 갱신
def test_process_without_codex_uses_fallback_and_warns(tmp_path): # exe_fn=lambda: None → 전부 fallback, 경고 "대체 사진" 포함, state "done"
def test_process_keeps_user_edit_made_midway(tmp_path):        # runner가 첫 장 중에 store에서 heading을 바꿈 → 끝난 뒤에도 바뀐 heading 유지
def test_process_stops_when_rejected_midway(tmp_path):         # 첫 장 뒤 rejected → runner 추가 호출 없음
def test_resume_pending_requeues_running_posts(tmp_path):      # state "running" 게시물 → 대기열에 들어감
def test_single_slot_regenerates_only_that_slot(tmp_path):     # slot=2 → runner 1번, 다른 칸 사진 그대로
```

`tests/test_web.py`:

```python
def test_approve_blocked_while_photos_pending(client): ...     # 오류 문구 "사진을 만드는 중"
def test_edit_preserves_photo_fields(client): ...               # edit 후 cards[0].photo, photo_prompt 그대로, tip 폼 값 반영
def test_regenerate_route_resets_slot_and_enqueues(client): ... # 상태 pending, enqueue(pid, 1) 기록, 승인 상태였으면 draft
def test_regenerate_rejects_closing_card(client): ...           # 마지막 번호 → 오류
```

`tests/test_pipeline.py`: 사진형 게시물은 `photos_state=="pending"`으로 저장된다.

- [ ] **Step 2: 실패 확인** — `pytest tests/test_photo_worker.py tests/test_web.py tests/test_pipeline.py -q` FAIL.
- [ ] **Step 3: 구현** — 위 인터페이스대로. 작업자는 스레드 1개만(사진 생성은 한 번에 하나). 칸 목록 = `[0] + [1..len(cards)]`.
- [ ] **Step 4: 통과 확인** — PASS, 전체 PASS.
- [ ] **Step 5: 실제 앱에서 확인** — 앱을 다시 켜고(백그라운드 작업 `bn8qxvevr`를 TaskStop 후 `restart_app.ps1` 재실행) "카드뉴스 1개 만들기" → 진행 표시가 늘어나고, 끝나면 썸네일에 사진이 보이고, 승인이 되는지 확인. 한 칸 "다시 만들기"도 눌러 본다. 결과 카드 이미지를 사용자에게 보낸다.
- [ ] **Step 6: Commit** — `"feat: 사진 백그라운드 생성, 다시 만들기, 사진 완료 전 승인 막기"`

---

## 마무리

- 메모리 파일 `cardnews-project-status.md`에 "사진 카드(2026-12-14): Codex `$imagegen`, 하루 상한 30, Antigravity는 서버 500으로 보류"를 한 단락 추가.
- 하루 실제 한도 시험 결과에 따라 `image_daily_limit` 기본값을 조정(사용자와 상의).
