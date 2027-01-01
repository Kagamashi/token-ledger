// The page around breakeven.js. Inputs live in the URL fragment under the command line's option
// names, so a result can be shared and nothing reaches a server.
import data from "./data.js";
import {
  Refusal, calculate, compare, fixed, lookupMeter, money, percent, perMillion, report, toNumber,
} from "./breakeven.js";

const $ = (id) => document.getElementById(id);
const form = $("workload");
const FIELDS = [
  "model", "rpm", "average-rpm", "prompt-tokens", "response-tokens", "cache-rate",
  "ptu-hourly-rate", "deployment",
];
// The README's example, so the first view shows a real answer.
const EXAMPLE = {
  model: "gpt-5.4-mini", rpm: "1000", "average-rpm": "700", "prompt-tokens": "2000",
  "response-tokens": "200", "cache-rate": "0.5", "ptu-hourly-rate": "0.3562", deployment: "global",
};
const TERMS = { hourly: "Hourly", "1-month": "1-month reservation", "1-year": "1-year reservation" };
const DEPLOYMENTS = { global: "Global", "data-zone": "Data Zone", regional: "Regional" };
const REGIONS = { swedencentral: "Sweden Central" };

const { currency } = data.token_prices.source;
const rates = data.ptu_rates.rates;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

/** "Hypothesis", the source and the date: shown next to every price. */
function provenance(source, what = "") {
  const region = REGIONS[source.region] ?? source.region;
  return [
    el("strong", { textContent: "Hypothesis" }),
    `, not a quote. ${what}`,
    el("a", { href: source.docs, rel: "noopener", textContent: "Azure Retail Prices API" }),
    `, ${region}, read `,
    el("span", { className: "date", textContent: `${source.fetched_at}.` }),
  ];
}

// --- controls --------------------------------------------------------------------------

function fillModels() {
  const priced = new Set(data.token_prices.meters.map((m) => m.model));
  const names = data.ptu_models.models.map((m) => m.model);
  const group = (label, options) =>
    el("optgroup", { label }, ...options.map(([value, text]) => new Option(text, value)));
  $("model").replaceChildren(
    group("Ready to compare", names.filter((n) => priced.has(n)).map((n) => [n, n])),
    group("No token price in the table yet", names.filter((n) => !priced.has(n)).map((n) => [n, n])),
    group("Not supported", [["gpt-6", "GPT-6 and newer"]]),
  );
}

/** A shared link may name something the list does not offer. Show it, so it can be refused. */
function setSelect(select, value) {
  if (![...select.options].some((option) => option.value === value)) {
    select.append(new Option(value || "(none)", value));
  }
  select.value = value;
}

function readFragment() {
  const text = location.hash.slice(1);
  const given = new URLSearchParams(text);
  // An empty address shows the example. A partial one keeps its gaps, which then get asked for.
  const values = text ? Object.fromEntries(given) : EXAMPLE;
  for (const name of FIELDS) {
    const value = values[name] || { "cache-rate": "0", deployment: "global" }[name] || "";
    if (form.elements[name].tagName === "SELECT") setSelect(form.elements[name], value);
    else form.elements[name].value = value;
  }
}

const readForm = () =>
  Object.fromEntries(FIELDS.map((name) => [name, form.elements[name].value.trim()]));

function fragment(input) {
  return `#${new URLSearchParams(Object.entries(input).filter(([, value]) => value !== ""))}`;
}

const matchingRate = (input) =>
  rates.find((r) => r.deployment === input.deployment && Number(r.hourly) === Number(input["ptu-hourly-rate"] || NaN));

function drawPresets(input) {
  const chosen = matchingRate(input);
  const offered = rates.filter((r) => r.deployment === input.deployment);
  // Keep the buttons in place while focus is on one of them, or a keyboard user loses it.
  const buttons = [...$("presets").children];
  if (buttons.map((b) => b.value).join() !== offered.map((r) => r.hourly).join()) {
    $("presets").replaceChildren(
      ...offered.map((rate) => {
        const button = el(
          "button", { type: "button", value: rate.hourly },
          el("b", { textContent: rate.hourly }), TERMS[rate.term],
        );
        button.addEventListener("click", () => {
          form.elements["ptu-hourly-rate"].value = rate.hourly;
          update();
        });
        return button;
      }),
    );
  }
  [...$("presets").children].forEach((button, index) => {
    button.setAttribute("aria-pressed", String(offered[index] === chosen));
  });
  $("rate-source").replaceChildren(
    ...(chosen
      ? provenance(data.ptu_rates.source, `${TERMS[chosen.term]} list price, ${DEPLOYMENTS[chosen.deployment]}. `)
      : provenance(data.ptu_rates.source, "This is your own figure. The buttons show public list prices: ")),
  );
}

// --- the answer ------------------------------------------------------------------------

/** The command line's wording, with this page's field names and advice. */
function explain(message, input) {
  if (message.startsWith("no price for")) {
    const [, sku] = data.deployment_types[input.deployment];
    return (
      `The price table has no pay-as-you-go price (${sku}) for ${input.model}, so there is nothing ` +
      "fair to compare with. Try another deployment type or model."
    );
  }
  if (message.startsWith("no PTU sizing constants")) return message.replace(/ Add constants.*$/, "");
  return message.replace(/^--([a-z-]+)/, (flag, name) => {
    const label = document.querySelector(`label[for="${name}"]`);
    return label ? `“${label.textContent}”` : flag;
  });
}

function drawRefusal(error, input) {
  $("answer").className = "card refused";
  delete $("answer").dataset.winner;
  const problem = /^--([a-z-]+)/.exec(error.message)?.[1];
  $("eyebrow").textContent = problem ? "Check your numbers" : "No estimate, on purpose";
  $("verdict").textContent = problem ? "That input does not work" : "This one is refused, not guessed";
  $("switch").textContent = explain(error.message, input);
  const field = problem ?? (/accept prompts over/.test(error.message) ? "prompt-tokens" : "model");
  for (const name of FIELDS) {
    form.elements[name].setAttribute("aria-invalid", String(name === field));
  }
  $("answer-source").hidden = true;
  $("details").hidden = true;
}

const whole = (n) => ({ n, d: 1n });
const rpmText = (value, places = 0) => `${fixed(value, places)} RPM`;

/** The crossover with enough decimals to tell it from your average, your peak and zero. */
function crossoverText(r) {
  const near = [0n, r.averageRpm, r.rpm].map(whole).filter((v) => compare(v, r.crossoverRpm) !== 0);
  let places = 0;
  while (places < 6 && near.some((v) => fixed(v, places) === fixed(r.crossoverRpm, places))) places += 1;
  return rpmText(r.crossoverRpm, places);
}

/** At what load the answer changes, in a sentence. */
function switchText(r) {
  const limit = `${fixed(r.breakevenRate, 4)} ${currency}`;
  if (!r.crossoverReachable) {
    return (
      `More load does not change that: ${fixed(whole(r.deployable), 0)} PTU are full at ` +
      `${rpmText(r.capacityRpm)}, before they become cheaper. For your load, a PTU would have to ` +
      `cost less than ${limit} an hour.`
    );
  }
  const average = whole(r.averageRpm);
  const point = `${crossoverText(r)} on average (${percent(r.crossoverShare)} of your peak)`;
  const above = compare(r.crossoverRpm, whole(r.rpm)) > 0;
  if (r.gap.n > 0n) {
    return (
      `PTU becomes cheaper above ${point}. You are at ${rpmText(average)}` +
      `${above ? ", and that point is above your peak" : ""}.`
    );
  }
  if (r.gap.n < 0n) return `Pay-as-you-go becomes cheaper below ${point}. You are at ${rpmText(average)}.`;
  return `You are exactly at the crossover: ${point}.`;
}

function drawBars(r) {
  const costs = [["PTU", "ptu", r.ptuMonthly], ["Pay-as-you-go", "payg", r.paygMonthly]];
  const most = Math.max(...costs.map(([, , cost]) => toNumber(cost)));
  $("bars").replaceChildren(
    ...costs.map(([label, kind, cost]) => {
      const bar = el("i", { className: kind });
      bar.style.width = `${(100 * toNumber(cost)) / most}%`;
      const value = el("b", { textContent: `${money(cost)} ${currency}` });
      return el("div", { className: "bar" }, el("span", { textContent: label }), value, bar);
    }),
  );
}

function drawStrip(r) {
  const average = Number(r.averageRpm);
  const peak = Number(r.rpm);
  const crossover = toNumber(r.crossoverRpm);
  const capacity = r.capacityRpm === null ? Infinity : toNumber(r.capacityRpm);
  // To the point where the PTUs are full, unless that is far beyond anything of interest.
  const wanted = Math.max(peak * 1.25, r.crossoverReachable ? crossover * 1.25 : 0);
  const end = Math.min(capacity, wanted);
  const share = (value) => Math.min(100, (100 * value) / end);
  const label = (text, at) => {
    const node = el("span", { textContent: text });
    if (at > 50) node.style.right = `${100 - at}%`;
    else node.style.left = `${at}%`;
    return node;
  };

  const payg = el("i", { className: "payg" });
  const bar = el("div", { className: "strip-bar" }, payg);
  payg.style.flex = r.crossoverReachable ? `${share(crossover)} 0 0` : "1 0 0";
  if (r.crossoverReachable) {
    const ptu = el("i", { className: "ptu" });
    ptu.style.flex = `${100 - share(crossover)} 0 0`;
    bar.append(ptu);
  }
  const tick = el("div", { className: "tick" });
  tick.style.left = `${share(average)}%`;
  const you = `You: ${rpmText(whole(r.averageRpm))}`;
  const change = r.crossoverReachable ? `Changes at ${crossoverText(r)}` : "Never changes at this PTU price";
  const full = end === capacity ? `${rpmText(r.capacityRpm)}, PTUs full` : `${end.toLocaleString("en-US", { maximumFractionDigits: end < 10 ? 2 : 0 })} RPM`;
  const key = (kind, text) => el("span", {}, el("i", { className: kind }), text);

  $("strip").setAttribute("aria-label", `Average load from 0 to ${full}. ${change}. ${you}.`);
  $("strip").replaceChildren(
    el("div", { className: "strip-row" }, label(change, r.crossoverReachable ? share(crossover) : 0)),
    el("div", { className: "strip-plot" }, bar, tick),
    el("div", { className: "strip-row" }, label(you, share(average))),
    el("div", { className: "strip-ends" }, el("span", { textContent: "0" }), el("span", { textContent: full })),
    el("div", { className: "key" },
      key("payg", "pay-as-you-go is cheaper"),
      ...(r.crossoverReachable ? [key("ptu", "PTU is cheaper")] : [])),
  );
}

const yours = () => el("span", { className: "yours", textContent: " ← yours" });

function drawRates(input) {
  const chosen = matchingRate(input);
  const offered = rates.filter((rate) => rate.deployment === input.deployment);
  $("rates").tBodies[0].replaceChildren(
    ...offered.map((rate) => {
      const r = calculate(data, { ...input, "ptu-hourly-rate": rate.hourly });
      const winner = r.gap.n === 0n ? "Same cost" : r.gap.n < 0n ? "PTU" : "Pay-as-you-go";
      const wins = r.crossoverReachable ? `${percent(r.crossoverShare)} of peak` : "Never";
      return el(
        "tr", {},
        el("th", { scope: "row" }, TERMS[rate.term], rate === chosen ? yours() : "", el("small", { textContent: `${rate.hourly} ${currency} an hour` })),
        el("td", { textContent: money(r.ptuMonthly) }),
        el("td", {}, winner, el("small", { textContent: `by ${money(r.gap)}` })),
        el("td", { textContent: wins }),
      );
    }),
  );
  $("rates-source").replaceChildren(
    ...provenance(data.ptu_rates.source, "A reservation price covers the whole term; here it is divided by its hours. "),
  );
}

function drawSizing(r) {
  const minimums = Object.entries(data.deployment_types)
    .map(([name, [sku]]) => `${DEPLOYMENTS[name]} ${r.model.deployment_types[sku].minimum_ptu}`);
  const rows = [
    ["Your workload needs", `${fixed(r.rawPtu, 2)} PTU`],
    [`You would deploy${r.minimumApplies ? ", because of the minimum" : ""}`, `${fixed(whole(r.deployable), 0)} PTU`],
    ["Smallest deployment", minimums.join(", ")],
    ["Sold in steps of", `${r.limits.scale_increment} PTU`],
  ];
  $("sizing").replaceChildren(
    ...rows.flatMap(([term, value]) => [el("dt", { textContent: term }), el("dd", { textContent: value })]),
  );
  const { docs, accessed_at: accessed } = data.ptu_models.source;
  $("sizing-source").replaceChildren(
    `${r.model.model} version ${r.model.version}. Sizing constants from `,
    el("a", { href: docs, rel: "noopener", textContent: "Microsoft Learn" }), `, read ${accessed}.`,
  );
}

function drawTokens(r) {
  const kinds = [["Input", "input"], ["Cached input", "cached_input"], ["Output", "output"]]
    .filter(([, kind]) => kind !== "cached_input" || r.cacheRate.n !== 0n);
  $("tokens").tBodies[0].replaceChildren(
    ...kinds.map(([label, kind]) => {
      const price = perMillion(lookupMeter(data, r.model.model, r.paygSku, kind));
      return el(
        "tr", {},
        el("th", { scope: "row", textContent: label }),
        el("td", { textContent: `${fixed(price, 3)} ${currency}` }),
        el("td", {}, el("small", {}, ...provenance(data.token_prices.source, `${r.paygSku} list price. `))),
      );
    }),
  );
}

function drawResult(input, r) {
  $("answer").className = "card";
  $("answer").dataset.winner = r.gap.n < 0n ? "ptu" : r.gap.n > 0n ? "payg" : "";
  $("eyebrow").textContent = isExample ? "Example workload. Put in your own numbers." : "For your workload";
  const winner = r.gap.n < 0n ? "PTU" : "Pay-as-you-go";
  $("verdict").textContent = r.gap.n === 0n
    ? "Both options cost the same"
    : `${winner} is cheaper by ${money(r.gap)} ${currency} a month`;
  $("switch").textContent = switchText(r);
  const ptuPrice = matchingRate(input)
    ? `a public list price read ${data.ptu_rates.source.fetched_at}`
    : "your own figure";
  $("answer-source").replaceChildren(
    ...provenance(
      data.token_prices.source,
      `PTU price: ${r.rateText} ${currency} an hour, ${ptuPrice}. Token prices: public list prices. `,
    ),
  );
  $("answer-source").hidden = false;
  for (const name of FIELDS) form.elements[name].removeAttribute("aria-invalid");

  drawBars(r);
  drawStrip(r);
  drawRates(input);
  drawSizing(r);
  drawTokens(r);
  const age = Math.floor((Date.now() - Date.parse(data.token_prices.source.fetched_at)) / 86_400_000);
  $("cost-source").replaceChildren(
    ...provenance(data.token_prices.source, `A month is ${data.hours_per_month} hours. Token prices: `),
    age > 90 ? ` These prices are ${age} days old and may have changed.` : "",
  );
  const options = Object.entries(input).filter(([, value]) => value !== "");
  $("command").textContent = `uv run token-ledger breakeven ${options.map(([k, v]) => `--${k} ${v}`).join(" ")}`;
  $("report").textContent = report(data, r);
  $("details").hidden = false;
}

function draw() {
  const input = readForm();
  drawPresets(input);
  try {
    drawResult(input, calculate(data, input));
  } catch (error) {
    if (!(error instanceof Refusal)) throw error;
    drawRefusal(error, input);
  }
}

let isExample = false;

function update() {
  isExample = false;
  $("copied").textContent = "";
  draw();
  try {
    history.replaceState(null, "", fragment(readForm()));
  } catch {
    // Browsers limit how often this may be called. The answer above is already right.
  }
}

// --- start -----------------------------------------------------------------------------

fillModels();
$("deployment").replaceChildren(
  ...Object.keys(data.deployment_types).map((name) => new Option(DEPLOYMENTS[name], name)),
);
document.querySelectorAll(".currency").forEach((node) => { node.textContent = currency; });
$("method").href = data.ptu_models.source.docs;

let term = null; // the list price in use, so changing the deployment type keeps the same term
form.addEventListener("input", (event) => {
  if (event.target.name === "deployment" && term) {
    const same = rates.find((r) => r.deployment === event.target.value && r.term === term);
    if (same) form.elements["ptu-hourly-rate"].value = same.hourly;
  }
  update();
  term = matchingRate(readForm())?.term ?? null;
});
form.addEventListener("click", () => { term = matchingRate(readForm())?.term ?? null; });
form.addEventListener("submit", (event) => event.preventDefault());
$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(new URL(fragment(readForm()), location.href).href);
    $("copied").textContent = "Link copied.";
  } catch {
    $("copied").textContent = "Your browser blocked copying. Use the address bar instead.";
  }
});

function start() {
  isExample = location.hash.length < 2;
  readFragment();
  term = matchingRate(readForm())?.term ?? null;
  draw();
}
window.addEventListener("hashchange", start);
start();
