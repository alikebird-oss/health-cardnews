# 구현 중 내린 결정과 미뤄둔 작은 문제 (2026-11-30 ~ 12-01)

구현 기록(ledger)에서 옮겨 온 원문입니다. 각 결정은 '무엇을 정했는지 — 이유 — 틀렸을 때 비용' 순서입니다.

## 결정(Ruling)

- Setup: Ruling: fresh repo; docs committed on main (19dc1b0), work on branch feature/cardnews-v1 — no existing main to protect — cost if wrong: trivial rebranch.
- Setup: Ruling: repo-local git identity "cardnews <cardnews@localhost>" — repo will be public on GitHub, avoid publishing personal email — cost: commits not linked to user's GitHub profile.
- Setup: Ruling: user's KakaoTalk screenshots git-ignored — they show other people's posts and the repo goes public — cost: none.
- - T8 web /sync ← T10 sync.push; /setup ← T11 run_checks: consumed before produced. Ruling: Deps gets optional `sync: Callable[[], str] | None`; /sync route shows "아직 연결 안 됨" when None, Task 10 wires real push; /setup route is added in Task 11 not Task 8 — keeps T8 testable alone — cost: none.
- Task 1: Ruling: Post gets extra field 'title' (default "") — Task 4 JSON schema has title and cover card needs it, plan's Post field list omitted it — cost: none.
- Task 3: Ruling: CLI prompts sent via stdin, not argv — avoids Windows quoting/length limits — cost: none if CLIs keep reading stdin (claude verified via --help).
- Task 3: Ruling: codex flags (`exec --skip-git-repo-check -`) unverified — codex not installed on laptop — cost: codex engine errors and chain falls back to next engine; re-verify after install.
- Task 3: Ruling: limit detection uses specific phrases (usage/rate limit, limit reached, quota, too many requests) in first 500 chars, not bare "limit" — avoid false positives — cost: an unusual limit message passes as content, then writer parse fails and retries.
- Task 4: Ruling: added title validation (1~30자) — plan validated cards/caption/hashtags only, but title goes on the cover card — cost: occasional retry.
- Task 6: Ruling: pool accepts images whose SHORTER side >= 768px instead of width >= 1080 — ChatGPT outputs 1024x1024/1024x1536, a 1080 width floor would reject every one — cost: slight upscaling blur on square images, hidden mostly behind text panel.
- Task 6: Ruling: content-card panel height fits its text (min 760px) instead of full card — otherwise the AI background is invisible — cost: none functionally.
- Task 6: Ruling: design check sent to user as preview and execution continued (no pause) — executing-plans says don't stop; colors/fonts are settings — cost: rework of renderer layout if user dislikes it.
- Task 7: Ruling: assign_slots beyond the 6 configured slots adds +30min after the last slot (cap 8 > 6 slots) — plan didn't say — cost: late-evening posts 20:30/21:00 if user approves 7-8.
- Task 7: Ruling: style/engine rotation index = existing post count + i, so styles vary across days — cost: none.
- Task 7: Ruling: safety-check crash keeps the post with a "수동 확인 필요" warning instead of dropping it; empty pool adds a warning to the post — cost: none.
- Task 8: Ruling: Deps takes chain_factory (lazy) instead of a built chain — app must start even when no engine is logged in; /generate shows a Korean notice — cost: none.
- Task 8: Ruling: Post gets field `background` (pool image name) so "이 배경 빼기" knows which image to exclude — cost: none.
- Task 8: Ruling: editing or changing background of an approved post returns it to draft (must be re-approved) — approval must cover the final content — cost: one extra click.
- Task 8: Ruling: Deps.extra hook dict (register routes / index_context) so Tasks 11-14 add /setup, /wizard, token banner, flagged-background routes without rewriting create_app — cost: none.
- Task 9: Ruling: verified Meta docs (2026-11-30): host graph.instagram.com v27.0, carousel max 20 (plan said 10), JPEG only, caption 2200 / 30 hashtags; token via Authorization Bearer header instead of access_token param — keeps token out of URLs/logs — cost: none (both documented).
- Task 9: Ruling: poll every 10s up to 300s (Meta suggests ≤5 min) instead of plan's 60s total — cost: slower failure detection.
- Task 9: Ruling: Gemini default model changed to gemini-3.5-flash-lite (gemini-2.5-flash deprecated 2026-12-01 per AI Studio docs; 3.5-flash-lite is free tier) — cost: none. REST endpoint format not re-verified (docs page didn't show it); verify on first real Gemini call.
- Task 9: Ruling: added whoami() (GET /me?fields=user_id,username) for wizard's verify_instagram — cost: none.
- Task 10: Ruling: export_approved(post, settings) — dropped images_dir param; post.image_files already holds paths — cost: none.
- Task 10: Ruling: added sync_all(repo, settings, store): pull → pull_statuses → export approved (never overwrite cloud publishing/published) → mark cloud copy "cancelled" when user unapproved → push. Spec "승인 전 업로드 금지" requires un-approval to reach the cloud — cost: none.
- Task 10: Ruling: publish_job pushes a "publishing" checkpoint to git BEFORE the Instagram call (plan only wrote the file) — a crashed runner would otherwise lose the marker and republish — cost: extra commit per post.
- Task 10: Ruling: errors at the final media_publish stage are not retried and marked "확인 필요" — the post may already be live; retrying risks a duplicate — cost: user checks manually in rare cases.
- Task 10: Ruling: retry (failed→approved) bumps Post.attempts; post.json carries "attempt"; pull_statuses ignores failed results from older attempts — found via RED test test_sync_all_retry_overwrites_failed_cloud_state — cost: none.
- Task 10: Ruling: on push conflict, abort rebase and undo only our export commit + reset publish/ dir (never reset --hard) — store is source of truth, re-exported next sync; protects any other uncommitted files — cost: user clicks sync again.
- Task 10: Ruling: workflow_dispatch defaults to dry_run=true (manual runs are safe by default); scheduled runs are real — cost: none.
- Task 11: Ruling: run_checks takes pool_size and token_info as inputs (plan listed only settings/env/which/runner/now) — keeps it pure and testable; web route supplies them — cost: none.
- Task 11: Ruling: Instagram check is "token info exists and >10 days left"; IG secrets live only in GitHub, so the laptop can't read them — cost: none.
- Task 11: Ruling: token banner shows only when token info exists and ≤10 days (not when never connected; /setup covers that) — avoids a permanent red banner before setup — cost: none.
- Task 11: Ruling: start.bat runs `pip install -r requirements.txt` on every launch (fast when satisfied) so later dependency changes install automatically — cost: ~2s per launch.
- Task 12: Ruling: screening runs in a background thread when the approval page opens; unscreened images count as "pending" and are not used until checked (plan screened synchronously) — AI check takes ~20s/image and would freeze the page — cost: first batch after adding backgrounds may use template backgrounds.
- Task 12: Ruling: corner heuristic crops 2px border from the edge map — FIND_EDGES marks the image frame itself, which flagged every plain image (caught by RED test) — cost: none.
- Task 12: Ruling: text engine now runs `claude -p ... --tools ""` (no tools) — writing needs none; safer and faster — cost: none.
- Task 13: Ruling: refresh failure keeps the previous expiry date in the status file and exits 1 (workflow shows red) — cost: none.
- Task 13: Ruling: banner uses the later expiry of data/token.json (set by wizard) and publish/_token_status.json (set by cloud); a failed cloud refresh always shows a red banner — cost: none.
- Task 14: Ruling: merged plan's separate "secrets" step into "instagram" — IG token and GitHub PAT must be sent to GitHub Secrets in the same request since they are never stored locally — cost: none.
- Task 14: Ruling: Wizard is a dataclass of injectable collaborators (runner/popen/http/which/set_secret/engine_check/open_folder) attached to Deps.wizard; routes in web/wizard_routes.py — cost: none.
- Task 14: Ruling: codex install button runs `npm install -g @openai/codex` in a new console (needs Node.js; page links nodejs.org if npm missing); gh install via `winget install --id GitHub.cli -e` — package names not verified on this laptop — cost: user installs manually if a command fails.
- Task 14: Ruling: /setup "Claude 로그인" row only checks the program exists; hint now says login is verified in the wizard step (real CLI call) — cost: none.
- Task 15: Ruling: steps 3-5 (real login via wizard, dry-run workflow, first real post) need the user's accounts/tokens — handed to the user as a checklist, not executed — cost: real-account integration unverified until the user runs them.
- Plan change: Ruling: user (via side session) requested reference-post creation, single-image mode, and competitor/hashtag search inserted into the current plan. Tasks 13-15 were already complete, so they are slotted as Tasks 16-19 with the e2e extended in Task 20 (Task 15 stays as the base e2e). Built after the final-review fix pass of Tasks 1-15 — cost: new features ship after the review of the base; they get their own review pass.
- Plan change: Ruling: hashtag search requires Meta App Review + business verification (Instagram Public Content Access, verified in docs 2026-11-30) — built but off by default (hashtag_search_enabled: false) — cost: user may never be able to enable it as an individual.
- Plan change: Ruling: Facebook-Login token for search must be usable on the laptop, so it goes to Windows Credential Manager via keyring, not a file — cost: new dependency (keyring).
- Task 16: Ruling: added renderer.render(post,...) dispatcher (single vs carousel) used by pipeline and web, instead of branching at every call site — cost: none.
- Task 16: Ruling: single-card bullets use "· " — ✓ is missing from Malgun Gothic and rendered as a box (found by visual check, pinned by test_single_bullets_use_glyph_available_in_malgun_gothic); verified …→※·• exist in both weights — cost: none.
- Task 16: Ruling: changing format returns an approved post to draft (approval must cover final images) — cost: one re-approve click.
- Final: Ruling: do_sync returns a notice instead of raising when GitHub isn't connected — nothing exists in the cloud then, so withdraw() must not show a scary warning — cost: none.
- Task 17: Ruling: extracted mark_check.ask_about_image()/parse_json_with() so reference analysis reuses the Claude-Read/Codex-image path — mark_check tests unchanged and green — cost: none.
- Task 17: Ruling: the reference's original sentences (source_text) are never put into the writing prompt; only topic/hook-style/structure/why — keeps the output original; source_text is used only for the similarity check — cost: none.
- Task 17: Ruling: similarity warning thresholds: whole-text ratio ≥ 0.5 or a shared run ≥ 15 chars (spaces/punctuation ignored) — cost: false positives on very generic phrases (user can ignore after review).
- Task 17: Ruling: a used reference screenshot is moved to data/references/used/ so the list shows only unused ones — cost: none.
- Task 18: Ruling: Business Discovery media fields (id,caption,like_count,comments_count,media_type,media_url,thumbnail_url,permalink,timestamp) taken from IG Media public fields — Meta's discovery page lists no full set — cost: if one is rejected the API returns an error shown per channel; adjust MEDIA_FIELDS after first real call.
- Task 18: Ruling: Facebook token sent as access_token query param (documented for graph.facebook.com) — stays in-process, scrubbed from errors — cost: none.
- Task 18: Ruling: ranking = (likes, or comments×10 if likes hidden) + comments×3, divided by (hours since post + 2); items older than 30 days dropped; test data adjusted so the "hidden likes" item has realistic counts — cost: ranking feel may need tuning.
- Task 18: Ruling: search runs in a background thread when the approval page opens if the last search is older than 6h and channels are configured; "지금 검색" runs synchronously — cost: none.
- Task 18: Ruling: search IG user id lives in settings.yaml (search_ig_user_id, not secret); Facebook-login IG ID can differ from the Instagram-login ID used for publishing — cost: one more field in the wizard.
- Task 19: Ruling: search step verifies the Facebook token by running Business Discovery on the user's OWN username before storing anything — proves token + permissions + IG ID in one call — cost: none.
- Task 19: Ruling: guide's Graph API Explorer / long-lived exchange / me/accounts steps are written from general Meta knowledge; the fetched docs did not include the token-exchange page — cost: screen names may differ; user follows "비슷한 메뉴".
- Task 19: Ruling: Facebook token expiry date recorded in data/fb_token.json (dates only); no banner yet — cost: user learns of expiry when search fails (error shown per channel).

## 미뤄둔 작은 문제(Deferred minors)

- sync errors from network/auth during pull are reported as "동시에 바뀌었습니다" instead of git's reason.
- cancelled/rejected posts' images and captions stay in the public repo.
- after a capped day, leftover due posts publish in a burst after 00:00 KST.
- double-click on "카드뉴스 만들기" can run two batches that race on posts.json (needs a per-process lock).
- saving a text edit re-picks a random background.
- non-PublishError exceptions (e.g. 200 without id) abort the whole cloud run (post stays publishing → later "확인 필요"); retry has no delay.
- no CSRF/Host check on localhost POST routes.
- wizard assumes token expiry = entry time + 60 days.
- missing gh in instagram step gives a 500 instead of a Korean message (OSError not caught).
- reference filenames containing # or % break the create/file URLs (use url_for).
- TrendStore/hashtag-usage writes can race between the background search and request threads (needs a lock + unique tmp names; /trends/search should refuse while searching).
- analyzer output (hook/structure/why) is not pre-filtered for quoted source lines before reaching the writer (similarity check still catches results).
- withdraw() sync also pushes other approved-but-unsent posts, contradicting the approve flash wording.
- update_setting_list can leave orphan block-list lines if settings.yaml was hand-edited in block style.
- autostash pop could conflict if origin ever changes settings.yaml.
- double-click on "이걸 참고해서 만들기" can create two posts.
- trend thumbnails (signed Instagram CDN URLs) expire after a day or two.

## 리뷰에서 고친 문제

- C1 sync fails after wizard edits tracked settings.yaml — push() uses pull --rebase --autostash — test_push_works_with_dirty_tracked_settings_file RED (proved by temporarily removing the fix)→GREEN, suite 201/201
- C2 un-approve/edit/reject/background/format of an approved post left cloud copy approved — withdraw() auto-syncs, red warning on failure, persistent "클라우드에 아직 승인 상태" banner — test_unapprove_of_approved_post_syncs_cloud_immediately, test_edit_reject_background_of_approved_post_sync_cloud, test_withdraw_sync_failure_shows_red_warning, test_banner_lists_posts_still_approved_in_cloud RED→GREEN, suite 201/201
- I3 edited failed post re-approved reverted to failed — approve bumps attempts; pull_statuses applies remote "failed" only when local is approved/publishing and same attempt — test_approve_bumps_attempt_number, test_pull_statuses_does_not_resurrect_rejected_post_as_failed RED→GREEN, suite 201/201 (also fixes minor #5)
- I4 malformed engine response (string cards) crashed the batch — validator type check + per-topic catch-all — test_validate_rejects_string_cards_with_writer_error, test_unexpected_exception_in_writer_fails_only_that_post RED→GREEN, suite 201/201
- (re-graded Minor #2 → Important: path to publishing unapproved old images) CDN-cached image after re-edit — image URLs carry ?v=<content hash> — test_export_image_urls_carry_content_version RED→GREEN, suite 201/201
- I1 edit dropped similarity warnings on reference posts — source text kept in data/references/meta/<id>.json (never posts.json/public repo), edit re-runs similarity_warnings — test_edit_of_reference_post_rechecks_similarity RED→GREEN, suite 237/237
- I2 background search errors swallowed + spec C token-expiry warning missing — TrendStore.last_error shown in trends card; all-sources-failed does not advance last_search; fb_token.json expiry warning — test_search_all_all_failed_keeps_last_search_and_records_error, test_successful_search_clears_last_error, test_trends_card_shows_last_error_and_fb_token_expiry RED→GREEN, suite 237/237
- I3 "클라우드에 아직 승인 상태" banner vanished when only git push failed — banner reads the remote-tracking branch via one `git cat-file --batch`, falls back to local file when no repo/remote — test_banner_uses_remote_state_when_push_failed RED→GREEN, suite 237/237
- (re-graded Minor #9 → Important: images never approved could be published) background change on a failed post now returns it to draft — test_background_change_of_failed_post_returns_to_draft RED→GREEN, suite 237/237
- (re-graded Minor #3 → Important: third-party captions drive a CLI agent with access to the project folder incl. .env) Claude/Codex CLI calls run with cwd = empty temp dir — test_cli_engines_run_in_isolated_empty_dir RED→GREEN, suite 237/237
