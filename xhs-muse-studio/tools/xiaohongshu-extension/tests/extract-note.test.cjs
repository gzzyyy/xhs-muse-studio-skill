const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");
const {existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync} = require("node:fs");
const {tmpdir} = require("node:os");
const {basename, dirname, join} = require("node:path");
const {test} = require("node:test");
const {pathToFileURL} = require("node:url");

test("contains only temporary active-tab access", () => {
  const extension = JSON.parse(readFileSync(join(__dirname, "../manifest.json"), "utf8"));
  assert.equal(extension.manifest_version, 3);
  assert.deepEqual(new Set(extension.permissions), new Set(["activeTab", "scripting"]));
  for (const permission of ["host_permissions", "optional_host_permissions", "optional_permissions", "background", "content_scripts"]) {
    assert.equal(extension[permission], undefined);
  }
});

function chromeProfile(context) {
  const tempRoot = realpathSync(tmpdir());
  const prefix = "xhs-muse-chrome-test-";
  const profile = mkdtempSync(join(tempRoot, prefix));
  context.after(() => {
    const resolved = realpathSync(profile);
    assert.equal(dirname(resolved), tempRoot);
    assert.ok(basename(resolved).startsWith(prefix));
    rmSync(resolved, {recursive: true, force: true});
  });
  return profile;
}

function verifyFixture(profile, html) {
  const installedChrome = "C:/Program Files/Google/Chrome/Application/chrome.exe";
  const chrome = process.env.CHROME_PATH ?? (existsSync(installedChrome) ? installedChrome : "chromium");
  const result = spawnSync(chrome, [
    "--headless",
    "--no-first-run",
    "--disable-background-networking",
    "--host-resolver-rules=MAP * ~NOTFOUND",
    `--user-data-dir=${profile}`,
    "--virtual-time-budget=2000",
    "--dump-dom",
    pathToFileURL(html).href
  ], {encoding: "utf8", timeout: 20_000, windowsHide: true});

  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stderr);
  const report = result.stdout.match(/<pre id="report" data-failures="(\d+)">(.*?)<\/pre>/s);
  assert.ok(report, "Chromium did not render the fixture report");
  assert.equal(report[1], "0", report[2]);
}

test("reads and filters only the rendered note in Chromium fixtures", (context) => {
  verifyFixture(chromeProfile(context), join(__dirname, "extract-note.html"));
});

test("shows a preview on demand and exports only selected thumbnail URLs", (context) => {
  const profile = chromeProfile(context);
  const popup = readFileSync(join(__dirname, "../popup.html"), "utf8")
    .replace("<head>", `<head><base href="${pathToFileURL(join(__dirname, "../popup.html"))}">`)
    .replace("</body>", '<pre id="report"></pre><script src="tests/popup-checks.js" defer></script></body>');
  const fixturePath = join(profile, "test-popup.html");
  writeFileSync(fixturePath, popup);
  verifyFixture(profile, fixturePath);
});
