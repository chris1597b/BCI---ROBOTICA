// Run npm run build in frontend first, then node --test tests/liveMonitor.test.mjs.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const browser = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/chromium", "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].find(path => path && existsSync(path));

// Executed inside a disposable headless profile. The real app and decoder
// run normally; only the serial device is replaced with a binary stream.
async function exerciseMonitor() {
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function until(predicate, message) {
    for (let i = 0; i < 50; i++) {
      if (predicate()) return;
      await wait(50);
    }
    throw new Error(message);
  }
  function check(condition, message) {
    if (!condition) throw new Error(message);
  }
  const hasCurve = () => !!document.querySelector(".plot polyline");
  const metric = label => [...document.querySelectorAll("article.readout")]
    .find(card => card.querySelector("span")?.textContent === label)?.querySelector("strong")?.textContent;
  const button = label => [...document.querySelectorAll("button")].find(element => element.textContent.trim() === label);
  const noMeasurements = () => !hasCurve() && metric("Atención")?.includes("—") && metric("Calidad EEG")?.includes("—");
  const frame = payload => [170, 170, payload.length, ...payload, (~payload.reduce((a, b) => a + b, 0)) & 255];
  const readings = () => new Uint8Array([
    ...frame([2, 0, 4, 63, 5, 50]),
    ...frame([128, 2, 0, 12]), ...frame([128, 2, 255, 238]),
  ]);
  let controller;
  Object.defineProperty(navigator, "serial", { configurable: true, value: {
    requestPort: async () => ({
      readable: new ReadableStream({ start(stream) { controller = stream; } }),
      open: async () => {}, close: async () => {},
    }),
  } });
  await until(() => document.querySelector(".plot"), "EEG Monitor did not render");
  check(noMeasurements(), "Initial monitor displayed a signal or numeric metrics without a device");
  document.querySelector('a[href="#simulator"]').click();
  const demo = "Activar modo demo (sintético)";
  window.confirm = () => true;
  const originalFetch = window.fetch.bind(window);
  window.fetch = (input, init) => input === "/api/device/connect"
    ? Promise.resolve(Response.json({ ok: true, source: "demo", synthetic: true }))
    : originalFetch(input, init);
  await until(() => button(demo), "Simulator did not offer its explicit demo");
  button(demo).click();
  await until(() => document.querySelector("#attention-slider"), "Simulator demo did not start");
  document.querySelector('a[href="#monitor"]').click();
  await until(() => document.querySelector(".plot"), "Monitor did not open after using the demo");
  check(noMeasurements(), "Demo data leaked into hardware monitor");
  await until(() => button("Conectar banda Bluetooth"), "Monitor did not offer its serial connection");
  button("Conectar banda Bluetooth").click();
  await until(() => controller, "Web Serial connection was not requested");
  await wait(300);
  check(noMeasurements(), "Opening an empty serial stream displayed measurements");
  controller.enqueue(readings());
  await until(() => hasCurve() && metric("Atención")?.startsWith("63"), "Fresh ThinkGear frames did not reach the monitor");
  await until(() => !hasCurve(), "Stale RAW stayed on screen");
  controller.enqueue(readings());
  await until(hasCurve, "Fresh frames did not restore the trace");
  controller.close();
  await until(noMeasurements, "Closed serial stream left measurements on screen");
}

test("EEG Monitor requires current hardware frames, including after leaving the demo", { skip: !browser && "Set CHROME_PATH to a Chromium browser" }, () => {
  const html = readFileSync(new URL("index.html", dist), "utf8");
  const script = html.match(/<script\b[^>]*\bsrc="([^"]+)"/)?.[1];
  assert.ok(script, "Build the frontend before running this test");
  const bundle = readFileSync(new URL(script.replace(/^\//, ""), dist), "utf8").replace(/<\/script/gi, "<\\/script");
  const temp = mkdtempSync(join(tmpdir(), "bci-monitor-test-"));
  try {
    const fixture = join(temp, "monitor.html");
    writeFileSync(fixture, `<!doctype html><div id="root"></div><output id="result"></output>
      <script>location.hash = "monitor";</script><script type="module">${bundle}</script>
      <script type="module">const result = document.querySelector("#result");
        try { await (${exerciseMonitor.toString()})(); result.textContent = "PASS"; }
        catch (e) { result.textContent = "FAIL: " + e.message; }
      </script>`);
    const chrome = spawnSync(browser, ["--headless", "--disable-gpu", "--no-first-run",
      "--disable-background-networking", "--user-data-dir=" + join(temp, "profile"),
      "--virtual-time-budget=15000", "--dump-dom", pathToFileURL(fixture).href],
    { windowsHide: true, encoding: "utf8", timeout: 40000, maxBuffer: 4 * 1024 * 1024 });
    if (chrome.error) throw chrome.error;
    assert.equal(chrome.status, 0, chrome.stderr.slice(-1000));
    const result = chrome.stdout.match(/<output id="result">([^<]*)<\/output>/)?.[1];
    assert.equal(result, "PASS", result || "Browser did not complete the monitor regression");
  } finally {
    rmSync(temp, { recursive: true, force: true, maxRetries: 3 });
  }
});
