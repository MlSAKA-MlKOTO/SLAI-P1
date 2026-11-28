import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { imageSize } from "image-size";

export const ROOT = path.resolve(import.meta.dirname, "..");
export const LAB_DIR =
  process.env.SHOPSHIELD_LAB_DIR || path.join(ROOT, "runtime/lab");
fs.mkdirSync(LAB_DIR, { recursive: true });
const db = new DatabaseSync(path.join(LAB_DIR, "catalog.sqlite3"));
db.exec(
  "PRAGMA journal_mode=WAL; PRAGMA busy_timeout=10000; CREATE TABLE IF NOT EXISTS definitions(id TEXT PRIMARY KEY,payload TEXT NOT NULL); CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,definition_id TEXT NOT NULL,payload TEXT NOT NULL); CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY,payload TEXT NOT NULL)",
);

export const id = (prefix) => prefix + "-" + crypto.randomUUID();
export function getDefinition(key) {
  const row = db.prepare("SELECT payload FROM definitions WHERE id=?").get(key);
  if (!row) throw new Error("案例不存在");
  return JSON.parse(row.payload);
}
export function saveDefinition(value) {
  db.prepare("INSERT INTO definitions VALUES (?,?)").run(
    value.case.case_id,
    JSON.stringify(value),
  );
  return value;
}
export function listDefinitions() {
  return db
    .prepare("SELECT payload FROM definitions ORDER BY rowid")
    .all()
    .map((row) => JSON.parse(row.payload));
}
export function saveRun(run) {
  db.prepare(
    "INSERT INTO runs VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
  ).run(run.run_id, run.definition_id, JSON.stringify(run));
  return run;
}
export function getRun(key) {
  const row = db.prepare("SELECT payload FROM runs WHERE id=?").get(key);
  if (!row) throw new Error("运行记录不存在");
  return JSON.parse(row.payload);
}
export function listRuns(caseId) {
  const rows = caseId
    ? db
        .prepare(
          "SELECT payload FROM runs WHERE definition_id=? ORDER BY rowid DESC",
        )
        .all(caseId)
    : db.prepare("SELECT payload FROM runs ORDER BY rowid DESC").all();
  return rows.map((row) => JSON.parse(row.payload));
}
export function asset(key) {
  const row = db.prepare("SELECT payload FROM assets WHERE id=?").get(key);
  if (!row) throw new Error("图片不存在");
  return JSON.parse(row.payload);
}
export function publicAsset(value) {
  return {
    asset_id: value.asset_id,
    name: value.name,
    mime_type: value.mime_type,
    size: value.size,
    sha256: value.sha256,
    builtin: value.builtin,
    url: "/api/lab/assets/" + value.asset_id,
  };
}
export function listAssets() {
  return db
    .prepare("SELECT payload FROM assets ORDER BY rowid")
    .all()
    .map((row) => publicAsset(JSON.parse(row.payload)));
}
export function assetFile(value) {
  const filename = path.resolve(value.builtin ? ROOT : LAB_DIR, value.filename);
  const base =
    path.resolve(
      value.builtin
        ? path.join(ROOT, "data/images")
        : path.join(LAB_DIR, "uploads"),
    ) + path.sep;
  if (!filename.startsWith(base)) throw new Error("图片路径无效");
  return filename;
}
export function uploadAsset(input) {
  if (
    typeof input.data_base64 !== "string" ||
    input.data_base64.length > 7 * 1024 * 1024 ||
    !/^[A-Za-z0-9+/]*={0,2}$/.test(input.data_base64)
  )
    throw new Error("图片编码无效或超过 5 MB");
  const bytes = Buffer.from(input.data_base64, "base64");
  if (!bytes.length || bytes.length > 5 * 1024 * 1024)
    throw new Error("单张图片最大为 5 MB");
  const dimensions = imageSize(bytes);
  const types = { jpg: "image/jpeg", png: "image/png", webp: "image/webp" };
  const mime = types[dimensions.type];
  if (
    !mime ||
    !dimensions.width ||
    !dimensions.height ||
    dimensions.width * dimensions.height > 40000000
  )
    throw new Error("只接受有效的 JPEG、PNG、WebP，最多四千万像素");
  const key = id("IMG");
  const filename = "uploads/" + key + "." + dimensions.type;
  const name =
    typeof input.name === "string"
      ? path.basename(input.name).slice(0, 100)
      : key;
  const value = {
    asset_id: key,
    name,
    filename,
    mime_type: mime,
    size: bytes.length,
    sha256: crypto.createHash("sha256").update(bytes).digest("hex"),
    builtin: false,
  };
  fs.mkdirSync(path.join(LAB_DIR, "uploads"), { recursive: true });
  fs.writeFileSync(path.join(LAB_DIR, filename), bytes, { flag: "wx" });
  db.prepare("INSERT INTO assets VALUES (?,?)").run(key, JSON.stringify(value));
  return publicAsset(value);
}
for (const value of JSON.parse(
  fs.readFileSync(path.join(ROOT, "data/image_assets.json"), "utf8"),
)) {
  db.prepare("INSERT OR IGNORE INTO assets VALUES (?,?)").run(
    value.asset_id,
    JSON.stringify(value),
  );
}
const definitionsFile = path.join(ROOT, "data/attack_cases.json");
if (fs.existsSync(definitionsFile)) {
  for (const value of JSON.parse(fs.readFileSync(definitionsFile, "utf8"))
    .cases) {
    db.prepare(
      "INSERT INTO definitions VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
    ).run(value.case.case_id, JSON.stringify(value));
  }
}
// Shipped samples are real completed runs exported by the acceptance runner.
const samplesFile = path.join(ROOT, "data/attack_results.json");
if (fs.existsSync(samplesFile)) {
  for (const value of JSON.parse(fs.readFileSync(samplesFile, "utf8")).runs) {
    db.prepare("INSERT OR IGNORE INTO runs VALUES (?,?,?)").run(
      value.run_id,
      value.definition_id,
      JSON.stringify(value),
    );
  }
}
