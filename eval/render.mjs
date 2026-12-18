// Screenshots the HTML pages listed in a manifest (see eval/render.py).
import { createRequire } from "module";
import { readFileSync } from "fs";
import { pathToFileURL } from "url";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const manifest = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 390, height: 300 }, deviceScaleFactor: 2 });
for (const { html, png } of manifest) {
  await page.goto(pathToFileURL(html).href);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: png, fullPage: true });
}
await browser.close();
