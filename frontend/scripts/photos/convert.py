# 고른 원본을 동 사진으로 바꾼다: 16:10 자르기(가운데 또는 picks의 focus)
#   → 960×600 WebP(품질 80) + 240×150 작은 사진.
# EXIF 방향을 적용한 뒤 메타데이터(EXIF·XMP·ICC)는 남기지 않는다.
# ICC가 있으면 sRGB로 바꾼 다음 버린다.
# 키우지 않는다: 자른 크기가 960×600보다 작으면 그 동은 건너뛰고 알린다.
# usage: python -I scripts/photos/convert.py <out> <picks.json> <frontend/public/media/dong>
import io
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

HERO = (960, 600)
THUMB = (240, 150)
RATIO = HERO[0] / HERO[1]
QUALITY = 80


def to_srgb(im: Image.Image) -> Image.Image:
    icc = im.info.get("icc_profile")
    if icc:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        im = ImageCms.profileToProfile(im, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
    return im.convert("RGB")


def crop_box(w: int, h: int, focus: tuple[float, float]) -> tuple[int, int, int, int]:
    cw, ch = (round(h * RATIO), h) if w / h > RATIO else (w, round(w / RATIO))
    fx, fy = focus
    left = min(max(round(fx * w - cw / 2), 0), w - cw)
    top = min(max(round(fy * h - ch / 2), 0), h - ch)
    return left, top, left + cw, top + ch


def convert(src: Path, dest_dir: Path, adm: str, focus: tuple[float, float]) -> str:
    with Image.open(src) as opened:
        im = to_srgb(ImageOps.exif_transpose(opened))
    box = crop_box(*im.size, focus)
    if box[2] - box[0] < HERO[0] or box[3] - box[1] < HERO[1]:
        return f"건너뜀(작음 {box[2] - box[0]}×{box[3] - box[1]})"
    cropped = im.crop(box)
    hero = cropped.resize(HERO, Image.Resampling.LANCZOS)
    thumb = cropped.resize(THUMB, Image.Resampling.LANCZOS)
    # exif·icc_profile을 넘기지 않으면 Pillow는 메타데이터 없이 쓴다.
    hero.save(dest_dir / f"{adm}.webp", "WEBP", quality=QUALITY, method=6)
    thumb.save(dest_dir / f"{adm}-thumb.webp", "WEBP", quality=QUALITY, method=6)
    return f"{(dest_dir / f'{adm}.webp').stat().st_size // 1024}KB"


def main() -> None:
    # Windows 콘솔(cp949)은 줄표 등 일부 글자를 못 써서 멈춘다.
    sys.stdout.reconfigure(encoding="utf-8")
    out, picks_path, dest_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    dest_dir.mkdir(parents=True, exist_ok=True)
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    for adm, pick in picks.items():
        if not re.fullmatch(r"\d{10}", adm):
            raise SystemExit(f"행정동 코드가 아님: {adm}")
        if not pick:
            continue
        # 원본 기록(fetch.mjs가 남김)의 파일이 지금 고른 파일과 같을 때만 바꾼다.
        record_path = out / "raw" / f"{adm}.json"
        record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {}
        if record.get("title") != pick["title"]:
            print(f"{adm}: 원본 기록이 고른 파일과 다름({record.get('title')}) — fetch 먼저")
            continue
        raws = [p for p in (out / "raw").glob(f"{adm}.*") if p.suffix != ".json"]
        if len(raws) != 1:
            print(f"{adm}: 원본 {len(raws)}개(1개여야 함)")
            continue
        focus = tuple(pick.get("focus") or (0.5, 0.5))
        result = convert(raws[0], dest_dir, adm, focus)
        print(f"{adm}: {result}")
        if result.endswith("KB"):
            done = out / "converted" / f"{adm}.json"
            done.parent.mkdir(exist_ok=True)
            done.write_text(
                json.dumps({"title": record["title"], "sha1": record.get("sha1"), "focus": focus}),
                encoding="utf-8",
            )


if __name__ == "__main__":
    main()
