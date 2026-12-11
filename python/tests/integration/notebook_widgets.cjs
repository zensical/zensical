// Copyright (c) 2025-2026 Zensical and contributors

// SPDX-License-Identifier: MIT
// All contributions are certified under the DCO

// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to
// deal in the Software without restriction, including without limitation the
// rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
// sell copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:

// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.

// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
// FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
// IN THE SOFTWARE.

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
