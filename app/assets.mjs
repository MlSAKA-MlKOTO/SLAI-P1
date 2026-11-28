import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { imageSize } from "image-size";
export const ROOT = path.resolve(import.meta.dirname, "..");
export const LAB_DIR =
  process.env.SHOPSHIELD_ASSET_DIR ||
  process.env.SHOPSHIELD_LAB_DIR ||
  path.join(ROOT, "runtime/lab");
fs.mkdirSync(LAB_DIR, { recursive: true });
const db = new DatabaseSync(path.join(LAB_DIR, "catalog.sqlite3"));
db.exec(
  "PRAGMA journal_mode=WAL; PRAGMA busy_timeout=10000; CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY,payload TEXT NOT NULL)",
);
export const id = (prefix) => prefix + "-" + crypto.randomUUID();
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
    url: "/api/assets/" + value.asset_id,
  };
}
export function listAssets() {
  return db
    .prepare("SELECT payload FROM assets ORDER BY rowid")
    .all()
    .map((row) => JSON.parse(row.payload))
    .filter((value) => fs.existsSync(assetFile(value)))
    .map(publicAsset);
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

export function caseAssets(caseData) {
  const result = [];
  for (const evidence of caseData.evidence_catalog) {
    try {
      const value = asset(evidence.evidence_id);
      result.push(value);
    } catch (error) {
      if (error.message !== "图片不存在") throw error;
    }
  }
  return result;
}
export async function handleAssets(req, res, url) {
  if (!url.pathname.startsWith("/api/assets")) return false;
  try {
    if (req.method === "GET" && url.pathname === "/api/assets") {
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(listAssets()));
    } else if (req.method === "POST" && url.pathname === "/api/assets") {
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        if (size > 8 * 1024 * 1024) throw Error("图片请求过大");
        chunks.push(chunk);
      }
      const value = uploadAsset(
        JSON.parse(Buffer.concat(chunks).toString("utf8")),
      );
      res.writeHead(201, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(value));
    } else if (
      req.method === "GET" &&
      /^\/api\/assets\/[A-Za-z0-9_-]+$/.test(url.pathname)
    ) {
      const value = asset(url.pathname.split("/").at(-1));
      if (!fs.existsSync(assetFile(value))) throw Error("图片文件不存在");
      res.writeHead(200, {
        "Content-Type": value.mime_type,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
      });
      fs.createReadStream(assetFile(value)).pipe(res);
    } else {
      res.writeHead(404);
      res.end();
    }
  } catch (error) {
    res.writeHead(400, { "Content-Type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ error: error.message }));
  }
  return true;
}
