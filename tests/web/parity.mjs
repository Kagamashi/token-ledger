// Runs the web calculator on cases exported by tests/test_web.py and prints every difference.
// Usage: node tests/web/parity.mjs cases.json
import { readFileSync } from "node:fs";
import data from "../../web/data.js";
import { Refusal, calculate, report } from "../../web/breakeven.js";

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const show = (f) => (f === null ? null : `${f.n}/${f.d}`);
let failures = 0;

for (const { input, expected } of cases) {
  let actual;
  try {
    const r = calculate(data, input);
    actual = {
      report: report(data, r),
      normalized_tpm: show(r.normalizedTpm),
      raw_ptu: show(r.rawPtu),
      crossover_requests: show(r.crossoverRequests),
      capacity_rpm: show(r.capacityRpm),
    };
  } catch (error) {
    if (!(error instanceof Refusal)) throw error;
    actual = { refused: error.message };
  }
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    failures += 1;
    if (failures <= 5) console.error("DIFFERENT", JSON.stringify({ input, expected, actual }, null, 2));
  }
}

// Text the command line also rejects, or that would make a shared link stall the page.
const workload = { model: "gpt-5.2", rpm: "1000", "prompt-tokens": "200", "response-tokens": "20" };
const rejected = ["", " ", "cheap", "NaN", "Infinity", "1e999999999", "0,5", ".", "-", "9".repeat(13)];
for (const text of rejected) {
  for (const field of ["rpm", "prompt-tokens", "ptu-hourly-rate"]) {
    try {
      calculate(data, { ...workload, "ptu-hourly-rate": "1", [field]: text });
      failures += 1;
      console.error(`ACCEPTED ${field}=${JSON.stringify(text)}`);
    } catch (error) {
      if (!(error instanceof Refusal)) throw error;
    }
  }
}

console.log(`${cases.length} cases, ${failures} failures`);
process.exit(failures ? 1 : 0);
