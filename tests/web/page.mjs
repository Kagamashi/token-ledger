// Runs the real web/app.js on a small stand-in for the browser and compares what the page says
// with the command line's report for the same workload.
// Usage: node tests/web/page.mjs cases.json
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import data from "../../web/data.js";

// --- just enough browser ---------------------------------------------------------------

class Node {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), childNodes: [], attributes: {}, listeners: {} });
    Object.assign(this, { style: {}, dataset: {}, value: "", hidden: false, className: "" });
  }
  get children() { return this.childNodes.filter((c) => c instanceof Node); }
  get textContent() { return this.childNodes.map((c) => (c instanceof Node ? c.textContent : c)).join(""); }
  set textContent(text) { this.childNodes = [String(text)]; }
  append(...nodes) { this.childNodes.push(...nodes); }
  replaceChildren(...nodes) { this.childNodes = nodes; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(type, listener) { (this.listeners[type] ??= []).push(listener); }
  fire(type, event = {}) { for (const listener of this.listeners[type] ?? []) listener(event); }
  get options() { return this.children.flatMap((c) => (c.tagName === "OPTGROUP" ? c.children : [c])); }
  get tBodies() { return [this.body ??= new Node("tbody")]; }
}

const html = readFileSync(new URL("../../web/index.html", import.meta.url), "utf8");
const byId = {};
for (const [, tag, id] of html.matchAll(/<([a-z0-9]+)\b[^>]*?\bid="([^"]+)"/g)) byId[id] = new Node(tag);
const names = [...html.matchAll(/<(?:input|select)\b[^>]*?\bname="([^"]+)"/g)].map((m) => m[1]);
byId.workload.elements = Object.fromEntries(names.map((name) => [name, byId[name]]));
const labels = {};
for (const [, id, text] of html.matchAll(/<label for="([^"]+)">(.*?)<\/label>/g)) {
  labels[id] = new Node("label");
  labels[id].textContent = text.replace(/<[^>]+>/g, "");
}

const page = new Node("window");
globalThis.window = page;
globalThis.document = {
  getElementById: (id) => byId[id] ?? null,
  createElement: (tag) => new Node(tag),
  querySelector: (selector) => labels[/^label\[for="(.+)"\]$/.exec(selector)[1]] ?? null,
  querySelectorAll: () => [],
};
globalThis.Option = class extends Node {
  constructor(text, value) { super("option"); this.textContent = text; this.value = value; }
};
globalThis.location = { hash: "", href: "http://localhost/" };
let replaced = [];
globalThis.history = { replaceState: (state, title, url) => { replaced.push(url); location.hash = url; } };
let copied = null;
Object.defineProperty(globalThis, "navigator", {
  value: { clipboard: { writeText: async (text) => { copied = text; } } }, configurable: true,
});

await import("../../web/app.js");

const text = (id) => byId[id].textContent;
function open(input) {
  location.hash = `#${new URLSearchParams(input)}`;
  page.fire("hashchange");
}
const tokensRead = data.token_prices.source.fetched_at;
const ratesRead = data.ptu_rates.source.fetched_at;
function assertSourced(shown, date) {
  for (const part of ["Hypothesis", "Azure Retail Prices API", date]) assert.ok(shown.includes(part), shown);
}

// --- the first visit -------------------------------------------------------------------

assert.match(text("eyebrow"), /^Example workload/);
assert.match(text("verdict"), /cheaper by [\d,.]+ USD a month$/);

// --- every exported workload -----------------------------------------------------------

const number = (string) => Number(string.replaceAll(",", ""));
const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
for (const { input, expected } of cases) {
  open(input);
  try {
    assertSourced(text("rate-source"), ratesRead);
    if ("refused" in expected) {
      assert.ok(byId.details.hidden);
      assert.ok(byId["answer-source"].hidden);
      assert.doesNotMatch(text("answer") + text("verdict") + text("switch"), /cheaper/);
      assert.ok(text("switch").length > 10);
      assert.equal(names.filter((n) => byId[n].getAttribute("aria-invalid") === "true").length, 1);
      if (/^gpt-(\d\d|[6-9])/.test(input.model)) assert.match(text("switch"), /normalized-token accounting/);
      continue;
    }
    assert.ok(!byId.details.hidden);
    assert.equal(text("report"), expected.report);
    const lines = expected.report.split("\n");
    const verdict = lines.find((line) => line.endsWith("at this volume."));
    const shown = text("switch");
    if (verdict.startsWith("Both")) {
      assert.equal(text("verdict"), "Both options cost the same");
      assert.match(shown, /^You are exactly at the crossover/);
    } else {
      assert.equal(`${text("verdict")} at this volume.`, verdict);
      if (expected.report.includes("Never reached")) assert.match(shown, /^More load does not change that/);
      else {
        const [, kind, point, you] =
          /^(PTU becomes cheaper above|Pay-as-you-go becomes cheaper below) ([\d,.]+) RPM .* You are at ([\d,]+) RPM/.exec(shown);
        assert.equal(kind.startsWith("PTU"), verdict.startsWith("Pay"));
        assert.equal(number(you), Number(input["average-rpm"] || input.rpm));
        // The two numbers on screen must agree with the sentence, also after rounding.
        if (kind.startsWith("PTU")) assert.ok(number(you) < number(point), shown);
        else assert.ok(number(you) > number(point), shown);
        assert.equal(shown.includes("above your peak"), number(point) > Number(input.rpm), shown);
      }
    }
    const width = (bar) => parseFloat(bar.children[2].style.width);
    const [ptu, payg] = byId.bars.children.map(width);
    const costs = lines.slice(lines.findIndex((l) => l.startsWith("Monthly cost")) + 1).slice(0, 2);
    byId.bars.children.forEach((bar, i) => {
      assert.equal(bar.children[1].textContent, `${/ ([\d,.]+)( \(|$)/.exec(costs[i])[1]} USD`);
    });
    if (verdict.startsWith("PTU")) assert.ok(ptu <= payg);
    if (verdict.startsWith("Pay")) assert.ok(payg <= ptu);
    assertSourced(text("answer-source"), tokensRead);
    assertSourced(text("cost-source"), tokensRead);
    assertSourced(text("rates-source"), ratesRead);
    assert.equal(byId.rates.tBodies[0].children.length, 3);
    for (const row of byId.tokens.tBodies[0].children) assertSourced(row.textContent, tokensRead);
  } catch (error) {
    console.error("WORKLOAD", JSON.stringify(input));
    throw error;
  }
}

// --- links, editing, sharing -----------------------------------------------------------

const example = {
  model: "gpt-5.4-mini", rpm: "1000", "prompt-tokens": "2000", "response-tokens": "200",
  "ptu-hourly-rate": "0.3562",
};
open({ ...example, model: "gpt-5", deployment: "", "cache-rate": "" }); // once crashed the page
assert.ok(byId.details.hidden);
assert.equal(byId.deployment.value, "global");
open({ ...example, model: "<b>x</b>", deployment: "__proto__" });
assert.ok(byId.details.hidden);
open({ model: "gpt-5.4-mini" });
assert.match(text("switch"), /is required/);

open(example);
const edit = (name, value) => {
  byId[name].value = value;
  byId.workload.fire("input", { target: Object.assign(byId[name], { name }) });
};
replaced = [];
edit("average-rpm", "990");
assert.match(text("eyebrow"), /^For your workload/);
assert.match(replaced[0], /^#model=gpt-5\.4-mini&.*average-rpm=990/);
edit("deployment", "data-zone"); // keeps the one-month term, at the new type's price
const month = data.ptu_rates.rates.find((r) => r.deployment === "data-zone" && r.term === "1-month");
assert.equal(byId["ptu-hourly-rate"].value, month.hourly);

history.replaceState = () => { throw new Error("SecurityError: too many calls"); };
edit("average-rpm", "10");
assert.match(text("report"), /average load         10 RPM/);
byId.copy.fire("click");
await new Promise((resolve) => setTimeout(resolve));
assert.match(copied, /^http:\/\/localhost\/#.*average-rpm=10&/);

console.log(`page: ${cases.length} cases, 0 failures`);
