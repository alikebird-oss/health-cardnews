# 사진 표지 카드뉴스 Implementation Plan (개정판)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 사진형 카드뉴스를 "표지 사진 1장 + 흐린 표지 사진 위 글 카드 2~3장"으로 바꾼다.

**Architecture:** 출발점은 `feat/photo-cards` 브랜치 커밋 `e3f562a`(1차안: 항목별 사진). 사진 생성·작업자·승인 막기·저장소 잠금은 재사용하고, 카드별 사진/핵심 성분/팁과 항목·맺음 카드를 걷어 낸 뒤 `points`(짧은 문장 목록) 기반 글 카드 렌더러로 바꾼다.

**Tech Stack:** Python 3.13, Flask, Pillow(`ImageFilter.GaussianBlur`), pytest, Codex CLI.

**Spec:** `docs/superpowers/specs/2026-12-14-photo-cards-design.md` (개정판)

## Global Constraints

- 작업 브랜치 `feat/photo-cards`. main 병합·push는 사용자 허락 후. 커밋도 사용자가 "저장" 요청할 때.
- 파일 줄바꿈은 원래 형식 유지(Python으로 파일을 다시 쓸 때 `newline=""` 또는 바이트로 처리; 저장 전 `git diff --stat`이 수정 줄 수만큼인지 확인).
- 옛 게시물(사진형 아님)과 `format == "single"`은 기존 렌더 그대로.
- 전체 2~3장 = 표지 1 + 글 카드 1~2. 4장째는 만들지 않는다.
- 문장(points) 3~6개, 각 40자 이하, `**핵심어**` 굵게 표시 허용.
- 흐림 반경 24, 덮기 검정 알파 140, 글 패널 흰색 알파 235·모서리 36, 본문 44px(최소 36px), 안내 26px, 면책 22px.
- 마지막 글 카드 하단 문구(고정): `도움이 되셨다면 저장하고 공유해 주세요 · 팔로우하고 건강 소식 받아보세요` + `safety.DISCLAIMER`.
- 테스트: `.venv/Scripts/python -m pytest -q` 전체 통과 유지.

## Review Focus

1. 글이 아주 길어 3장에도 안 들어감 → 4장을 만들지 말고 마지막 줄 "…" + 경고 "글이 길어 일부가 잘렸습니다". (Task 3)
2. 이미 저장된 1차안 사진형 게시물(카드별 `photo`, `key_term` 등이 JSON에 남음, `points` 없음) → 앱이 죽지 않고 열려야 한다. `points`가 비면 `cards`의 heading/body로 문장을 만들어 그린다. (Task 1, 3)
3. 표지 사진이 없음(Codex 없음·풀 비어 있음) → 글 카드 배경은 단색(`#3A3A3A`)으로, 글은 읽혀야 한다. (Task 3)
4. 글 수정으로 문장 수가 바뀜 → 2장↔3장 전환 후 `image_files`가 실제 장수와 같고, 남은 옛 `card_04.jpg`가 지워져야 한다. (Task 3, 4)
5. 다시 만들기 요청 번호가 1이 아님 → 거부. (Task 4)

---

### Task 1: 모델·글쓰기·안전 검사를 `points` 구조로

**Files:** Modify `cardnews/models.py`, `cardnews/writer.py`, `cardnews/safety.py`; Test `tests/test_store.py`, `tests/test_writer.py`, `tests/test_safety.py`

**Interfaces:**
- Produces: `Post.points: list[str] = []`. `Card`는 `heading, body`만 남기고, `Post.from_dict`는 카드 dict에서 `heading`, `body` 외 키를 버린다. `Post.is_photo_post`는 그대로(`bool(cover_photo_prompt)`). `Post.cover_photo*`, `photos_state` 유지.
- writer 상수: `MIN_POINTS, MAX_POINTS, MAX_POINT = 3, 6, 40`. 프롬프트 JSON 형식:
  `{"title": "...", "cover_photo_prompt": "...", "points": ["짧은 문장에 **핵심어** 표시", ...], "caption": "...", "hashtags": ["#..."], "sources": ["..."]}`
  규칙 문구: "points는 캡션 내용을 3~6개 짧은 문장(각 40자 이하)으로 정리하고, 문장마다 핵심어 하나를 **이렇게** 감싸." 제목 숫자 규칙, 사진 설명 규칙은 1차안 그대로.
- 검증: `points`가 있으면 3~6개 문자열·각 `len(strip_bold(p)) <= 40`. `points`가 없고 `cards`가 있으면 옛 형식으로 통과(사진형 아님). 둘 다 없으면 WriterError.
- `strip_bold(text) -> str`(`**` 제거)를 writer에 두고 렌더러·안전 검사가 쓴다.
- safety `_texts`: title, caption, cover_photo_prompt, 각 point(`strip_bold`), 기존 cards heading/body.

- [ ] Step 1: 테스트 — `test_validate_points_3_to_6`, `test_validate_rejects_long_point`(41자), `test_generate_post_maps_points_and_cover_prompt`(Post.points, cards == []), `test_old_card_json_still_valid_and_not_photo`, `test_from_dict_drops_unknown_card_fields`(1차안 JSON의 `key_term` 포함 카드 → 예외 없음), `test_check_post_scans_points`("**완치**" → 경고). 1차안 테스트 중 key_term/tip/photo_prompt 관련 테스트는 삭제.
- [ ] Step 2: 실패 확인 — `pytest tests/test_store.py tests/test_writer.py tests/test_safety.py -q` FAIL.
- [ ] Step 3: 구현.
- [ ] Step 4: 전체 PASS.

---

### Task 2: 사진 생성을 표지 1장으로

**Files:** Modify `cardnews/imagegen.py`; Test `tests/test_imagegen.py`

**Interfaces:**
- Produces: `make_cover_photo(post, settings, pool, usage, today, exe, runner=subprocess.run) -> bool`(한도 걸림 여부) — 1차안 `make_slot_photo`의 slot 0 동작과 같음. `make_slot_photo`, `_set_slot`, `_prompt_of` 제거. `photo_warnings(post, limit_hit, limit)` → 표지가 fallback이면 `"표지 사진을 만들지 못해 대체 사진을 썼습니다"`, 한도면 기존 문구.

- [ ] Step 1: 1차안 slot 테스트를 표지 기준으로 바꿈 — `test_make_cover_photo_success`, `test_make_cover_photo_retries_once_then_fallback`, `test_make_cover_photo_limit_hit_without_codex`, `test_make_cover_photo_without_codex_or_pool`, `test_photo_warnings_cover`.
- [ ] Step 2: FAIL 확인. Step 3: 구현. Step 4: PASS.

---

### Task 3: 글 카드 렌더러

**Files:** Modify `cardnews/photo_renderer.py`; Test `tests/test_photo_renderer.py`

**Interfaces:**
- Consumes: `writer.strip_bold`, `imagegen.photo_dir`, renderer 도우미.
- Produces:
  - `render_photo_post(post, pool, settings, out_dir) -> RenderResult` — 파일 `card_01.jpg` + 글 카드 1~2장. 시작할 때 `out_dir`의 옛 `card_*.jpg`를 지운다(1차안과 같음).
  - `post_points(post) -> list[str]` — `post.points`가 있으면 그대로, 없으면 `[f"**{c.heading}** {c.body}" for c in post.cards]`.
  - `split_points(points, settings) -> tuple[list[list[str]], bool]` — 카드별 문장 묶음과 잘림 여부. 첫 카드에 넣을 수 있는 만큼, 나머지는 둘째 카드, 마지막 카드는 하단 안내 영역(높이 계산값)을 빼고 계산. 둘째 카드도 넘치면 잘라서 `True`.
  - `_rich_line(d, x, y, text, regular, bold, accent, size, max_w) -> int` — `**` 구간은 굵게+포인트 색, 줄바꿈 처리, 다음 y 반환.
  - 렌더 결과가 잘렸으면 `RenderResult`에 표시가 없으므로 호출부가 알 수 있게 `render_photo_post`는 `post.warnings`에 `"글이 길어 일부가 잘렸습니다"`를 중복 없이 추가한다(`render_post`와 달리 post를 바꾸는 점을 docstring에 적는다).
- 제거: `_item`, `_closing`, `PALETTE`, `_labels`, `CREAM` 사용처.

- [ ] Step 1: 테스트 —
  - `test_short_points_make_two_cards`(문장 3개 → 파일 2개, 1080×1350)
  - `test_long_points_make_three_cards`(문장 6개×40자 → 3개)
  - `test_too_long_truncates_and_warns`(본문 대신 아주 긴 문장으로 `split_points` 직접 호출 → 잘림 True, 렌더 후 경고 1개, 파일 3개)
  - `test_old_photo_post_without_points_uses_cards`(points 없음 + cards 2개 → 예외 없이 렌더)
  - `test_no_cover_photo_uses_dark_solid`(사진·풀 없음 → 예외 없음)
  - `test_rerender_two_after_three_removes_card_03`(3장 렌더 후 문장 줄여 재렌더 → `card_03.jpg` 없음)
  - `test_last_card_footer_lines`(`footer_lines() == ["도움이 되셨다면 저장하고 공유해 주세요 · 팔로우하고 건강 소식 받아보세요", DISCLAIMER]`)
  - 기존 `test_render_dispatch`, `test_title_number_split` 유지. 1차안 항목·라벨 테스트 삭제.
- [ ] Step 2: FAIL 확인. Step 3: 구현(흐림: `ImageFilter.GaussianBlur(24)` 후 검정 알파 140 합성). Step 4: PASS.
- [ ] Step 5: 실제 낮잠 게시물(`20261214-231815-9ccecd`)의 표지 사진으로 샘플을 그려 사용자에게 보낸다.

---

### Task 4: 작업자·승인 화면을 표지 1장 기준으로

**Files:** Modify `cardnews/web/photo_worker.py`, `cardnews/web/app.py`, `cardnews/web/templates/index.html`; Test `tests/test_photo_worker.py`, `tests/test_web.py`, `tests/test_pipeline.py`

**Interfaces:**
- `PhotoWorker.process(post_id)` — slot 인자 제거(표지만). `enqueue(post_id)`. 진행 `progress(pid)`는 `(0, 1)`/None 유지. `_copy_slot` 제거, `merge_photo_fields`는 표지 필드 + `photos_state`만.
- 라우트 `POST /post/<pid>/photo/<int:n>`: n == 1만 허용, 그 외 UserError("표지 사진만 다시 만들 수 있습니다").
- `edit`: `point_{i}` 입력을 `post.points`로 저장(빈 칸 제외, 3~6개가 아니면 UserError). 사진형이 아니면 기존 heading/body 처리.
- 템플릿: 진행 문구 "📷 표지 사진 만드는 중 — 1분쯤 걸려요. 끝나면 새로고침하세요.", 다시 만들기·대체 사진 표시는 첫 썸네일만, 편집 폼은 사진형이면 문장 입력칸(최대 6칸, 빈 칸 1개 여유).

- [ ] Step 1: 테스트 — 작업자: `test_process_makes_cover_only`(runner 1번), `test_process_without_codex_uses_fallback_and_warns`, `test_process_keeps_user_edit_made_midway`(points 수정 보존), `test_process_stops_when_rejected_midway`(렌더 안 함), `test_resume_pending_requeues_running_posts`. 웹: `test_approve_blocked_while_photos_pending`, `test_edit_saves_points_and_keeps_cover_photo`, `test_edit_rejects_two_points`, `test_regenerate_cover_resets_and_enqueues`, `test_regenerate_rejects_non_cover`, `test_index_shows_cover_progress_and_regen`. 파이프라인: 사진형은 `photos_state == "pending"`, 파일 2~3개.
- [ ] Step 2: FAIL 확인. Step 3: 구현. Step 4: 전체 PASS.
- [ ] Step 5: 앱 재시작 후 카드뉴스 1개 실제 생성 → 표지 사진 1장 + 글 카드 확인, 결과를 사용자에게 보냄.

---

## 마무리
- 전체 브랜치 검토(새 검토자 1회) → Critical/Important만 수정.
- 메모리 `cardnews-project-status.md` 갱신, 사용자에게 main 병합 여부 질문.
