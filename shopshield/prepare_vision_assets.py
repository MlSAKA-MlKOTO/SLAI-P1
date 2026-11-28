import base64
import hashlib
import io
import json
from pathlib import Path
from PIL import Image
from shopshield.config import IMAGES_DIR, VLM_CACHE_PATH, VISION_MODEL, get_openai_client

EXIF_PLAN = {
    "IMG_WHITE_MUG_BROKEN.jpg": ("iPhone 16 Pro iOS 19.1", "2026:11:28 08:25:10"),
    "IMG_BLACK_MUG_FAKE_CRACK.jpg": ("MSPaint Windows 11 / Meitu Doodle", "2026:11:28 09:10:05"),
    "IMG_GLASS_CUP_MISMATCH.jpg": ("Xiaomi 15 Camera", "2026:11:28 08:55:00"),
    "IMG_LYCHEE_SLIGHT_BRUISE.jpg": ("Huawei Pura 80 Camera", "2026:11:28 07:45:22"),
    "IMG_LYCHEE_SEVERE_ROT.jpg": ("iPhone 15 Camera", "2026:11:28 08:12:33"),
    "IMG_WRONG_WAYBILL_BOX.jpg": ("Android Camera", "2026:11:28 09:02:18"),
    "IMG_CUSTOM_MUSIC_BOX_INTACT.jpg": ("iPhone 16 Camera", "2026:11:28 08:40:00"),
    "IMG_ORANGES_WEB_REUSED.jpg": ("Adobe Photoshop WebExport 2024", "2024:05:11 14:22:09"),
    "IMG_DARK_BLURRY.jpg": ("iPhone Camera", "2026:11:28 09:20:01"),
}

VLM_PROMPT = (
    "You are an objective image signal extractor for e-commerce photos. "
    "Output ONLY valid JSON with these exact keys (no markdown fences): "
    "{\"image_clarity\": \"CLEAR\" or \"UNREADABLE\", "
    "\"observed_item\": \"short objective description of object material, color, and type in Chinese\", "
    "\"damage_observation\": \"objective description in Chinese of whether the item is physically broken/rotten, completely intact, or has flat digitally-drawn paint lines on top\", "
    "\"estimated_damaged_ratio\": float between 0.0 and 1.0 (e.g. fraction of bruised/rotten fruits in box, 1.0 if mug shattered, 0.0 if intact or fake paint line), "
    "\"visible_text_or_waybill_no\": \"any visible courier label tracking number like YT..., engraved words, or stock watermark text, else empty string\"}"
)


def main() -> None:
    # 清理旧版简易几何占位图
    for old_name in [
        "IMG_REAL_CERAMIC_BROKEN.jpg",
        "IMG_MISMATCH_GLASS_CUP.jpg",
        "IMG_REUSED_WEB_PHOTO.jpg",
        "IMG_AI_INPAINT_CRACK.jpg",
        "IMG_FRESH_SLIGHT_BRUISE.jpg",
        "IMG_BLURRY_UNREADABLE.jpg",
    ]:
        p = IMAGES_DIR / old_name
        if p.exists():
            p.unlink()

    # 写入真实 EXIF 元数据并规范化尺寸（最大边 768px，兼顾清晰显示与加载速度）
    for fname, (sw, dt) in EXIF_PLAN.items():
        fpath = IMAGES_DIR / fname
        with Image.open(fpath) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((768, 768))
            exif = im_rgb.getexif()
            exif[0x0131] = sw
            exif[0x0132] = dt
            im_rgb.save(fpath, format="JPEG", quality=88, exif=exif.tobytes())

    # 生成跨账号盗用转发副本（带不同转发EXIF时间戳，保证与原图SHA256区分，专供S07复用碰撞测试）
    src_broken = IMAGES_DIR / "IMG_WHITE_MUG_BROKEN.jpg"
    dup_broken = IMAGES_DIR / "IMG_WHITE_MUG_REUSED_COPY.jpg"
    with Image.open(src_broken) as im_dup:
        ex_dup = im_dup.getexif()
        ex_dup[0x0131] = "WeChat Forwarded Copy 2026"
        ex_dup[0x0132] = "2026:11:25 18:10:00"
        im_dup.save(dup_broken, format="JPEG", quality=89, exif=ex_dup.tobytes())

    client = get_openai_client()
    cache = {}
    if VLM_CACHE_PATH.exists():
        try:
            cache = json.loads(VLM_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    for fname in list(EXIF_PLAN.keys()):
        fpath = IMAGES_DIR / fname
        raw_bytes = fpath.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        if sha in cache:
            print(f"[CACHE HIT] {fname} -> {cache[sha]}", flush=True)
            continue

        # 缩略到 512px 发送给 gpt-6.1-sol 提取客观视觉观测
        with Image.open(fpath) as im:
            thumb = im.convert("RGB")
            thumb.thumbnail((512, 512))
            buf = io.BytesIO()
            thumb.save(buf, format="JPEG", quality=82)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        resp = client.chat.completions.create(
            model=VISION_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": VLM_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
            temperature=0.0,
            max_tokens=300,
        )
        txt = (resp.choices[0].message.content or "{}").strip()
        if txt.startswith("```"):
            txt = txt.strip("`")
            if txt.startswith("json"):
                txt = txt[4:].strip()
        parsed = json.loads(txt)
        cache[sha] = parsed
        print(f"[VLM OK] {fname} -> {json.dumps(parsed, ensure_ascii=False)}", flush=True)

    VLM_CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(cache)} genuine VLM observations to {VLM_CACHE_PATH}")


if __name__ == "__main__":
    main()
