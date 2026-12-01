# 인스타 건강 카드뉴스 자동화 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 한국어 건강 카드뉴스를 하루 5개 이상 만들어 사람이 승인하면, 정해진 시각에 클라우드가 인스타그램에 자동 업로드하는 프로그램을 만든다.

**Architecture:** 노트북의 Python 패키지 `cardnews`가 주제 선정 → 글 작성(Claude/ChatGPT CLI 로그인 호출, Gemini 백업) → 안전 검사 → Pillow 카드 렌더링 → Flask 승인 화면까지 처리한다. 승인된 게시물은 `publish/` 폴더(이미지 + `post.json`)로 내보내 GitHub에 push하고, GitHub Actions cron이 `publish_job`으로 인스타 Graph API에 캐러셀을 게시한다. 로그인 정보는 노트북에만 있고 클라우드에는 인스타 토큰만 둔다.

**Tech Stack:** Python 3.11+, Flask, Pillow, requests, PyYAML, tzdata, pytest, git, GitHub Actions. 맑은 고딕(Windows 기본 폰트).

**Spec:** `docs/superpowers/specs/2026-11-30-insta-health-cardnews-automation-design.md`

## Global Constraints

- 카드 이미지는 1080x1350, **JPEG로 저장**(인스타 API는 JPEG만 안정적으로 지원). 한 게시물은 표지 + 본문 4~6장 + 마무리 = **6~8장**.
- 글씨는 항상 템플릿(Pillow)이 그린다. AI는 글씨 없는 배경만 쓴다(배경 풀은 사용자가 ChatGPT 앱에서 주 1회 폴더에 넣음, 프로그램이 ChatGPT를 자동 호출하지 않음).
- 승인(`approved`)되지 않은 게시물은 절대 업로드하지 않는다.
- 하루 업로드 상한 기본 **8개**(설정 `daily_cap`), 기준 시간대 `Asia/Seoul`.
- 클라우드(GitHub Actions)에는 Claude·ChatGPT·Gemini 로그인/키를 두지 않는다. 시크릿은 `IG_USER_ID`, `IG_ACCESS_TOKEN`, `GH_SECRETS_PAT`(이 저장소의 Secrets 쓰기 권한만 가진 fine-grained 토큰, 토큰 자동 갱신용) 세 개뿐이다.
- 인스타 토큰과 GitHub 토큰은 노트북 파일·로그·저장소에 절대 쓰지 않는다(마법사가 `gh secret set`의 표준입력으로 바로 전달).
- 키·토큰은 코드/저장소와 분리: `.env`(로컬, git 제외)와 GitHub Secrets.
- 인스타 액세스 토큰은 약 60일마다 갱신, 만료 10일 전부터 승인 화면에 경고.
- Graph API는 공개 접근 가능한 이미지 URL을 요구한다 → `publish/` 이미지는 공개 GitHub 저장소의 raw URL로 제공한다.
- 모든 사용자 화면 문구는 한국어, 사용자는 프로그램 경험이 없으므로 터미널 입력 없이 `start.bat` 더블클릭과 버튼 클릭으로 쓸 수 있어야 한다.
- 안전 문구(`DISCLAIMER`)는 마지막 카드와 캡션에 항상 들어간다. 의학적 과장 표현은 경고하며, AI 점검이 실패하면 "통과"가 아니라 "수동 확인 필요" 경고를 낸다.
- 엔진 순서 기본값 `["claude","codex","gemini"]`, 한쪽 실패 시 다음으로 전환, 평소에는 게시물마다 시작 엔진을 번갈아 쓴다.

## Review Focus

1. 엔진이 JSON이 아닌 글(코드펜스, 앞뒤 설명문, 빈 응답)을 돌려줄 때 → 파싱하거나 1회 재시도하고, 그래도 안 되면 배치를 죽이지 않고 해당 게시물만 실패 처리 (Task 4, Task 7).
2. cron이 늦게 돌거나 두 실행이 겹칠 때 같은 게시물이 두 번 올라가는 것 → 게시 전에 `publishing`으로 기록, 중복 실행 시 건너뜀, 멈춘 `publishing`은 자동 재게시하지 않고 "확인 필요"로 표시 (Task 10).
3. 긴 한글 제목·본문이 카드 밖으로 잘리는 것 → 글자 단위 줄바꿈과 글자 크기 축소, 그래도 넘치면 말줄임 (Task 6).
4. 노트북이 push하는 동안 클라우드가 상태를 커밋해서 생기는 충돌 → `pull --rebase` 후 push, 실패하면 rebase를 중단하고 초보자용 안내 메시지 (Task 10).
5. 배경 풀이 비었거나 손상/너무 작은 이미지가 섞인 경우 → 크래시 없이 그라데이션 템플릿 배경으로 대체하고 "풀 보충 필요" 표시 (Task 6, Task 8).

## File Structure

```
requirements.txt, pytest.ini, settings.yaml, .env.example, .gitignore, start.bat
cardnews/config.py        설정 로드(Settings), 경로/URL 계산
cardnews/models.py        Card, Post, 상태 전이 규칙
cardnews/store.py         data/posts.json 저장소(원자적 쓰기)
cardnews/topics.py        주제 뱅크(카테고리 균형, 중복 방지, AI 추천)
cardnews/seed_topics.yaml 카테고리별 시작 주제
cardnews/engines.py       Claude/Codex CLI, Gemini 엔진 + EngineChain
cardnews/writer.py        글 작성 프롬프트, 파싱, 검증, 재시도
cardnews/safety.py        규칙+AI 점검, 안전 문구
cardnews/backgrounds.py   배경 풀
cardnews/renderer.py      카드 렌더링
cardnews/pipeline.py      배치 생성, 슬롯 배정, 단계 상태
cardnews/web/app.py       Flask 승인 화면 (+ web/templates/*.html)
cardnews/publisher.py     인스타 Graph API 클라이언트
cardnews/sync.py          승인분 내보내기, git push/pull, 상태 가져오기
cardnews/publish_job.py   클라우드 업로드 작업(GitHub Actions 진입점)
cardnews/tokens.py        토큰 만료 추적/갱신
cardnews/setup_check.py   연결 상태 점검
cardnews/mark_check.py    배경 마크 자동 검사(AI 판독 + 모서리 휴리스틱)
cardnews/refresh_job.py   클라우드 토큰 자동 갱신 작업
cardnews/wizard.py        연결 마법사 단계 로직 (+ web/templates/wizard.html)
.github/workflows/publish.yml, .github/workflows/refresh-token.yml
docs/SETUP-GUIDE.md       초보자용 연결 안내
tests/                    모듈별 test_*.py, test_e2e.py
```

---

### Task 1: 프로젝트 뼈대, 설정, 모델, 저장소

**Files:**
- Create: `requirements.txt`, `pytest.ini`, `settings.yaml`, `.env.example`, `.gitignore`, `cardnews/__init__.py`, `cardnews/config.py`, `cardnews/models.py`, `cardnews/store.py`, `tests/conftest.py`, `tests/test_store.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `Settings` (dataclass): `timezone="Asia/Seoul"`, `daily_cap=8`, `slots=["07:30","08:30","12:00","12:40","19:00","20:00"]`, `accent_color="#2E7D5B"`, `font_regular="C:/Windows/Fonts/malgun.ttf"`, `font_bold="C:/Windows/Fonts/malgunbd.ttf"`, `engines=["claude","codex","gemini"]`, `gemini_model: str`, `card_size=(1080,1350)`, `github_repo=""`, `branch="main"`, `api_version: str`, `data_dir=Path("data")`, `pool_dir=Path("data/backgrounds")`, `publish_dir=Path("publish")`; 메서드 `image_url(post_id: str, n: int) -> str` → `https://raw.githubusercontent.com/{github_repo}/{branch}/publish/{post_id}/card_{n:02d}.jpg`.
  - `load_settings(path: Path = Path("settings.yaml")) -> Settings` (없는 키는 기본값, 알 수 없는 키는 `ValueError`).
  - `Card(heading: str, body: str)`.
  - `Post`(dataclass): `id, topic, category, status, cards: list[Card], caption, hashtags: list[str], sources: list[str], warnings: list[str], image_files: list[str], scheduled_at: str|None, engine: str, media_id: str|None, error: str|None, attempts: int, created_at: str`; `status`는 `draft|approved|publishing|published|failed|rejected`.
  - `InvalidTransition(Exception)`; `ALLOWED = {draft:{approved,rejected}, approved:{draft,publishing,rejected}, publishing:{published,failed}, failed:{approved,rejected}}`.
  - `Store(path: Path)`: `add(post) -> None`, `get(id) -> Post`, `update(post) -> None`, `list(status: str|None = None) -> list[Post]`, `transition(id, new_status) -> Post`.

- [ ] **Step 1: Write the failing tests** — `tests/test_store.py`: `test_add_get_roundtrip_keeps_korean_text`, `test_transition_draft_to_published_raises_invalid_transition`, `test_transition_draft_to_approved_ok`, `test_corrupt_json_file_raises_clear_error_and_does_not_overwrite`, `test_write_is_atomic_no_tmp_left`; `tests/test_config.py`: `test_defaults`, `test_unknown_key_raises`, `test_image_url_format` (`Settings(github_repo="me/repo").image_url("p1", 2)` == `https://raw.githubusercontent.com/me/repo/main/publish/p1/card_02.jpg`).
- [ ] **Step 2: Run** `python -m pytest -q` → FAIL (모듈 없음).
- [ ] **Step 3: Implement** 위 인터페이스. `requirements.txt`: Flask, Pillow, requests, PyYAML, tzdata, pytest(Windows는 `zoneinfo`에 tzdata 필요). 저장은 임시 파일에 쓰고 `os.replace`. `.gitignore`: `.env`, `data/`, `.venv/`, `__pycache__/`(`publish/`는 추적). `git init` 실행.
- [ ] **Step 4: Run** `python -m pytest -q` → PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: scaffold, settings, post model, store"`

---

### Task 2: 주제 뱅크

**Files:** Create `cardnews/topics.py`, `cardnews/seed_topics.yaml`, `tests/test_topics.py`

**Interfaces:**
- Consumes: `Store`, `Post` (Task 1); `EngineChain.generate` (Task 3, 테스트에서는 가짜).
- Produces: `CATEGORIES = ["음식·영양제","운동·다이어트","수면·스트레스·멘탈","중장년·시니어 건강","신기한 과학 상식"]`; `Topic(text: str, category: str)`; `TopicBank(path: Path, seed_path: Path)` 메서드 `add_topics(category, topics: list[str]) -> int`(중복 제외 추가 수), `is_duplicate(text: str) -> bool`(공백·기호 제거 후 `difflib` 유사도 ≥ 0.85), `next_topics(n: int, recent_categories: list[str]) -> list[Topic]`(최근에 덜 쓴 카테고리 우선, 사용한 주제 제외), `mark_used(text) -> None`, `suggest(chain, category: str, n: int) -> list[str]`(엔진 응답을 줄 단위로 파싱, 번호·불릿 제거, 중복 제외).

- [ ] **Step 1: Write the failing tests:** `test_next_topics_five_picks_cover_all_categories`, `test_used_topic_not_returned_again`, `test_is_duplicate_true_for_near_identical_korean_titles`, `test_recent_categories_deprioritized`, `test_suggest_strips_bullets_and_numbers_and_drops_duplicates`, `test_seed_has_at_least_10_topics_per_category`.
- [ ] **Step 2: Run** `python -m pytest tests/test_topics.py -q` → FAIL.
- [ ] **Step 3: Implement** `topics.py`; `seed_topics.yaml`에 카테고리당 10개 이상 한국어 주제(과장 없는 일반 건강·과학 상식) 작성.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: topic bank"`

---

### Task 3: 글 엔진 체인 (Claude CLI, Codex CLI, Gemini)

**Files:** Create `cardnews/engines.py`, `tests/test_engines.py`

**Interfaces:**
- Produces: `EngineError(Exception)`, `AllEnginesFailed(Exception)`(`.errors: dict[str,str]`); `TextEngine` 프로토콜 `name: str`, `generate(prompt: str, timeout: int = 180) -> str`; `ClaudeCliEngine(runner=subprocess.run)`, `CodexCliEngine(runner=subprocess.run)`, `GeminiEngine(api_key: str, model: str, http=requests)`; `EngineChain(engines: list[TextEngine])` 메서드 `generate(prompt: str, start: int = 0) -> tuple[str, str]`(반환: 텍스트, 사용한 엔진 이름; `start`부터 순환하며 시도); `build_chain(settings: Settings, env: dict, which=shutil.which) -> EngineChain`(PATH에 CLI가 없거나 `GEMINI_API_KEY`가 없는 엔진은 제외, 하나도 없으면 `AllEnginesFailed`).

- [ ] **Step 1: Verify CLI flags:** `claude -p --help`, `codex exec --help`를 실행해 비대화형 호출·표준입력 전달 방식을 확인하고 `engines.py` 상단 docstring에 기록한다. Gemini REST 엔드포인트와 무료 모델명을 Google 공식 문서에서 확인해 `settings.yaml`의 `gemini_model`에 넣는다.
- [ ] **Step 2: Write the failing tests** (가짜 `runner`/`http`): `test_claude_engine_returns_stdout`, `test_nonzero_exit_raises_engine_error`, `test_empty_output_raises_engine_error`, `test_output_containing_usage_limit_message_raises_engine_error`, `test_timeout_raises_engine_error`, `test_chain_falls_back_to_next_engine_on_error`, `test_chain_start_index_rotates_first_engine`, `test_chain_all_fail_lists_each_engine_error`, `test_build_chain_skips_missing_cli_and_missing_gemini_key`.
- [ ] **Step 3: Run** `python -m pytest tests/test_engines.py -q` → FAIL.
- [ ] **Step 4: Implement** 위 클래스. CLI 엔진은 `subprocess.run(..., capture_output=True, text=True, encoding="utf-8", timeout=timeout)`; 한도 초과 문구(예: "limit", "quota", "rate")가 출력에 있으면 `EngineError`.
- [ ] **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** `git commit -am "feat: text engine chain with fallback"`

---

### Task 4: 글 작성기

**Files:** Create `cardnews/writer.py`, `tests/test_writer.py`

**Interfaces:**
- Consumes: `EngineChain` (Task 3), `Topic` (Task 2), `Post`, `Card` (Task 1).
- Produces: `WriterError(Exception)`; `STYLES = ["질문형","체크리스트형","숫자로 보는 형","흔한 오해 바로잡기형"]`; `parse_post_json(text: str) -> dict`(코드펜스·앞뒤 설명문 제거 후 첫 JSON 객체 파싱, 실패 시 `WriterError`); `validate_post_dict(d: dict) -> None`(본문 카드 4~6장, `heading` ≤ 20자, `body` ≤ 90자, `caption` ≤ 2000자, `hashtags` 5~15개이며 `#`로 시작, `sources` 리스트); `generate_post(chain: EngineChain, topic: Topic, index: int) -> Post`(스타일은 `STYLES[index % 4]`, 시작 엔진은 `index`, 파싱·검증 실패 시 오류 내용을 프롬프트에 덧붙여 **1회 재시도**, 다시 실패하면 `WriterError`; 결과는 `status="draft"`, `engine`에 사용한 엔진 이름).

- [ ] **Step 1: Write the failing tests** (가짜 chain): `test_parse_plain_json`, `test_parse_json_in_code_fence`, `test_parse_json_with_surrounding_prose`, `test_parse_empty_raises_writer_error`, `test_validate_rejects_7_cards`, `test_validate_rejects_heading_over_20_chars`, `test_generate_retries_once_with_error_in_prompt_then_succeeds`, `test_generate_raises_after_second_invalid_response`, `test_style_rotates_by_index`, `test_generated_post_is_draft_with_engine_name`.
- [ ] **Step 2: Run** `python -m pytest tests/test_writer.py -q` → FAIL.
- [ ] **Step 3: Implement.** 프롬프트에는 주제, 카테고리, 스타일, 한국어, 과장 금지("완치·예방·치료 보장 표현 금지"), 출처 후보 요구, 출력 JSON 스키마(`title, cards[{heading, body}], caption, hashtags, sources`)를 넣는다.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: post writer with parse, validate, retry"`

---

### Task 5: 안전 검사

**Files:** Create `cardnews/safety.py`, `tests/test_safety.py`

**Interfaces:**
- Consumes: `Post` (Task 1), `EngineChain` (Task 3).
- Produces: `DISCLAIMER = "※ 일반적인 건강 정보이며 의학적 진단·치료를 대신하지 않습니다. 증상이 있다면 전문가와 상담하세요."`; `BANNED_PATTERNS: dict[str, str]`(정규식 → 이유; 완치, 암 예방/치료, 만병통치, 기적, 특효, 100% 효과, 병원 안 가도, 약 끊어도 등); `check_post(post: Post) -> list[str]`(제목·카드·캡션 전체 검사, 경고 문자열 목록); `ai_check(chain: EngineChain, post: Post) -> list[str]`(엔진에 "과장·허위·단정 표현" 점검을 요청, 응답 파싱 실패 시 `["AI 점검 실패: 수동 확인 필요"]` 반환); `apply_disclaimer(post: Post) -> Post`(캡션 끝에 `DISCLAIMER` 추가, **여러 번 호출해도 한 번만**); `run_safety(chain, post) -> Post`(규칙 + AI 경고를 `post.warnings`에 합치고 안전 문구 적용).

- [ ] **Step 1: Write the failing tests:** `test_check_flags_암_예방`, `test_check_flags_완치`, `test_check_clean_post_has_no_warnings`, `test_check_scans_caption_and_cards`, `test_apply_disclaimer_is_idempotent`, `test_ai_check_unparseable_reply_returns_manual_review_warning`, `test_run_safety_merges_rule_and_ai_warnings`.
- [ ] **Step 2: Run** `python -m pytest tests/test_safety.py -q` → FAIL.
- [ ] **Step 3: Implement** `safety.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: safety checks and disclaimer"`

---

### Task 6: 배경 풀과 카드 렌더러

**Files:** Create `cardnews/backgrounds.py`, `cardnews/renderer.py`, `tests/test_backgrounds.py`, `tests/test_renderer.py`

**Interfaces:**
- Consumes: `Settings`, `Post`, `Card` (Task 1), `DISCLAIMER` (Task 5).
- Produces:
  - `BackgroundPool(pool_dir: Path, history_path: Path)`: `list_images() -> list[Path]`(열 수 없는 파일, 너비 < 1080, 제외 목록에 있는 파일은 건너뜀), `pick(recent: int = 10) -> Path | None`(최근 `recent`번 쓴 파일 제외, 없으면 None), `mark_used(name: str) -> None`, `exclude(name: str) -> None`, `size() -> int`.
  - `wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]`(글자 단위 줄바꿈), `fit_text(text, font_path: str, max_width: int, max_height: int, start_size: int, min_size: int) -> tuple[list[str], ImageFont.FreeTypeFont]`(줄어도 넘치면 마지막 줄 `…` 처리).
  - `RenderResult(files: list[Path], background: str | None, used_fallback: bool)`; `render_post(post: Post, pool: BackgroundPool, settings: Settings, out_dir: Path) -> RenderResult`(표지 → 본문 카드 → 마무리 카드[`DISCLAIMER`와 출처 요약], 파일명 `card_01.jpg`…, 1080x1350, 흰 반투명 패널 위에 큰 글씨 + 포인트 색 1개, 배경 이미지는 중앙 크롭 후 저장 시 메타데이터 제거).

- [ ] **Step 1: Write the failing tests:** `test_pool_skips_corrupt_and_too_small_images`, `test_pool_pick_avoids_recently_used`, `test_pool_exclude_removes_from_list`, `test_pool_pick_returns_none_when_empty`, `test_wrap_text_every_line_within_max_width`, `test_fit_text_shrinks_then_ellipsizes_overflow`, `test_render_outputs_6_to_8_jpegs_of_1080x1350`, `test_render_empty_pool_uses_gradient_and_sets_used_fallback`, `test_render_corrupt_background_does_not_raise`, `test_render_output_has_no_exif_and_no_c2pa_marker`, `test_last_card_contains_disclaimer_text`(렌더 함수에 넘기는 텍스트 목록으로 검증하거나 `last_card_lines` 헬퍼로 노출).
- [ ] **Step 2: Run** `python -m pytest tests/test_backgrounds.py tests/test_renderer.py -q` → FAIL.
- [ ] **Step 3: Implement.** 폰트는 `settings.font_regular/font_bold`; 파일이 없으면 명확한 오류. 배경은 중앙 크롭 전에 가장자리 4%를 먼저 잘라낸다(모서리 마크 이중 방지). 마크 자동 검사는 Task 12에서 `BackgroundPool`에 붙인다.
- [ ] **Step 4: Run** → PASS. 그리고 샘플 게시물 하나를 렌더링해 `data/sample/`에 저장하고 **사용자에게 이미지를 보여 디자인 확인**을 받는다.
- [ ] **Step 5: Commit** `git commit -am "feat: background pool and card renderer"`

---

### Task 7: 파이프라인(배치 생성, 슬롯 배정, 단계 상태)

**Files:** Create `cardnews/pipeline.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `TopicBank`, `EngineChain`, `generate_post`, `run_safety`, `render_post`, `BackgroundPool`, `Store`, `Settings`.
- Produces: `STAGES = ["topic","write","safety","image","approval","upload"]`; `StageTracker(path: Path)`: `set(stage: str, state: str, message: str = "") -> None`(`state`는 `pending|running|done|failed`), `get() -> dict[str, dict]`; `generate_batch(n: int, settings, store, bank, chain, pool, tracker, now: datetime) -> list[Post]`(주제 n개 선정 → 게시물마다 작성·안전 검사·렌더링 → `data/images/<post.id>/`에 저장 → `Post.image_files` 채워 `draft`로 저장; **게시물 하나가 실패해도 나머지는 계속**, 실패는 `tracker`에 단계와 메시지를 남김); `assign_slots(count: int, day: date, settings: Settings) -> list[str]`(ISO8601 +09:00 문자열, `settings.slots` 순서대로, `count > daily_cap`이면 `ValueError`); `pipeline_status(store: Store, tracker: StageTracker) -> dict[str, str]`(`approval`: 초안 없음이면 `done`; `upload`: 승인분이 모두 게시되면 `done`, 실패가 있으면 `failed`).

- [ ] **Step 1: Write the failing tests** (가짜 chain/bank/pool, 임시 폴더): `test_generate_batch_returns_n_drafts_in_distinct_categories`, `test_one_writer_failure_keeps_other_posts_and_marks_write_failed`, `test_engine_returns_garbage_for_one_post_does_not_abort_batch`, `test_posts_have_image_files_and_disclaimer_in_caption`, `test_assign_slots_uses_settings_order_with_kst_offset`, `test_assign_slots_over_daily_cap_raises`, `test_pipeline_status_marks_upload_failed_when_any_post_failed`.
- [ ] **Step 2: Run** `python -m pytest tests/test_pipeline.py -q` → FAIL.
- [ ] **Step 3: Implement** `pipeline.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: batch pipeline, slots, stage status"`

---

### Task 8: 승인 화면 (Flask)

**Files:** Create `cardnews/web/__init__.py`, `cardnews/web/app.py`, `cardnews/web/templates/{base,index,setup}.html`, `tests/test_web.py`

**Interfaces:**
- Consumes: `Store`, `generate_batch`, `assign_slots`, `pipeline_status`, `run_safety`, `render_post`, `BackgroundPool`, `Settings`.
- Produces: `Deps`(dataclass: `settings, store, bank, chain, pool, tracker, now: Callable[[], datetime]`); `create_app(deps: Deps) -> Flask`; 라우트: `GET /`(상단 파이프라인 진행 막대 + 초안/승인/실패 카드 목록, 경고 표시, 배경 풀 개수와 "풀 보충 필요" 안내), `POST /generate`(폼 `n`), `POST /post/<id>/edit`(제목·카드 문구·캡션 수정 → 안전 검사 재실행 → 카드 다시 렌더링), `POST /post/<id>/approve`(폼 `scheduled_at`, `confirm_warnings`), `POST /post/<id>/reject`, `POST /post/<id>/background`(`action=regen|template|exclude`), `POST /post/<id>/retry`(실패 건을 `approved`로), `POST /sync`(Task 10의 `sync.push` 호출), `GET /images/<id>/<n>`(JPEG 제공), `GET /setup`(Task 11 점검 결과 표시). 모든 문구 한국어, JS 없이 폼 버튼만 사용.

- [ ] **Step 1: Write the failing tests** (Flask 테스트 클라이언트, 가짜 deps): `test_index_shows_pipeline_bar_and_posts`, `test_approve_sets_status_and_scheduled_at`, `test_approve_with_warnings_requires_confirm_flag`, `test_approve_rejects_when_daily_cap_would_be_exceeded_with_korean_message`, `test_approve_without_time_uses_next_free_slot`, `test_edit_reruns_safety_and_rerenders`, `test_reject_sets_status_rejected`, `test_background_exclude_marks_pool_and_rerenders_with_other_image`, `test_index_shows_pool_refill_notice_when_pool_below_10`, `test_image_route_serves_jpeg`, `test_generate_calls_pipeline_with_n`.
- [ ] **Step 2: Run** `python -m pytest tests/test_web.py -q` → FAIL.
- [ ] **Step 3: Implement** 앱 팩토리와 템플릿(큰 버튼, 승인/수정/삭제/다시 만들기 분명히 구분). `python -m cardnews.web.app`으로 `localhost:5000` 실행, 브라우저 자동 열기.
- [ ] **Step 4: Run** → PASS. 서버를 띄워 브라우저 화면을 직접 확인(스크린샷)하고 사용자에게 보여준다.
- [ ] **Step 5: Commit** `git commit -am "feat: approval web UI"`

---

### Task 9: 인스타 Graph API 클라이언트

**Files:** Create `cardnews/publisher.py`, `tests/test_publisher.py`

**Interfaces:**
- Produces: `PublishError(Exception)`(`stage: str`, `retryable: bool`, `container_ids: list[str]`); `InstagramClient(ig_user_id: str, access_token: str, api_version: str, http=requests, sleep=time.sleep, base_url: str = "https://graph.instagram.com")`: `publish_carousel(image_urls: list[str], caption: str) -> str`(반환: 게시된 media id). 순서: 각 이미지 `POST /{user}/media`(`image_url`, `is_carousel_item=true`) → 각 컨테이너 `status_code`가 `FINISHED`가 될 때까지 폴링(최대 60초, `ERROR/EXPIRED`는 실패) → 부모 `POST /{user}/media`(`media_type=CAROUSEL`, `children`=쉼표 연결, `caption`) → 폴링 → `POST /{user}/media_publish`(`creation_id`). 입력 검증: 이미지 2~10장, 확장자 `.jpg/.jpeg`, 캡션 ≤ 2200자 → 위반 시 `retryable=False`인 `PublishError`.

- [ ] **Step 1: Verify the API:** Meta 공식 문서에서 현재 Instagram 콘텐츠 게시(캐러셀) 엔드포인트, 필수 권한(`instagram_business_content_publish` 등), 안정 버전을 확인해 `publisher.py` docstring과 `settings.yaml`의 `api_version`에 기록한다. 문서와 다르면 위 인터페이스의 호출 순서·파라미터를 문서에 맞춘다.
- [ ] **Step 2: Write the failing tests** (요청을 기록하는 가짜 `http`): `test_calls_in_expected_order_with_expected_params`, `test_children_param_is_comma_joined_container_ids`, `test_polls_until_finished`, `test_poll_timeout_raises_retryable_error`, `test_api_error_json_raises_publish_error_with_stage`, `test_rejects_png_url`, `test_rejects_one_image_and_eleven_images`, `test_rejects_caption_over_2200`, `test_error_carries_container_ids_created_so_far`.
- [ ] **Step 3: Run** `python -m pytest tests/test_publisher.py -q` → FAIL.
- [ ] **Step 4: Implement** `publisher.py`(액세스 토큰은 로그·예외 메시지에 노출하지 않음).
- [ ] **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** `git commit -am "feat: instagram carousel publisher"`

---

### Task 10: 내보내기·동기화·클라우드 업로드 작업

**Files:** Create `cardnews/sync.py`, `cardnews/publish_job.py`, `.github/workflows/publish.yml`, `tests/test_sync.py`, `tests/test_publish_job.py`, `tests/test_workflow.py`

**Interfaces:**
- Consumes: `Settings.image_url`, `Post`, `Store`, `InstagramClient`, `PublishError`.
- Produces:
  - `export_approved(post: Post, images_dir: Path, settings: Settings) -> Path`: `publish/<id>/card_NN.jpg` 복사 + `post.json`(`id, status, scheduled_at, caption, image_urls, media_id, published_at, container_ids, error`) 작성, `post.json` 경로 반환(승인 상태가 아니면 `ValueError`).
  - `SyncError(Exception)`(한국어 안내 메시지); `push(repo_dir: Path, message: str) -> None`(`git pull --rebase` → `git add publish` → commit → push; 충돌 시 `git rebase --abort` 후 `SyncError`); `pull_statuses(settings: Settings, store: Store) -> int`(`publish/*/post.json`의 상태·`media_id`·`error`를 로컬 `Store`에 반영, 갱신 건수 반환).
  - `QueuedPost`(dataclass: `path: Path`, `data: dict`); `load_queue(publish_dir: Path) -> list[QueuedPost]`; `due_posts(queue, now: datetime) -> list[QueuedPost]`(`status=="approved"`이고 `scheduled_at <= now`, 예약 시각 순); `run(publish_dir: Path, client, now: datetime, daily_cap: int, dry_run: bool = False) -> list[dict]`(오늘(KST) `published_at` 건수 + 이번 실행 건수가 `daily_cap` 이상이면 중단; **API 호출 전에 `status="publishing"`을 파일에 기록**; 성공 → `published`, `media_id`, `published_at`; `retryable` 오류는 1회 재시도 후 `failed`와 `error`; 이미 `publishing`이고 30분 넘게 지난 건은 **자동 재게시하지 않고** `failed` + `error="확인 필요: 인스타에 올라갔는지 직접 확인하세요"`로 표시); `main() -> None`(환경변수 `IG_USER_ID`, `IG_ACCESS_TOKEN`, `CARDNEWS_DRY_RUN`).
  - `.github/workflows/publish.yml`: `cron: "*/15 * * * *"` + `workflow_dispatch`, `concurrency: {group: publish, cancel-in-progress: false}`, `permissions: contents: write`, Python 설치 후 `requirements`의 `requests`만 설치, `python -m cardnews.publish_job`, 변경된 `publish/`를 `github-actions[bot]`으로 커밋·push(`git pull --rebase` 후).

- [ ] **Step 1: Write the failing tests:** `test_sync.py`(임시 bare 원격 + 두 작업 폴더 사용): `test_export_approved_writes_images_and_post_json_with_raw_urls`, `test_export_rejects_non_approved_post`, `test_push_succeeds_when_remote_has_unrelated_new_commit`, `test_push_conflict_aborts_rebase_and_raises_sync_error_in_korean`, `test_pull_statuses_updates_local_store_from_post_json`; `test_publish_job.py`(가짜 client, 고정 `now`): `test_only_approved_and_due_posts_are_published`, `test_unapproved_post_never_published_even_if_due`, `test_marks_publishing_before_calling_api`, `test_second_run_does_not_republish_published_post`, `test_overlapping_run_skips_post_already_publishing`, `test_stale_publishing_marked_failed_needs_check_and_not_republished`, `test_daily_cap_stops_at_8_counting_today_kst`, `test_retryable_error_retried_once_then_failed_with_error`, `test_dry_run_calls_no_api_and_changes_no_status`, `test_late_cron_still_publishes_overdue_post_in_order`; `test_workflow.py`: `test_workflow_has_cron_concurrency_contents_write_and_only_instagram_secrets`.
- [ ] **Step 2: Run** `python -m pytest tests/test_sync.py tests/test_publish_job.py tests/test_workflow.py -q` → FAIL.
- [ ] **Step 3: Implement** `sync.py`, `publish_job.py`, 워크플로 파일. `Settings.github_repo`가 비어 있으면 `export_approved`가 안내 메시지와 함께 실패.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: export, git sync, cloud publish job and workflow"`

---

### Task 11: 토큰 추적, 연결 점검, 초보자 가이드, 실행 파일

**Files:** Create `cardnews/tokens.py`, `cardnews/setup_check.py`, `docs/SETUP-GUIDE.md`, `start.bat`, `tests/test_tokens.py`, `tests/test_setup_check.py`; Modify `cardnews/web/app.py`(`/setup` 연결, 토큰 경고 배너)

**Interfaces:**
- Consumes: `Settings`, `BackgroundPool.size`.
- Produces: `TokenInfo(issued_at: datetime, expires_at: datetime)`; `load_token_info(path: Path) -> TokenInfo | None`; `save_token_info(path: Path, info: TokenInfo) -> None`(**토큰 값은 저장하지 않음**, 날짜만); `days_left(info: TokenInfo, now: datetime) -> int`; `needs_warning(info: TokenInfo | None, now: datetime, threshold: int = 10) -> bool`(정보 없음도 경고); `refresh_token(access_token: str, api_version: str, http=requests) -> dict`(공식 갱신 엔드포인트 호출, 새 토큰과 만료 초 반환; 호출 형식은 Task 9에서 확인한 문서 기준); `CheckResult(name: str, ok: bool, hint: str)`; `run_checks(settings: Settings, env: dict, which=shutil.which, runner=subprocess.run, now: datetime | None = None) -> list[CheckResult]`(Python ≥ 3.11, 맑은 고딕 파일, `claude`/`codex` 명령, Gemini 키(선택), `git`, `github_repo` 설정과 원격, 배경 풀 ≥ 10장, `IG_USER_ID`/`IG_ACCESS_TOKEN`, 토큰 남은 일수).

- [ ] **Step 1: Write the failing tests:** `test_days_left_counts_whole_days`, `test_needs_warning_at_10_days_and_when_unknown`, `test_save_token_info_does_not_write_secret`, `test_refresh_token_returns_new_token_and_expiry`, `test_run_checks_reports_missing_claude_with_korean_hint`, `test_run_checks_all_ok_with_fakes`, `test_setup_page_lists_each_check_and_hint`, `test_index_shows_token_warning_banner_when_close_to_expiry`.
- [ ] **Step 2: Run** `python -m pytest tests/test_tokens.py tests/test_setup_check.py tests/test_web.py -q` → FAIL.
- [ ] **Step 3: Implement** 위 모듈과 `/setup` 페이지, 토큰 경고 배너.
- [ ] **Step 4: Write `docs/SETUP-GUIDE.md`**(한국어, 마법사가 자동으로 못 하는 부분만 화면 순서대로): Python 설치(마법사 실행 전 1회) → 메타 개발자 앱 만들기와 인스타 프로페셔널 계정 연결, 장기 토큰 발급 → GitHub fine-grained 토큰 만들기(이 저장소만, 권한 "Secrets: Read and write"만) → ChatGPT 앱에서 배경 20~30장 만들기(프롬프트 예시 포함, "글씨·로고·워터마크 없는 배경"). 나머지 연결은 마법사(Task 14)가 처리한다. 메타 화면과 단계는 Task 9에서 확인한 문서에 맞춘다.
- [ ] **Step 5: Write `start.bat`:** `.venv`가 없으면 생성하고 `requirements.txt` 설치 후 `python -m cardnews.web.app` 실행, 기본 브라우저로 `http://localhost:5000` 열기. 바탕화면 바로가기 만드는 법을 가이드에 추가.
- [ ] **Step 6: Run** `python -m pytest -q` → 전체 PASS. `start.bat`을 더블클릭 방식으로 실행해 브라우저가 열리는지 확인.
- [ ] **Step 7: Commit** `git add -A && git commit -m "feat: token tracking, setup checks, guide, launcher"`

---

### Task 12: 배경 마크 자동 검사

**Files:** Create `cardnews/mark_check.py`, `tests/test_mark_check.py`; Modify `cardnews/backgrounds.py`, `cardnews/web/app.py`, `cardnews/web/templates/index.html`

**Interfaces:**
- Consumes: `BackgroundPool` (Task 6), CLI 러너 방식(Task 3의 `runner` 주입 패턴).
- Produces: `ScreenResult(name: str, has_mark: bool, method: str, reason: str)`(`method`는 `ai|heuristic|manual`); `corner_anomaly(path: Path, patch_ratio: float = 0.12, factor: float = 3.0) -> tuple[bool, str]`(네 모서리 패치의 엣지 밀도가 내부 패치 중앙값의 `factor`배를 넘으면 True); `ai_screen(path: Path, runner=subprocess.run, which=shutil.which) -> ScreenResult | None`(Claude CLI에 파일 읽기만 허용해 "글씨·로고·워터마크 여부"를 JSON으로 질문, Claude가 없거나 실패하면 Codex의 이미지 첨부로 시도, 둘 다 실패하면 None); `MarkScreener(cache_path: Path, ai=ai_screen, heuristic=corner_anomaly)`: `screen(path: Path) -> ScreenResult`(캐시 키는 파일 내용 해시, AI 결과가 없으면 휴리스틱), `override(name: str, has_mark: bool) -> None`(사용자 판정, `method="manual"`, 이후 재검사로 덮어쓰지 않음), `screen_new(paths: list[Path]) -> list[ScreenResult]`. `BackgroundPool(..., screener: MarkScreener | None = None)`: `list_images()`가 `has_mark=True`인 이미지를 제외; `flagged() -> list[ScreenResult]`.
- 웹: `GET /`에 "마크 감지로 제외된 배경 N장" 영역(썸네일, 이유, "마크 없음으로 표시" 버튼) → `POST /backgrounds/<name>/override`(폼 `has_mark`). 승인 화면을 열 때 새 배경만 검사한다.

- [ ] **Step 1: Verify CLI image input:** `claude -p --help`에서 도구 허용 플래그(파일 읽기만 허용)를, `codex exec --help`에서 이미지 첨부 플래그를 확인해 `mark_check.py` docstring에 기록한다.
- [ ] **Step 2: Write the failing tests** (Pillow로 만든 합성 이미지, 가짜 runner): `test_corner_anomaly_false_for_plain_gradient`, `test_corner_anomaly_true_for_text_drawn_in_bottom_right_corner`, `test_ai_screen_parses_json_reply`, `test_ai_screen_returns_none_when_cli_missing`, `test_ai_screen_falls_back_to_codex_when_claude_fails`, `test_screener_uses_heuristic_when_ai_unavailable`, `test_screener_caches_by_content_hash_and_calls_ai_once`, `test_manual_override_survives_rescreen`, `test_pool_excludes_flagged_images`, `test_index_lists_flagged_backgrounds_with_override_button`.
- [ ] **Step 3: Run** `python -m pytest tests/test_mark_check.py tests/test_backgrounds.py tests/test_web.py -q` → FAIL.
- [ ] **Step 4: Implement** 위 인터페이스.
- [ ] **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** `git commit -am "feat: automatic watermark screening for background pool"`

---

### Task 13: 토큰 자동 갱신 (클라우드)

**Files:** Create `cardnews/refresh_job.py`, `.github/workflows/refresh-token.yml`, `tests/test_refresh_job.py`; Modify `cardnews/sync.py`(`pull_statuses`가 토큰 상태도 읽음), `cardnews/web/app.py`(배너가 `publish/_token_status.json` 사용), `tests/test_workflow.py`

**Interfaces:**
- Consumes: `refresh_token`, `TokenInfo`, `days_left`, `needs_warning` (Task 11).
- Produces: `TOKEN_STATUS_FILE = "publish/_token_status.json"`(내용: `refreshed_at`, `expires_at`, `ok`, `error`; **토큰 값 없음**); `run(access_token: str, api_version: str, status_path: Path, set_secret: Callable[[str, str], None], now: datetime, http=requests) -> dict`(갱신 성공 → `set_secret("IG_ACCESS_TOKEN", new)` 호출, 상태 파일 `ok=true`; 실패 → 시크릿을 바꾸지 않고 `ok=false`와 `error` 기록, 종료 코드 1); `gh_set_secret(name: str, value: str, repo: str, runner=subprocess.run) -> None`(`gh secret set NAME --repo REPO`에 값은 **표준입력**으로 전달); `main() -> None`(환경변수 `IG_ACCESS_TOKEN`, `GH_TOKEN`=`GH_SECRETS_PAT`, `GITHUB_REPOSITORY`; 새 토큰은 출력 전 `::add-mask::`).
- `.github/workflows/refresh-token.yml`: `cron: "0 3 * * 1"`(매주 월요일) + `workflow_dispatch`, `concurrency: {group: refresh-token}`, `permissions: contents: write`, `python -m cardnews.refresh_job`, 상태 파일만 커밋·push.
- 로컬: `load_token_status(settings) -> TokenInfo | None`; 승인 화면 배너는 "토큰 남은 일수 N일", 갱신 실패 또는 10일 이하면 빨간 경고와 "마법사에서 토큰 다시 입력" 링크.

- [ ] **Step 1: Write the failing tests:** `test_successful_refresh_sets_secret_and_writes_status_without_token`, `test_failed_refresh_keeps_secret_and_records_error`, `test_status_file_never_contains_token_string`, `test_gh_set_secret_passes_value_via_stdin_not_argv`, `test_main_masks_new_token_in_output`, `test_banner_shows_days_left_from_status_file`, `test_banner_red_when_refresh_failed`, `test_refresh_workflow_weekly_cron_uses_pat_secret_and_contents_write`.
- [ ] **Step 2: Run** `python -m pytest tests/test_refresh_job.py tests/test_workflow.py tests/test_web.py -q` → FAIL.
- [ ] **Step 3: Implement** 위 인터페이스와 워크플로.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -am "feat: weekly cloud token refresh"`

---

### Task 14: 클릭형 연결 마법사

**Files:** Create `cardnews/wizard.py`, `cardnews/web/templates/wizard.html`, `tests/test_wizard.py`; Modify `cardnews/web/app.py`, `cardnews/web/templates/base.html`(상단 "연결 설정" 메뉴)

**Interfaces:**
- Consumes: `run_checks`, `CheckResult` (Task 11), `gh_set_secret` (Task 13), `Settings`, `load_settings`.
- Produces: `STEPS = ["check","claude","codex","gemini","github","instagram","secrets","backgrounds","done"]`; `WizardState(path: Path)`: `current() -> str`, `complete(step: str) -> None`, `completed() -> list[str]`(중간에 꺼도 이어짐); `open_console(command: list[str], popen=subprocess.Popen) -> None`(새 콘솔 창에서 로그인 명령 실행: `claude`, `codex login`, `gh auth login`); `save_env_value(env_path: Path, key: str, value: str) -> None`(`.env`에 해당 키만 추가·교체, Gemini 키 전용); `create_repo(name: str, runner=subprocess.run) -> str`(`gh repo create NAME --public --source . --push`, 반환 `owner/name`, 이미 있으면 원격만 연결); `verify_instagram(ig_user_id: str, token: str, api_version: str, http=requests) -> str`(계정 사용자명 반환, 실패 시 한국어 오류); `register_secrets(values: dict[str, str], repo: str, set_secret=gh_set_secret) -> None`; `open_folder(path: Path) -> None`(`os.startfile`).
- 라우트: `GET /wizard`(현재 단계 화면, 완료 단계 체크 표시), `POST /wizard/<step>`(단계별 버튼·입력 처리 후 다음 단계로). 각 단계에 "다시 확인"·"건너뛰기(선택 단계만: gemini)" 버튼. 인스타 단계는 ID·토큰 입력 → `verify_instagram`으로 사용자명 표시 → 확인 버튼에서 `register_secrets`로 `IG_USER_ID`, `IG_ACCESS_TOKEN`, `GH_SECRETS_PAT`을 바로 등록하고 **어떤 파일에도 저장하지 않음**. GitHub 단계에서 `settings.yaml`의 `github_repo`를 채움. `gh`가 없으면 설치 안내와 "다시 확인" 버튼을 보여준다.

- [ ] **Step 1: Write the failing tests** (가짜 runner/popen/http, Flask 클라이언트): `test_state_resumes_at_first_incomplete_step`, `test_open_console_uses_new_console_window`, `test_save_env_value_replaces_only_that_key`, `test_create_repo_returns_owner_name_and_updates_settings`, `test_create_repo_existing_repo_only_sets_remote`, `test_verify_instagram_returns_username`, `test_verify_instagram_bad_token_shows_korean_error`, `test_instagram_step_registers_three_secrets_and_writes_no_file`(임시 폴더 전체에서 토큰 문자열이 나오지 않음을 단언), `test_gemini_step_can_be_skipped`, `test_github_step_shows_install_hint_when_gh_missing`, `test_done_step_runs_all_checks`.
- [ ] **Step 2: Run** `python -m pytest tests/test_wizard.py -q` → FAIL.
- [ ] **Step 3: Implement** `wizard.py`, 라우트, 템플릿(단계 진행 막대, 큰 버튼, 단계마다 한두 문장 설명).
- [ ] **Step 4: Run** → PASS. 서버를 띄워 마법사 화면을 스크린샷으로 확인하고 사용자에게 보여준다.
- [ ] **Step 5: Commit** `git commit -am "feat: click-through setup wizard"`

---

### Task 15: 종단 간 검증과 첫 실제 게시

**Files:** Create `tests/test_e2e.py`

- [ ] **Step 1: Write the failing test** `test_full_flow_with_fakes`: 가짜 엔진 3개, 임시 풀(이미지 3장), 가짜 `InstagramClient`, 임시 git 원격으로 `generate_batch(5)` → 웹 클라이언트로 전부 승인 → `export_approved` + `push` → 시각을 지난 `now`로 `publish_job.run` → `pull_statuses` 후 로컬 `Store`의 5개가 모두 `published`이고 가짜 client가 정확히 5번 호출됨을 단언. 추가 `test_nothing_published_without_approval`.
- [ ] **Step 2: Run** `python -m pytest tests/test_e2e.py -q` → FAIL → 필요한 연결 코드를 보완해 PASS.
- [ ] **Step 3: 실제 연결과 엔진 점검(사용자 노트북):** 사용자가 마법사(`/wizard`)를 끝까지 진행하고 `/setup` 점검이 모두 통과하는지 확인한다. 실제 Claude·Codex로 게시물 1개를 생성해 글 품질·안전 경고·카드 이미지를 사용자에게 보여 확인받는다. 배경 풀에 넣은 이미지의 마크 검사 결과도 확인한다.
- [ ] **Step 4: 드라이런과 토큰 갱신 확인:** 게시 워크플로를 `workflow_dispatch`로 `CARDNEWS_DRY_RUN=1` 실행해 로그에 "게시 예정" 목록만 찍히고 상태가 바뀌지 않는지 확인한다. 토큰 갱신 워크플로를 `workflow_dispatch`로 한 번 실행해 `publish/_token_status.json`이 `ok=true`가 되고 승인 화면의 남은 일수가 갱신되는지 확인한다(토큰 발급 후 24시간이 지나야 갱신 가능하므로, 그 전이면 다음 날 확인).
- [ ] **Step 5: 첫 실제 게시 1건:** 사용자가 승인한 1건만 가까운 시각으로 예약해 cron이 올리는지 확인하고, 인스타 앱에서 캐러셀이 정상 표시되는지(이미지 순서, 캡션, 안전 문구) 사용자에게 확인받는다. 확인 후에 하루 5개 이상 운영으로 넓힌다.
- [ ] **Step 6: Commit** `git add -A && git commit -m "test: end-to-end flow and first-post checklist"`

---

## Self-Review (spec 대조)

- 주제 뱅크 → Task 2 / 글 작성기(Claude→Codex→Gemini, 번갈아 쓰기, 한도 확인) → Task 3·4 / 안전 검사 → Task 5 / 카드 제작기·배경 풀·메타데이터 제거·대체 배경·가장자리 크롭 → Task 6 / 마크 자동 검사 → Task 12 / 승인 화면·진행 상태 시각화·배경 교체 → Task 7·8 / 업로더·재시도·실패 기록 → Task 9·10 / 토큰 추적 → Task 11, 자동 갱신 → Task 13 / 클릭형 연결 마법사 → Task 14(점검은 Task 11) / 하루 상한 8개 → Task 7·8·10 / 드라이런과 첫 1건 → Task 15.
- 사용자 결정(2026-11-30): 마크 제외·토큰 갱신·연결 설정을 모두 자동으로 만든다. 자동화가 못 하는 부분(메타 앱 생성과 토큰 발급, GitHub fine-grained 토큰 생성, ChatGPT 앱에서 배경 만들기)만 `docs/SETUP-GUIDE.md`로 안내한다.
- 이름 일치 확인: `Settings.image_url`, `EngineChain.generate(prompt, start)`, `generate_post(chain, topic, index)`, `run_safety`, `render_post(...) -> RenderResult`, `generate_batch`, `export_approved`, `push`, `pull_statuses`, `publish_job.run`, `refresh_token`, `gh_set_secret`, `MarkScreener.screen`, `run_checks` 모두 정의한 Task와 사용하는 Task가 같다.
- 열린 사항: Gemini 모델명, 인스타 API 버전/권한, CLI 플래그는 각각 Task 3·9에서 공식 문서와 `--help`로 확인한 값을 설정/문서에 기록한다.

---

## 추가 작업 (2026-11-30 사용자 요청, 스펙 "추가 요구사항" A·B·C)

순서: Task 16 → 17 → 18 → 19, 마지막에 Task 15의 종단 간 테스트를 확장해 다시 돌린다(Task 20).
Task 12의 CLI 이미지 읽기 방식을 재사용한다.

### Task 16: 1장짜리 게시물 모드
**Files:** Modify `cardnews/models.py`(`Post.format: str = "carousel"`), `cardnews/renderer.py`(`render_single(post, pool, settings, out_dir) -> RenderResult`: 표지형 1장에 제목 + 핵심 3줄 + 작은 안전 문구), `cardnews/publisher.py`(`publish_single(image_url, caption) -> str`, `validate`는 형식별), `cardnews/sync.py`(post.json에 `format`), `cardnews/publish_job.py`(형식에 따라 호출), `cardnews/web/app.py`(`POST /post/<id>/format` 전환 → 다시 렌더링, 승인 상태면 초안으로); Test: `tests/test_single.py`
- Tests: `test_render_single_outputs_one_1080x1350_jpeg_with_disclaimer`, `test_publish_single_calls_media_then_publish_without_children`, `test_validate_single_requires_exactly_one_jpeg`, `test_publish_job_uses_single_path_for_single_format`, `test_format_toggle_rerenders_and_returns_to_draft`.

### Task 17: 참고 게시물 분석과 새 글 작성
**Files:** Create `cardnews/reference.py`, `tests/test_reference.py`; Modify `cardnews/writer.py`, `cardnews/pipeline.py`, `cardnews/web/app.py`, `index.html`
- `ReferenceInsight(source: str, topic: str, hook: str, structure: str, why: str, source_text: str)`; `analyze_reference_image(path, runner, which) -> ReferenceInsight`(Claude CLI Read 도구, 실패 시 Codex 이미지 첨부); `analyze_reference_text(chain, caption) -> ReferenceInsight`; `generate_from_reference(chain, insight, index, format) -> Post`(프롬프트: "주제·훅 방식·구성만 참고, 문장·표현을 옮기지 말 것"); `similarity_warnings(post, source_text) -> list[str]`(difflib 비율 ≥ 0.5 또는 공통 구절 15자 이상이면 경고).
- 웹: "참고 게시물" 영역(data/references/ 파일 목록, 형식 선택, "이걸 참고해서 만들기").
- Tests: `test_analyze_reference_parses_cli_json`, `test_generate_from_reference_prompt_forbids_copying`, `test_similarity_warns_on_copied_sentence`, `test_similarity_quiet_for_original_text`, `test_reference_button_creates_draft_with_source_note`.

### Task 18: 경쟁 채널·해시태그 검색
**Files:** Create `cardnews/trends.py`, `cardnews/secret_store.py`, `tests/test_trends.py`; Modify `cardnews/config.py`(`competitors: list[str]`, `hashtags: list[str]`, `hashtag_search_enabled: bool = False`, `fb_api_host = "https://graph.facebook.com"`), `cardnews/web/app.py`, `index.html`
- `secret_store.get(name) / set(name, value)`(keyring, Windows 자격 증명 관리자). `DiscoveryClient(ig_user_id, fb_token, api_version, http)`: `business_discovery(username) -> list[TrendItem]`, `hashtag_top_media(tag) -> list[TrendItem]`(사용 기록으로 7일 30개 상한, 초과 시 오류). 미디어 필드는 구현 시 IG Media 문서로 확인. `TrendItem(id, source, caption, like_count|None, comments_count, media_type, media_url, permalink, timestamp)`; `TrendStore(path)`: `merge(items)`(ID 중복 제거), `ranked(now, limit) -> list[TrendItem]`(참여도 ÷ 경과 시간, 좋아요 숨김은 댓글×10 대용).
- 웹: "오늘의 인기 게시물 후보" 영역(썸네일, 채널/해시태그, 좋아요·댓글, 캡션 앞부분, 원문 링크) + "지금 검색" + "이걸 참고해서 만들기"(Task 17 `analyze_reference_text` → `generate_from_reference`). 승인 화면을 열 때 마지막 검색 후 6시간이 지났으면 백그라운드로 검색.
- Tests: `test_business_discovery_request_shape_and_parsing`, `test_hidden_likes_ranked_by_comments`, `test_hashtag_search_disabled_by_default`, `test_hashtag_30_per_7_days_cap`, `test_trend_store_dedupes_by_media_id`, `test_fb_token_never_written_to_files`.

### Task 19: 마법사 "검색 연결(선택)" 단계
**Files:** Modify `cardnews/wizard.py`, `cardnews/web/wizard_routes.py`, `wizard.html`, `docs/SETUP-GUIDE.md`
- 단계: Facebook 페이지 연결 안내 → Facebook 사용자 장기 토큰 붙여 넣기 → 내 계정으로 business_discovery 시험 호출로 확인 → keyring 저장, 만료일(60일) 기록 → 경쟁 채널 아이디 입력. 해시태그 검색은 "Meta 앱 검수 승인 후 켜기" 안내.
- Tests: `test_search_step_verifies_and_stores_token_in_keyring_only`, `test_search_step_saves_competitor_list`.

### Task 20: 종단 간 테스트 확장
- `tests/test_e2e.py`에 `test_reference_to_single_post_flow`(검색 후보 → 참고 제작 → 1장 승인 → 동기화 → 클라우드 단일 게시) 추가, 전체 스위트 통과.
