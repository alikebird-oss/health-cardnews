// ego 브라우저로 참고 채널의 최근 게시물 좋아요·댓글 수를 천천히 읽는다 (조사 전용 계정으로 로그인된 상태에서만 사용).
// 이 파일은 템플릿입니다. cardnews/ego_runner.py 가 __CONFIG__ 를 실제 값으로 바꿔서 실행합니다.
const CONFIG = __CONFIG__;

const task = await taskSpace("instagram health channel research");
const page = task.page("p1");
const results = [];
const notes = [];
let stopped = null;

async function readHover(href) {
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.hover(`loc=href:${href}`, { label: "hover post for counts" });
    try {
      await page.waitForFunction((h) => {
        const a = document.querySelector(`a[href="${h}"]`);
        return !!a && /\d/.test(a.innerText || "");
      }, href, { timeout: 3500 });
    } catch {}
    const txt = await page.evaluate((h) => {
      const a = document.querySelector(`a[href="${h}"]`);
      return (a?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 40);
    }, href);
    if (/\d/.test(txt)) return txt;
    await page.mouse.move(5, 300);
    await page.waitForTimeout(800);
  }
  return "";
}

const blocked = (url) => /accounts\/login|challenge|suspended|checkpoint/.test(url);

try {
  for (const ch of CONFIG.channels) {
    await page.goto(`https://www.instagram.com/${ch}/`, { timeout: 45000 });
    if (blocked(await page.url())) { stopped = { channel: ch, url: await page.url() }; break; }
    try {
      await page.waitForSelector('a[href*="/p/"], a[href*="/reel/"]', { state: "attached", timeout: 12000 });
    } catch {
      notes.push({ channel: ch, note: "게시물 링크를 찾지 못함(비공개/로딩/구조 다름 가능)" });
      await page.waitForTimeout(5000);
      continue;
    }
    await page.waitForTimeout(1500);
    const posts = await page.evaluate((limit) => {
      const months = ["January","February","March","April","May","June","July","August","September","October","November","December"];
      return [...document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]')]
        .filter((a) => !a.querySelector('[aria-label="고정 게시물"]'))
        .slice(0, limit)
        .map((a) => {
          const img = a.querySelector("img");
          const alt = img?.getAttribute("alt") || "";
          const m = alt.match(new RegExp(`(${months.join("|")})\\s+(\\d{1,2}),\\s+(\\d{4})`));
          return {
            href: a.getAttribute("href"), alt: alt.slice(0, 300), media_url: img?.currentSrc || img?.src || "",
            date: m ? `${m[3]}-${String(months.indexOf(m[1]) + 1).padStart(2, "0")}-${m[2].padStart(2, "0")}` : null,
          };
        });
    }, CONFIG.per_channel);
    for (const p of posts) {
      const txt = await readHover(p.href);
      const nums = txt.match(/[\d,.]+[만천]?/g) || [];
      results.push({ channel: ch, ...p, likes: nums[0] || null, comments: nums[1] || null });
      await page.waitForTimeout(1200);
    }
    await page.waitForTimeout(6000);
  }

  // 반응이 큰 게시물 몇 개만 글(캡션)을 읽어 둔다 (재가공 때 주제 파악에 쓴다)
  const score = (r) => (parseFloat((r.likes || "0").replace(/,/g, "")) || 0) + 3 * (parseFloat((r.comments || "0").replace(/,/g, "")) || 0);
  const top = [...results].filter((r) => r.likes || r.comments).sort((a, b) => score(b) - score(a)).slice(0, CONFIG.caption_top);
  for (const r of top) {
    if (stopped) break;
    await page.goto(`https://www.instagram.com${r.href}`, { timeout: 45000 });
    if (blocked(await page.url())) { stopped = { channel: r.channel, url: await page.url() }; break; }
    await page.waitForTimeout(2500);
    r.caption = await page.evaluate(() => {
      const d = document.querySelector('meta[property="og:description"]')?.content || "";
      const a = d.indexOf('"'), b = d.lastIndexOf('"');
      return a >= 0 && b > a ? d.slice(a + 1, b).slice(0, 1500) : "";
    });
    await page.waitForTimeout(5000);
  }
} finally {
  const fs = await import("node:fs/promises");
  await fs.writeFile(CONFIG.out_path, JSON.stringify({ scraped_at: CONFIG.scraped_at, stopped, notes, results }, null, 1), "utf8");
  console.log(JSON.stringify({ stopped, notes, count: results.length }));
  await task.finish({ keep: [] });
}
