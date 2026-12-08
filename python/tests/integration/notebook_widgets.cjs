// Copyright (c) 2025-2026 Zensical and contributors
// SPDX-License-Identifier: MIT

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(0, "utf8");

for (const loading of [true, false]) {
  let ready;
  let loaded = false;
  let renders = 0;
  const appended = [];
  const requirejs = (modules, callback) => {
    assert.deepEqual(Array.from(modules), ["@jupyter-widgets/html-manager/dist/libembed-amd"]);
    callback({ renderWidgets() { renders++; } });
  };
  requirejs.defined = () => loaded;
  const document = {
    readyState: loading ? "loading" : "complete",
    querySelector() { return { textContent: '{"version_major":2}' }; },
    createElement() { return {}; },
    addEventListener(event, callback) {
      assert.equal(event, "DOMContentLoaded");
      ready = callback;
    },
    body: { appendChild(script) { appended.push(script); } }
  };
  const context = vm.createContext({ document, window: { requirejs } });

  // Both a full page load and a first visit through instant navigation are handled.
  vm.runInContext(source, context);
  assert.equal(appended.length, loading ? 0 : 1);
  if (loading) {
    document.readyState = "interactive";
    ready();
  }
  assert.equal(appended.length, 1);
  assert.match(appended[0].src, /html-manager@.*\/dist\/embed-amd.js$/);

  // Later visits reuse the AMD module and render each new notebook.
  loaded = true;
  document.readyState = "complete";
  vm.runInContext(source, context);
  vm.runInContext(source, context);
  assert.equal(renders, 2);
  assert.equal(appended.length, 1);

  document.querySelector = () => null;
  vm.runInContext(source, context);
  assert.equal(renders, 2);
}
