// ego 브라우저로 인스타 게시물 1개만 열어 글(캡션)과 표지 사진 주소를 읽는다 (조사 전용 계정으로 로그인된 상태에서만 사용).
// 이 파일은 템플릿입니다. cardnews/ego_runner.py 가 __CONFIG__ 를 실제 값으로 바꿔서 실행합니다.
const CONFIG = __CONFIG__;

const task = await taskSpace("instagram post caption");
const page = task.page("p1");
const out = { caption: "", image: "", stopped: null };

try {
  await page.goto(`https://www.instagram.com${CONFIG.href}`, { timeout: 45000 });
  const url = await page.url();
  if (/accounts\/login|challenge|suspended|checkpoint/.test(url)) {
    out.stopped = url;
  } else {
    await page.waitForTimeout(2500);
    Object.assign(out, await page.evaluate(() => {
      const d = document.querySelector('meta[property="og:description"]')?.content || "";
      const a = d.indexOf('"'), b = d.lastIndexOf('"');
      return {
        caption: a >= 0 && b > a ? d.slice(a + 1, b).slice(0, 1500) : "",
        image: document.querySelector('meta[property="og:image"]')?.content || "",
      };
    }));
  }
} finally {
  const fs = await import("node:fs/promises");
  await fs.writeFile(CONFIG.out_path, JSON.stringify(out), "utf8");
  await task.finish({ keep: [] });
}
