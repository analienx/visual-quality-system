// Use the built page in Chrome like a visitor: node scripts/web_smoke.mjs SITE  (needs playwright-core)
import { chromium } from "playwright-core";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";

const [root] = process.argv.slice(2);
const types = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".css": "text/css", ".svg": "image/svg+xml" };
const server = http.createServer((request, response) => {
  const file = path.join(root, request.url === "/" ? "index.html" : decodeURIComponent(request.url));
  if (!fs.existsSync(file)) return response.writeHead(404).end();
  response.writeHead(200, { "content-type": types[path.extname(file)] || "application/octet-stream" });
  fs.createReadStream(file).pipe(response);
}).listen(0);
const home = `http://localhost:${server.address().port}`;
const browser = await chromium.launch({ channel: "chrome" });
const page = await browser.newPage();
const problems = [];
page.on("console", (m) => { if (["error", "warning"].includes(m.type())) problems.push(m.text()); });
page.on("pageerror", (e) => problems.push(e.message));
page.on("request", (r) => {
  if (r.method() !== "GET" || !(r.url().startsWith(home) || /^(blob|data):/.test(r.url()))) problems.push(`left the page: ${r.method()} ${r.url()}`);
});

await page.goto(home);
await page.setInputFiles("#file", { name: "broken.pbix", mimeType: "application/octet-stream", buffer: Buffer.from("not a zip") });
await page.waitForSelector("#error:not([hidden])", { timeout: 60000 });
assert.match(await page.textContent("#error"), /not a readable \.pbix/);

// The sample as a visitor's own file, so that a download is offered.
await page.setInputFiles("#file", { name: "mine.pbix", mimeType: "application/octet-stream", buffer: fs.readFileSync(path.join(root, "sample.pbix")) });
await page.waitForSelector("#sketch img", { timeout: 60000 });
assert.match(await page.textContent("#question"), /misunderstand\?[\s\S]*PAGE /);
await page.click("#peek");
assert.ok(await page.isVisible("#question"));
await page.click("#ask");
await page.waitForFunction(() => document.getElementById("copied").textContent !== "");
await page.check("#dark");
await page.click("#make");
await page.waitForSelector("#result:not([hidden])", { timeout: 60000 });
assert.equal(await page.textContent("#verdict"), "Your new report is ready");
const [download] = await Promise.all([page.waitForEvent("download"), page.click("#download")]);
assert.equal(download.suggestedFilename(), "mine new look.pbix");
assert.equal(fs.readFileSync(await download.path()).subarray(0, 2).toString(), "PK");
assert.deepEqual(problems, []);
console.log("the page works, and nothing left it");
await browser.close();
server.close();
