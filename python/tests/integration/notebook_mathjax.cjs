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

// The emitted loader is exercised with asynchronous runtimes and navigation.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(0, "utf8");
const settle = () => new Promise(resolve => setImmediate(resolve));

function notebook() {
  const region = {
    rendered: false,
    querySelector() { return this.rendered ? {} : null; }
  };
  return {
    isConnected: true,
    region,
    querySelectorAll() { return [region]; }
  };
}

function runtime(version) {
  const result = {
    version: `${version}.0.0`,
    startup: { promise: Promise.resolve() },
    calls: [],
    cleared: [],
    resets: 0,
    active: false,
    typesetClear(roots) { this.cleared.push(...roots); },
    texReset() { this.resets++; },
    whenReady(action) { return this.startup.promise.then(action); },
    async typesetPromise(regions) {
      assert.equal(this.active, false, "typesetting must be serialized");
      this.active = true;
      this.calls.push(regions);
      await settle();
      for (const region of regions)
        region.rendered = true;
      this.active = false;
    }
  };
  return result;
}

function environment({ version = 4, mathjax, loading = false, autoLoad = true } = {}) {
  let task;
  let domReady;
  let roots = [notebook()];
  const subscriptions = [];
  const appended = [];
  const errors = [];
  const window = {
    MathJax: mathjax,
    document$: {
      subscribe(callback) {
        subscriptions.push(callback);
        callback();
      }
    }
  };
  const document = {
    baseURI: "https://example.test/guide/notebook/",
    readyState: loading ? "loading" : "complete",
    scripts: [],
    currentScript: { dataset: { mathjaxUrl: "/assets/tex-chtml.js" } },
    querySelectorAll() { return roots; },
    addEventListener(event, callback) {
      assert.equal(event, "DOMContentLoaded");
      domReady = callback;
    },
    createElement() {
      const events = {};
      return {
        src: "",
        addEventListener(event, callback) { events[event] = callback; },
        fire(event) { events[event]?.(); },
        remove() {
          document.scripts = document.scripts.filter(script => script !== this);
        }
      };
    },
    head: {
      appendChild(script) {
        appended.push(script);
        document.scripts.push(script);
        if (autoLoad)
          queueMicrotask(() => {
            const config = window.MathJax;
            window.MathJax = runtime(version);
            window.MathJax.config = config;
            script.fire("load");
          });
      }
    }
  };
  const context = vm.createContext({
    window, document, URL, Promise,
    setTimeout(callback) { task = callback; return callback; },
    clearTimeout() { task = undefined; },
    console: { error(...args) { errors.push(args); } }
  });
  return {
    window, document, appended, errors, subscriptions,
    get roots() { return roots; },
    evaluate() { vm.runInContext(source, context); },
    ready() { document.readyState = "complete"; domReady(); },
    async tick() {
      const callback = task;
      task = undefined;
      callback?.();
      await settle();
      await settle();
    },
    navigate(next = [notebook()]) {
      for (const root of roots)
        root.isConnected = false;
      roots = next;
      for (const callback of subscriptions)
        callback();
    }
  };
}

async function main() {
  // Loading is deferred until site scripts have supplied their configuration.
  const initial = environment({ loading: true });
  initial.evaluate();
  await initial.tick();
  assert.equal(initial.appended.length, 0);
  initial.ready();
  await initial.tick();
  assert.equal(initial.appended.length, 1);
  assert.equal(initial.window.MathJax.calls.length, 1);
  assert.equal(initial.window.MathJax.config.startup.typeset, false);

  // An installed runtime must be reused across pages. Detached MathItems must
  // be cleared and repeated script evaluation must not add subscriptions.
  for (const version of [3, 4]) {
    const mathjax = runtime(version);
    const startup = mathjax.startup.promise;
    const env = environment({ mathjax });
    env.evaluate();
    await env.tick();
    const first = env.roots[0];
    env.navigate();
    env.evaluate();
    await env.tick();

    assert.equal(env.appended.length, 0);
    assert.equal(env.window.MathJax, mathjax);
    assert.equal(mathjax.calls.length, 2);
    assert.equal(mathjax.resets, 2);
    assert.deepEqual(mathjax.cleared, [first]);
    assert.equal(env.subscriptions.length, 1);
    assert.equal(env.errors.length, 0);
    if (version === 4)
      assert.equal(mathjax.startup.promise, startup);
    else
      assert.notEqual(mathjax.startup.promise, startup);

    // Navigation away from notebooks must clear their items without a render.
    env.navigate([]);
    await env.tick();
    assert.equal(mathjax.cleared.length, 2);
    assert.equal(mathjax.calls.length, 2);
  }

  // A site's pending configuration must be preserved while loading a runtime.
  const config = Object.freeze({ tex: { macros: { RR: "\\mathbb{R}" } } });
  const configured = environment({ mathjax: config });
  configured.evaluate();
  await configured.tick();
  assert.equal(configured.window.MathJax.config, config);

  // A runtime still loading from the site's component must not be loaded again.
  const external = environment({ autoLoad: false });
  const script = external.document.createElement("script");
  script.src = "https://example.test/vendor/tex-chtml.js";
  external.document.scripts.push(script);
  external.evaluate();
  await external.tick();
  external.window.MathJax = runtime(3);
  script.fire("load");
  await external.tick();
  assert.equal(external.appended.length, 0);
  assert.equal(external.window.MathJax.calls.length, 1);

  // A site's asynchronous initial typeset must not be repeated by the loader.
  for (const version of [3, 4]) {
    const mathjax = runtime(version);
    const env = environment({ mathjax });
    mathjax.startup.promise = settle().then(() => {
      env.roots[0].region.rendered = true;
    });
    env.evaluate();
    await env.tick();
    assert.equal(mathjax.calls.length, 0);
    assert.equal(mathjax.resets, 0);
  }

  // A failed download must be reported and must not poison later attempts.
  const failed = environment({ autoLoad: false });
  failed.evaluate();
  await failed.tick();
  failed.appended[0].fire("error");
  await failed.tick();
  assert.equal(failed.errors.length, 1);
  failed.window.__zensicalNotebookMathJax.refresh();
  await failed.tick();
  assert.equal(failed.appended.length, 2);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
