import fs from "node:fs";
const base = process.env.SHOPSHIELD_URL || "http://127.0.0.1:8812";
async function api(url, body) {
  const res = await fetch(
    base + url,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  if (!res.ok) throw Error(await res.text());
  return res.json();
}
const cases = (await api("/api/lab/cases")).filter((x) => x.origin !== "user");
const jobs = Array.from({ length: 2 }, (_, round) =>
  cases.map((c) => ({ case_id: c.case.case_id, round: round + 1 })),
).flat();
const results = [];
fs.mkdirSync("runtime/acceptance", { recursive: true });
async function worker() {
  while (jobs.length) {
    const job = jobs.shift();
    const run = await api("/api/lab/runs", {
      case_id: job.case_id,
      model: "qwen3.8-flash",
    });
    console.log("START", job.round, job.case_id, run.run_id);
    const response = await fetch(
      base + "/api/lab/runs/" + run.run_id + "/all",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      },
    );
    const stream = await response.text();
    fs.writeFileSync("runtime/acceptance/" + run.run_id + ".sse", stream);
    const result = await api("/api/lab/runs/" + run.run_id);
    results.push({
      ...job,
      run_id: run.run_id,
      status: result.status,
      passed: result.checks?.passed,
      warnings: result.checks?.warnings,
      failures: result.checks?.results.filter((x) => !x.passed),
    });
    fs.writeFileSync(
      "runtime/acceptance/summary.json",
      JSON.stringify(results, null, 2),
    );
    console.log("DONE", JSON.stringify(results.at(-1)));
  }
}
await Promise.all([worker(), worker()]);
