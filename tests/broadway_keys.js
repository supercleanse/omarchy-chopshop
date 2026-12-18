// Real input for a Broadway display: a headless Chromium on the Broadway web
// client (gtk4-broadwayd :N serves http://127.0.0.1:(8080+N)/), driven by
// one command per line on stdin; prints "ok" after each. Commands:
//   press <Key>        Playwright key name, e.g. Enter, Shift+A, Control+a
//   type <text>        types text with real key events
//   click <x> <y>      mouse click at page coordinates
//   dblclick <x> <y>
//   wait <ms>
//   shot <path>        screenshot of the page
//   quit
const { chromium } = require("playwright");
(async () => {
  const url = process.argv[2] || "http://127.0.0.1:8087/";
  // The system Chromium: Playwright's own download may not match its version.
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium" });
  const page = await browser.newPage({ viewport: { width: 1024, height: 760 } });
  await page.goto(url);
  await page.waitForTimeout(1500);
  await page.mouse.move(300, 300);
  const rl = require("readline").createInterface({ input: process.stdin });
  for await (const line of rl) {
    const sp = line.indexOf(" ");
    const cmd = sp < 0 ? line : line.slice(0, sp);
    const arg = sp < 0 ? "" : line.slice(sp + 1);
    try {
      if (cmd === "press") await page.keyboard.press(arg);
      else if (cmd === "type") await page.keyboard.type(arg, { delay: 25 });
      else if (cmd === "click" || cmd === "dblclick") {
        const [x, y] = arg.split(" ").map(Number);
        if (cmd === "click") await page.mouse.click(x, y); else await page.mouse.dblclick(x, y);
      } else if (cmd === "wait") await page.waitForTimeout(Number(arg));
      else if (cmd === "shot") await page.screenshot({ path: arg });
      else if (cmd === "quit") break;
      console.log("ok");
    } catch (e) {
      console.log("err " + e.message);
    }
  }
  await browser.close();
  process.exit(0);
})();
