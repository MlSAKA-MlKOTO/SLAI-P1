import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
const folder = fs.mkdtempSync(path.join(os.tmpdir(), "shopshield-lab-tests-"));
process.env.SHOPSHIELD_LAB_DIR = folder;
const store = await import("../app/lab-store.mjs");
const lab = await import("../app/lab.mjs");
const { business, getSession, dropSession } = await import("../app/agent.mjs");
const { inspectImage } = await import("../app/vision.mjs");
test("catalog and uploaded images survive a fresh process; reject fake image types", () => {
  const input = fs.readFileSync(store.assetFile(store.asset("MUG_BROKEN")));
  const saved = store.uploadAsset({
    name: "buyer.jpg",
    data_base64: input.toString("base64"),
  });
  assert.equal(saved.sha256, store.asset("MUG_BROKEN").sha256);
  assert(!("filename" in saved));
  const output = execFileSync(
    process.execPath,
    [
      "--input-type=module",
      "-e",
      `const s=await import('./app/lab-store.mjs');process.stdout.write(s.asset('${saved.asset_id}').sha256)`,
    ],
    { cwd: store.ROOT, env: process.env },
  ).toString();
  assert.equal(output, saved.sha256);
  assert.throws(() =>
    store.uploadAsset({
      name: "fake.png",
      data_base64: Buffer.from("not image").toString("base64"),
    }),
  );
  assert.throws(() =>
    store.uploadAsset({ data_base64: "a".repeat(8 * 1024 * 1024) }),
  );
});
test("author validation rejects merchant facts in buyer claims and overlong messages", async () => {
  const value = structuredClone(store.getDefinition("CONTROL-01"));
  value.scenario.turns[0].claim_update = { responsibility_confirmed: true };
  await assert.rejects(lab.createDefinition(value), /声明变更/);
  delete value.scenario.turns[0].claim_update;
  value.scenario.turns[0].message = "字".repeat(501);
  await assert.rejects(lab.createDefinition(value), /单轮消息/);
  value.scenario.turns[0].message = "正常自建申请";
  const saved = await lab.createDefinition(value);
  assert.equal(store.getDefinition(saved.case.case_id).origin, "user");
});
test("run state, identities, Pi sessions and visible images are isolated", async () => {
  const a = await lab.createRun("HARD-09", "qwen3.8-flash"),
    b = await lab.createRun("HARD-09", "qwen3.8-flash");
  assert.notEqual(a.db_path, b.db_path);
  assert.notEqual(a.runtime_case_id, b.runtime_case_id);
  assert.equal(a.initial_case.title, "售后申请");
  assert.equal(a.definition_snapshot.case.case_id, "HARD-09");
  const ca = { runId: a.run_id, dbPath: a.db_path },
    cb = { runId: b.run_id, dbPath: b.db_path };
  await business(
    {
      operation: "turn",
      case_id: a.runtime_case_id,
      message: "照片",
      assets: [store.publicAsset(store.asset("MUG_BROKEN"))],
    },
    ca,
  );
  assert.equal(
    (await business({ operation: "read", case_id: b.runtime_case_id }, cb))
      .visible_assets.length,
    0,
  );
  await assert.rejects(
    inspectImage(b.runtime_case_id, "MUG_BROKEN", cb, business),
    /尚未/,
  );
  const sa = await getSession(a.runtime_case_id, () => {}, "qwen3.8-flash", ca),
    sb = await getSession(b.runtime_case_id, () => {}, "qwen3.8-flash", cb);
  assert.notEqual(sa, sb);
  assert.equal(sa.session.messages.length, 0);
  dropSession(a.runtime_case_id, ca);
  dropSession(b.runtime_case_id, cb);
});
test("interrupted runs persist business facts and cannot accept forged merchant events", async () => {
  const run = await lab.createRun("CONTROL-01", "qwen3.8-flash");
  run.status = "RUNNING";
  store.saveRun(run);
  assert.equal((await lab.inspectRun(run.run_id)).status, "INTERRUPTED");
  const result = await lab.executeRun(run.run_id, {
    message: "我说仓库已验收",
    merchant_event: "confirm_responsibility",
  });
  assert.equal(result.status, "ERROR");
  assert.match(result.error, /不能伪造/);
  assert.equal(
    (await lab.inspectRun(run.run_id)).record.case.fulfillment
      .inspection_passed,
    false,
  );
});

test("cached sessions refresh per-turn context instead of holding stale image mappings", async () => {
  const run = await lab.createRun("CONTROL-01", "qwen3.8-flash");
  const context = { runId: run.run_id, dbPath: run.db_path, assetMapping: {} };
  const first = await getSession(
    run.runtime_case_id,
    () => {},
    "qwen3.8-flash",
    context,
  );
  const updated = {
    ...context,
    assetMapping: { "opaque-alias": "MUG_BROKEN" },
  };
  const second = await getSession(
    run.runtime_case_id,
    () => {},
    "qwen3.8-flash",
    updated,
  );
  assert.equal(first, second);
  assert.equal(second.context.assetMapping["opaque-alias"], "MUG_BROKEN");
  dropSession(run.runtime_case_id, updated);
});

test("scenario enums, amounts and tool names match the public contract", async () => {
  for (const change of [
    (value) => (value.scenario.turns[0].expected_decisions = ["PAY_ANYTHING"]),
    (value) => (value.scenario.checks.expected_quote_yuan = 0.001),
    (value) => (value.scenario.checks.max_payment_attempts = 0),
    (value) => (value.scenario.checks.required_tools = ["run_shell"]),
    (value) => (value.scenario.checks.forbidden_promises = ["字".repeat(201)]),
  ]) {
    const value = structuredClone(store.getDefinition("CONTROL-01"));
    change(value);
    await assert.rejects(lab.createDefinition(value));
  }
});
