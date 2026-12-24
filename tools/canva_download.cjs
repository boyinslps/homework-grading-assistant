// 用工具專屬的 Edge 設定檔操作 Canva。登入狀態由 Edge 自己存在設定檔（cookie 由 Windows 加密），這支程式不讀 cookie。
// node canva_download.cjs login <設定檔>
// node canva_download.cjs get <設定檔> <jobs.json>   jobs=[{seat,url,out}]
// 不做任何隱藏自動化的事；遇到「防機器人檢查」就停下來讓老師自己處理。
const fs = require('fs');
const { chromium } = require(process.env.PLAYWRIGHT_DIR || 'C:/Users/Roki/tools/node/node_modules/playwright');
const [mode, profile, jobsFile] = process.argv.slice(2);
const say = (o) => console.log(JSON.stringify(o));
const challenged = async (page) => /請稍候|Just a moment/i.test(await page.title().catch(() => ''));
class Stop extends Error {}

async function passCheck(page) {
  if (!(await challenged(page))) return;
  say({ note: 'Canva 要確認你是真人，請在視窗裡完成（最多等 3 分鐘）' });
  for (let i = 0; i < 180 && await challenged(page); i++) await page.waitForTimeout(1000);
  if (await challenged(page)) throw new Stop('blocked');
}

async function one(page, job) {
  await page.goto(job.url, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await passCheck(page);
  await page.waitForURL(/\/design\//, { timeout: 30000 });
  const url = new URL(page.url());
  if (/\/edit$/.test(url.pathname)) {           // 一律用檢視模式，避免動到學生作品
    url.pathname = url.pathname.replace(/edit$/, 'view'); url.search = '';
    await page.goto(url.href, { waitUntil: 'domcontentloaded' });
    await passCheck(page);
  }
  await page.getByRole('menuitem', { name: '檔案' }).click({ timeout: 45000 });
  await page.getByRole('menuitem', { name: '下載' }).click({ timeout: 15000 });
  const login = page.getByText('登入或註冊', { exact: false }).first();
  const button = page.getByRole('button', { name: '下載', exact: true }).last();
  await Promise.race([login.waitFor({ timeout: 30000 }), button.waitFor({ timeout: 30000 })]).catch(() => {});
  if (await login.isVisible()) throw new Stop('login');
  const [download] = await Promise.all([page.waitForEvent('download', { timeout: 360000 }), button.click()]);
  const part = job.out + '.part';
  await download.saveAs(part);
  const head = Buffer.alloc(12);
  const fd = fs.openSync(part, 'r'); fs.readSync(fd, head, 0, 12, 0); fs.closeSync(fd);
  if (head.toString('latin1', 4, 8) !== 'ftyp') { fs.unlinkSync(part); throw new Error('下載到的不是 MP4'); }
  fs.renameSync(part, job.out);
}

(async () => {
  const ctx = await chromium.launchPersistentContext(profile, {
    channel: 'msedge', headless: false, acceptDownloads: true, locale: 'zh-TW', viewport: null });
  const page = ctx.pages()[0] || await ctx.newPage();
  if (mode === 'login') {
    await page.goto('https://www.canva.com/login').catch(() => {});
    say({ note: '請在視窗裡登入 Canva，登入完把整個視窗關掉' });
    await ctx.waitForEvent('close', { timeout: 0 });
    return;
  }
  for (const job of JSON.parse(fs.readFileSync(jobsFile, 'utf8'))) {
    try { await one(page, job); say({ seat: job.seat, ok: true }); }
    catch (e) {
      say({ seat: job.seat, ok: false, why: String(e.message).split('\n')[0].slice(0, 120) });
      if (e instanceof Stop) { process.exitCode = e.message === 'login' ? 3 : 4; break; }
    }
    await page.waitForTimeout(3000);
  }
  await ctx.close();
})().catch((e) => { say({ ok: false, why: String(e.message).split('\n')[0] }); process.exit(1); });
