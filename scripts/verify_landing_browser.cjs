// Optional browser regression check. Requires Playwright and Chromium; see docs/LANDING.md.
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const base = process.env.LANDING_BASE_URL || 'http://127.0.0.1:8001';
const artifacts = process.env.LANDING_ARTIFACTS || '/tmp/laity-landing-artifacts';
const ready = process.env.LANDING_MEDIA !== 'absent';
fs.mkdirSync(artifacts, { recursive: true });
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', headless: true, args: ['--no-sandbox'] });
  const results = [];
  try {
    for (const width of [1440, 390]) {
      const context = await browser.newContext({ viewport: { width, height: width === 1440 ? 1000 : 844 },
        extraHTTPHeaders: process.env.LANDING_FORWARDED_HTTPS === 'true' ? { 'X-Forwarded-Proto': 'https' } : {} });
      const page = await context.newPage();
      const errors = [], mediaRequests = [], failures = [];
      page.on('pageerror', e => errors.push(e.message));
      page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
      page.on('request', r => { if (r.resourceType() === 'media') mediaRequests.push(r.url()); });
      page.on('response', r => { if (r.status() >= 400 && !r.url().endsWith('/favicon.ico')) failures.push([r.status(), r.url()]); });
      await page.goto(base + '/');
      await page.evaluate(() => document.fonts.ready);
      assert.equal(await page.title(), '신사모');
      assert.equal(await page.getByRole('heading', { level: 1, name: '신사모', exact: true }).isVisible(), true);
      assert.equal(await page.getByText('신성커뮤니티교회를 사랑하는 성도 모임', { exact: true }).isVisible(), true);
      assert.match(await page.locator('.hero-description').innerText(), /^2026년 11월 29일 첫 모임에서 시작한 대화를, laity.kr에서 이어갑니다\./);
      assert.equal(await page.getByRole('link', { name: '신사모 홈' }).isVisible(), true);
      assert.equal(await page.locator('footer strong').innerText(), '신사모');
      assert.equal(await page.locator('main a[href^="/devotion/"]').count(), 0);
      assert.equal(await page.locator('.business-number-card').count(), 0);
      assert.equal(await page.locator('#business-number-check').count(), 0);
      assert.equal(await page.locator('a[href*="business-number-evidence"]').count(), 0);
      const chart = page.getByRole('region', { name: '2020년 이후 새가족 등록 현황' });
      assert.equal(await chart.isVisible(), true);
      assert.equal(await chart.locator('.registration-headline strong').innerText(), '214명');
      const graph = chart.locator('.registration-details');
      assert.equal(await graph.getAttribute('open'), null);
      assert.equal(await graph.locator('.registration-bars').isVisible(), false);
      assert.equal(await chart.getByText(/모임 진행자에게 말씀해 주세요/).count(), 0);
      await graph.locator('summary').focus();
      await page.keyboard.press('Enter');
      assert.equal(await graph.locator('.registration-bars').isVisible(), true);
      assert.equal(await chart.locator('.registration-value small').innerText(), '11월 26일 기준');
      assert.equal(await chart.locator('.registration-row-highlight').count(), 4);
      assert.deepEqual(await chart.locator('dt').allTextContents(),
        ['2020년', '2021년', '2022년', '2023년', '2024년', '2025년', '2026년']);
      assert.deepEqual(await chart.locator('dd > span:last-child').allTextContents(),
        ['3명', '2명', '2명', '24명', '82명', '62명', '46명11월 26일 기준']);
      assert.deepEqual(await page.locator('.video-card h3').allTextContents(),
        ['권한에 책임이 뒤따릅니다', '누가 매일 나오랍니까?', '본질을 훼손 마세요']);
      assert.equal(await page.locator('.timeline-card').count(), 72);
      assert.equal(await page.locator('.pending-label').count(), ready ? 0 : 3);
      assert.equal(await page.locator('video').count(), ready ? 3 : 0);
      assert.equal(await page.locator('a[href^="/prepare"],a[href^="/login"],a[href^="/apply"],input').count(), 0);
      assert.equal(await page.locator('#dashboard, #roadmap, #progress-details, #roadmap-details').count(), 0);
      const lastSection = page.locator('main > section').last();
      assert.equal(await lastSection.getAttribute('id'), 'conversation');
      assert.equal(await lastSection.getByRole('heading', { name: '신사모 대화마당' }).isVisible(), true);
      assert.equal(await lastSection.getByText('현재 이용 준비 중입니다').isVisible(), true);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      assert.equal(mediaRequests.length, 0, 'preload=none must avoid initial video downloads');
      await page.screenshot({ path: path.join(artifacts, `${width}-${ready ? 'ready' : 'pending'}-first.png`) });
      await page.screenshot({ path: path.join(artifacts, `${width}-${ready ? 'ready' : 'pending'}-full.png`), fullPage: true });
      const initialMediaRequests = mediaRequests.length;
      const shortcuts = page.locator('.hero-actions');
      for (const [label, hash] of [['모금 안내', 'fundraising'], ['시간순 사건 기록', 'timeline'], ['게시판', 'conversation']]) {
        await shortcuts.getByRole('link', { name: label, exact: true }).click();
        assert.equal(new URL(page.url()).hash, '#' + hash);
        assert.equal(await page.locator('#' + hash).isVisible(), true);
      }
      await page.goBack();
      assert.equal(new URL(page.url()).hash, '#timeline');
      for (const hash of ['dashboard', 'roadmap', 'progress-details', 'roadmap-details', 'dashboard-full', 'roadmap-full']) {
        await page.goto(base + '/#' + hash);
        await page.waitForURL(base + '/#timeline');
        assert.equal(await page.locator('#timeline').evaluate(
          heading => heading.getBoundingClientRect().top >= 0 && heading.getBoundingClientRect().bottom <= innerHeight
        ), true);
      }
      await page.goto(base + '/');
      for (const resource of ['hymn-310', 'acts-17-30-31']) {
        const response = await page.goto(base + '/devotion/' + resource + '/');
        assert.equal(response.status(), 200);
        assert.match(await page.title(), /신사모/);
        await page.getByRole('link', { name: '홈으로 돌아가기' }).click();
        assert.equal(page.url(), base + '/#devotion');
        assert.equal(await page.locator('#devotion h1').innerText(), '신사모');
        assert.equal(await page.locator('#hero-title').evaluate(
          title => title.getBoundingClientRect().top >= 0 && title.getBoundingClientRect().bottom <= innerHeight
        ), true);
      }
      const related = page.locator('.issue-row .related-records summary').first();
      await related.focus(); await page.keyboard.press('Enter');
      const detailLink = page.locator('.issue-row .related-records a').first();
      assert.equal(await detailLink.isVisible(), true);
      await detailLink.click();
      assert.match(page.url(), /\/cases\/material\/T24\/$/);
      await page.goBack();
      if (ready) {
        for (let i = 0; i < 3; i++) {
          const player = page.locator('[data-video-player]').nth(i);
          const summary = player.locator('summary');
          await summary.focus(); await page.keyboard.press('Enter');
          const video = player.locator('video');
          await video.evaluate(v => new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(new Error('playback did not start in 10 seconds')), 10000);
            const done = () => { clearTimeout(timeout); resolve(); };
            if (v.currentTime > 0 && !v.paused) return done();
            v.addEventListener('timeupdate', done, { once: true });
            v.addEventListener('error', () => reject(new Error('playback error')), { once: true });
          }));
          await video.evaluate(v => v.pause());
          assert.equal(await video.evaluate(v => v.paused), true);
          await video.evaluate(v => new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(new Error('seek did not finish in 10 seconds')), 10000);
            v.addEventListener('seeked', () => { clearTimeout(timeout); resolve(); }, { once: true }); v.currentTime = 2;
          }));
          assert.equal(await video.evaluate(v => Math.abs(v.currentTime - 2) < .2), true);
          await video.evaluate(v => v.requestFullscreen());
          assert.equal(await page.evaluate(() => document.fullscreenElement?.tagName), 'VIDEO');
          await page.evaluate(() => document.exitFullscreen());
          assert.equal(await video.evaluate(v => v.controls && v.playsInline && v.preload === 'none' && !v.autoplay && getComputedStyle(v).objectFit === 'contain'), true);
          await summary.click();
          assert.equal(await video.evaluate(v => v.paused), true);
        }
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      assert.deepEqual(failures, []);
      assert.deepEqual(errors, []);
      results.push({ width, media: ready ? 'installed media' : 'absent', timeline: 72, initialMediaRequests, anchorsAndBack: 'pass', keyboard: 'pass', playback: ready ? 'play/pause/seek/fullscreen pass' : 'not applicable', consoleErrors: errors, overflow: false });
      await context.close();
    }
    fs.writeFileSync(path.join(artifacts, ready ? 'ready-results.json' : 'pending-results.json'), JSON.stringify(results, null, 2));
    console.log(JSON.stringify(results, null, 2));
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
