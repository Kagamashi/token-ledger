// PTU vs pay-as-you-go break-even, in the browser.
//
// This is a second implementation of src/token_ledger/breakeven.py. It must give the same
// numbers, the same refusals and the same report: tests/test_web.py runs both on the same
// workloads and compares the full text. Change them together.
//
// Everything is an exact fraction of BigInts, so nothing is lost to floating point.

/** Raised when the workload cannot be sized correctly. Mirrors the command line's errors. */
export class Refusal extends Error {}

// --- exact arithmetic ------------------------------------------------------------------

const gcd = (a, b) => (b === 0n ? a : gcd(b, a % b));

function frac(n, d = 1n) {
  if (d < 0n) [n, d] = [-n, -d];
  const g = gcd(n < 0n ? -n : n, d) || 1n;
  return { n: n / g, d: d / g };
}
const add = (a, b) => frac(a.n * b.d + b.n * a.d, a.d * b.d);
const sub = (a, b) => frac(a.n * b.d - b.n * a.d, a.d * b.d);
const mul = (a, b) => frac(a.n * b.n, a.d * b.d);
const div = (a, b) => frac(a.n * b.d, a.d * b.n);
export const compare = (a, b) => {
  const left = a.n * b.d;
  const right = b.n * a.d;
  return left < right ? -1 : left > right ? 1 : 0;
};
const ZERO = frac(0n);
const ONE = frac(1n);

/** Exact value of a plain decimal string such as "0.3562". */
function decimal(text) {
  const [whole, places = ""] = text.replace(/^[+-]/, "").split(".");
  const value = frac(BigInt(whole + places || "0"), 10n ** BigInt(places.length));
  return text.startsWith("-") ? sub(ZERO, value) : value;
}

/** Only for positions on screen, never for a reported number. */
export const toNumber = (a) => Number((a.n * 1_000_000n) / a.d) / 1_000_000;

const grouped = (digits) => digits.replace(/\B(?=(\d{3})+$)/g, ",");

/** Fixed places with thousands separators, rounding half to even as Python does. */
export function fixed(value, places) {
  const negative = value.n < 0n;
  const n = (negative ? -value.n : value.n) * 10n ** BigInt(places);
  let whole = n / value.d;
  const twice = (n % value.d) * 2n;
  if (twice > value.d || (twice === value.d && whole % 2n === 1n)) whole += 1n;
  const digits = whole.toString().padStart(places + 1, "0");
  const cut = digits.length - places;
  const text = grouped(digits.slice(0, cut)) + (places ? `.${digits.slice(cut)}` : "");
  return negative ? `-${text}` : text;
}
export const percent = (value) => `${fixed(mul(value, frac(100n)), 0)}%`;

// --- input -----------------------------------------------------------------------------

// Long enough for any real workload, short enough that a crafted link cannot stall the tab.
const INTEGER = /^[+-]?\d{1,12}$/;
const DECIMAL = /^[+-]?(?=\.?\d)\d{0,12}(\.\d{0,12})?$/;

function readInteger(flag, text) {
  const trimmed = String(text ?? "").trim();
  if (!trimmed) throw new Refusal(`${flag} is required`);
  if (!INTEGER.test(trimmed)) {
    throw new Refusal(`${flag} must be a whole number of at most 12 digits, got '${trimmed}'`);
  }
  return BigInt(trimmed.replace("+", ""));
}

function readDecimal(flag, text) {
  const trimmed = String(text ?? "").trim();
  if (!trimmed) throw new Refusal(`${flag} is required`);
  if (!DECIMAL.test(trimmed)) {
    throw new Refusal(`${flag} must be a plain number such as 0.5, got '${trimmed}'`);
  }
  return decimal(trimmed);
}

/** A decimal as Python prints it: no sign, a leading zero, no trailing dot. */
function tidyDecimal(text) {
  let tidy = text.trim().replace("+", "").replace(/^(-?)0+(?=\d)/, "$1");
  tidy = tidy.replace(/^(-?)\./, "$10.").replace(/\.$/, "");
  return tidy;
}

// --- the calculation -------------------------------------------------------------------

function lookupModel(data, name) {
  const found = data.ptu_models.models.find((m) => m.model === name);
  if (found) return found;
  const known = data.ptu_models.models.map((m) => m.model).sort().join(", ");
  const generation = /^gpt-(\d+)/.exec(name);
  if (generation && BigInt(generation[1]) >= 6n) {
    throw new Refusal(
      `'${name}' uses normalized-token accounting, with separate weights for cached ` +
        "input, cache writes and long context. This calculator implements the older " +
        `formula, which gives a wrong answer for it. Supported models: ${known}.`,
    );
  }
  throw new Refusal(
    `no PTU sizing constants for '${name}'. Supported models: ${known}. ` +
      "Add constants to prices/ptu-models.yaml from Microsoft's sizing page; do not guess.",
  );
}

/** The committed meter for one token type, or a refusal. A missing price is never zero. */
export function lookupMeter(data, model, sku, tokenType) {
  const { meters } = data.token_prices;
  const found = meters.find(
    (m) => m.model === model && m.deployment_type === sku && m.token_type === tokenType,
  );
  if (found) return found;
  const known = [...new Set(meters.map((m) => `${m.model}/${m.deployment_type}`))].sort();
  throw new Refusal(
    `no price for model='${model}' deployment_type='${sku}' token_type='${tokenType}'. ` +
      `Known combinations: ${known.join(", ")}. ` +
      "Run `token-ledger prices fetch` and update the table by hand.",
  );
}

/** Price of a million tokens on a meter. */
export const perMillion = (meter) =>
  div(mul(decimal(meter.unit_price), frac(1_000_000n)), frac(BigInt(meter.tokens_per_unit)));

/**
 * Size a provisioned deployment for a workload and compare it with pay-as-you-go.
 * `input` holds the command line's options as strings, without the leading dashes.
 */
export function calculate(data, input) {
  const rpm = readInteger("--rpm", input.rpm);
  const averageText = String(input["average-rpm"] ?? "").trim();
  const averageRpm = averageText ? readInteger("--average-rpm", averageText) : rpm;
  const promptTokens = readInteger("--prompt-tokens", input["prompt-tokens"]);
  const responseTokens = readInteger("--response-tokens", input["response-tokens"]);
  const cacheText = String(input["cache-rate"] ?? "").trim() || "0";
  const cacheRate = readDecimal("--cache-rate", cacheText);
  const rateText = String(input["ptu-hourly-rate"] ?? "").trim();
  const rate = readDecimal("--ptu-hourly-rate", rateText);
  const deployment = String(input.deployment ?? "").trim() || "global";

  if (rpm <= 0n) throw new Refusal(`--rpm must be greater than 0, got ${rpm}`);
  if (averageRpm <= 0n || averageRpm > rpm) {
    throw new Refusal(`--average-rpm must be from 1 to the peak (${rpm}), got ${averageRpm}`);
  }
  if (promptTokens <= 0n) {
    throw new Refusal(`--prompt-tokens must be greater than 0, got ${promptTokens}`);
  }
  if (responseTokens < 0n) {
    throw new Refusal(`--response-tokens must not be negative, got ${responseTokens}`);
  }
  if (compare(cacheRate, ZERO) < 0 || compare(cacheRate, ONE) > 0) {
    throw new Refusal(`--cache-rate must be from 0 to 1, got ${tidyDecimal(cacheText)}`);
  }
  if (compare(rate, ZERO) <= 0) {
    throw new Refusal(`--ptu-hourly-rate must be greater than 0, got ${tidyDecimal(rateText)}`);
  }

  const model = lookupModel(data, String(input.model ?? "").trim());
  if (model.max_prompt_tokens && promptTokens > BigInt(model.max_prompt_tokens)) {
    throw new Refusal(
      `provisioned ${model.model} does not accept prompts over ` +
        `${grouped(String(model.max_prompt_tokens))} tokens, got ${grouped(String(promptTokens))}`,
    );
  }
  if (!Object.hasOwn(data.deployment_types, deployment)) {
    throw new Refusal(
      `--deployment must be one of ${Object.keys(data.deployment_types).join(", ")}, ` +
        `got '${deployment}'`,
    );
  }
  const [provisionedSku, paygSku] = data.deployment_types[deployment];
  const limits = model.deployment_types[provisionedSku];
  const hours = BigInt(data.hours_per_month);
  const minutes = hours * 60n;

  const uncached = sub(ONE, cacheRate);
  const normalizedPerRequest = add(
    mul(frac(promptTokens), uncached),
    frac(BigInt(model.output_to_input_ratio) * responseTokens),
  );
  const normalizedTpm = mul(frac(rpm), normalizedPerRequest);
  const rawPtu = div(normalizedTpm, frac(BigInt(model.input_tpm_per_ptu)));
  const step = BigInt(limits.scale_increment);
  const minimum = BigInt(limits.minimum_ptu);
  const steps = (rawPtu.n + rawPtu.d * step - 1n) / (rawPtu.d * step);
  const deployable = steps * step > minimum ? steps * step : minimum;

  const price = (type) => perMillion(lookupMeter(data, model.model, paygSku, type));
  let inputPerMillion = mul(uncached, price("input"));
  if (cacheRate.n !== 0n) {
    inputPerMillion = add(inputPerMillion, mul(cacheRate, price("cached_input")));
  }
  const costPerRequest = div(
    add(mul(frac(promptTokens), inputPerMillion), mul(frac(responseTokens), price("output"))),
    frac(1_000_000n),
  );
  if (costPerRequest.n <= 0n) {
    throw new Refusal(`${model.model} is priced at zero on ${paygSku}; no break-even exists`);
  }

  const ptuMonthly = mul(frac(deployable * hours), rate);
  const paygMonthly = mul(frac(averageRpm * minutes), costPerRequest);
  const crossoverRequests = div(ptuMonthly, costPerRequest);
  const crossoverRpm = div(crossoverRequests, frac(minutes));
  const capacityRpm =
    normalizedPerRequest.n === 0n
      ? null
      : div(frac(deployable * BigInt(model.input_tpm_per_ptu)), normalizedPerRequest);

  return {
    model,
    deployment,
    paygSku,
    rpm,
    averageRpm,
    promptTokens,
    responseTokens,
    cacheRate,
    rateText: tidyDecimal(rateText),
    normalizedTpm,
    rawPtu,
    limits,
    deployable,
    ptuMonthly,
    paygMonthly,
    gap: sub(ptuMonthly, paygMonthly), // positive when pay-as-you-go is cheaper
    crossoverRequests,
    crossoverRpm,
    capacityRpm,
    crossoverReachable: capacityRpm === null || compare(crossoverRpm, capacityRpm) <= 0,
    crossoverShare: div(crossoverRpm, frac(rpm)),
    breakevenRate: div(paygMonthly, frac(deployable * hours)),
    minimumApplies: compare(rawPtu, frac(minimum)) < 0,
  };
}

// --- the command line's report ---------------------------------------------------------

const abs = (a) => (a.n < 0n ? sub(ZERO, a) : a);
export const money = (value) => fixed(abs(value), 2);

function verdict(r, currency) {
  if (r.gap.n === 0n) return "Both options cost the same at this volume.";
  const cheaper = r.gap.n < 0n ? "PTU" : "Pay-as-you-go";
  return `${cheaper} is cheaper by ${money(r.gap)} ${currency} a month at this volume.`;
}

function crossoverNote(r) {
  if (!r.crossoverReachable) {
    return (
      `Never reached: ${r.deployable} PTU are full at ${fixed(r.capacityRpm, 0)} RPM, ` +
      "so at this rate PTU cannot pay off for this request shape."
    );
  }
  if (compare(r.crossoverRpm, frac(r.rpm)) > 0) {
    return `Above your peak of ${grouped(String(r.rpm))} RPM, so this workload does not reach it.`;
  }
  return `PTU pays off once average load passes ${percent(r.crossoverShare)} of your peak.`;
}

/** The same text `token-ledger breakeven` prints. */
export function report(data, r) {
  const { currency, fetched_at: fetchedAt } = data.token_prices.source;
  const int = (value) => grouped(String(value));
  const loadNote =
    r.averageRpm === r.rpm
      ? "assumes the peak is sustained 24/7; see --average-rpm"
      : `${percent(frac(r.averageRpm, r.rpm))} of peak`;
  const minimums = Object.entries(data.deployment_types)
    .map(([name, [sku]]) => `${name} ${r.model.deployment_types[sku].minimum_ptu}`)
    .join(", ");
  return [
    `${r.model.model} (${r.model.version}), ${r.deployment} deployment`,
    "",
    "Workload",
    `  peak load            ${int(r.rpm)} RPM`,
    `  average load         ${int(r.averageRpm)} RPM (${loadNote})`,
    `  prompt tokens        ${int(r.promptTokens)} per request`,
    `  response tokens      ${int(r.responseTokens)} per request`,
    `  cache rate           ${percent(r.cacheRate)}`,
    "",
    "PTU sizing",
    `  normalized TPM       ${fixed(r.normalizedTpm, 0)}`,
    `  calculated           ${fixed(r.rawPtu, 2)} PTU`,
    `  minimum deployment   ${r.limits.minimum_ptu} PTU`,
    `  scale increment      ${r.limits.scale_increment} PTU`,
    `  deployable           ${int(r.deployable)} PTU (set by ${
      r.minimumApplies ? "the minimum deployment" : "the workload"
    })`,
    `  minimum by type      ${minimums}`,
    "",
    `Monthly cost (${data.hours_per_month} hours, ${currency})`,
    `  PTU                  ${money(r.ptuMonthly)}`,
    `  pay-as-you-go        ${money(r.paygMonthly)} (${r.paygSku})`,
    "",
    "Crossover",
    `  volume               ${fixed(r.crossoverRequests, 0)} requests a month`,
    `  as average load      ${fixed(r.crossoverRpm, 1)} RPM`,
    `  break-even PTU rate  ${fixed(r.breakevenRate, 4)} ${currency}/PTU/hour, your volume`,
    `  ${crossoverNote(r)}`,
    "",
    verdict(r, currency),
    "",
    "Hypotheses, not quotes",
    `  PTU rate             ${r.rateText} ${currency}/PTU/hour, supplied by you`,
    `  token prices         public list prices fetched ${fetchedAt}`,
    `  sizing constants     Microsoft Learn, accessed ${data.ptu_models.source.accessed_at}`,
    "",
    "A provisioned deployment cannot be paused: it bills from creation to deletion.",
    "A reservation lowers the rate but does not reserve capacity. Deploy first, then buy.",
  ].join("\n");
}
