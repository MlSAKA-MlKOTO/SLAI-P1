import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
process.env.SHOPSHIELD_LAB_DIR = fs.mkdtempSync(
  path.join(os.tmpdir(), "shopshield-assets-"),
);
const store = await import("../app/assets.mjs");
const { inspectImage } = await import("../app/vision.mjs");
const example = JSON.parse(
  fs.readFileSync(
    new URL("../data/examples/abnormal_image.json", import.meta.url),
    "utf8",
  ),
);
test("existing evidence_id resolves image without adding JSON fields", () => {
  const assets = store.caseAssets(example);
  assert.equal(assets.length, 1);
  assert.equal(assets[0].asset_id, example.evidence_catalog[0].evidence_id);
  const textOnly = structuredClone(example);
  textOnly.evidence_catalog[0].evidence_id = "E-TEXT";
  assert.equal(store.caseAssets(textOnly).length, 0);
});
test("upload accepts a real image and rejects fake type or oversized data", () => {
  const original = store.caseAssets(example)[0],
    bytes = fs.readFileSync(store.assetFile(original));
  const saved = store.uploadAsset({
    name: "凭证.jpg",
    data_base64: bytes.toString("base64"),
  });
  assert.equal(saved.sha256, original.sha256);
  assert.equal(saved.url, "/api/assets/" + saved.asset_id);
  assert(!("filename" in saved));
  assert.throws(() =>
    store.uploadAsset({
      data_base64: Buffer.from("not image").toString("base64"),
    }),
  );
  assert.throws(() =>
    store.uploadAsset({ data_base64: "a".repeat(8 * 1024 * 1024) }),
  );
});
test("vision rejects files not attached through the current case", async () => {
  await assert.rejects(
    inspectImage("C", "unseen", {}, async () => ({
      case: { fulfillment: { ownership_verified: true } },
      visible_assets: [],
    })),
    /尚未/,
  );
});
