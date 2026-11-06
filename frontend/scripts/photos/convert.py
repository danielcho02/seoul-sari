# 고른 원본을 동 사진으로 바꾼다: 16:10 자르기(가운데 또는 picks의 focus)
#   → 960×600 WebP(품질 80) + 240×150 작은 사진.
# EXIF 방향을 적용한 뒤 메타데이터(EXIF·XMP·ICC)는 남기지 않는다.
# ICC가 있으면 sRGB로 바꾼 다음 버린다. 투명한 부분은 흰 바탕에 얹는다.
# 키우지 않는다: 자른 크기가 960×600보다 작으면 그 동은 건너뛰고 알린다.
# 결과는 저장소가 아니라 <out>/converted/에 둔다. apply.mjs가 판정을 통과한 뒤에만 저장소로 옮긴다.
# <out>/converted/<adm>.json: 원본 파일 이름(title)·원본 sha1(다시 계산)·focus·
#   자른 크기·원본 크기·결과 두 파일의 sha1.
# usage: python -I scripts/photos/convert.py <out> <picks.json>
import hashlib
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


# 작업 폴더는 저장소 밖이어야 한다(내려받은 원본을 실수로 커밋하지 않게).
# scripts/photos → frontend → 저장소.
REPO = Path(__file__).resolve().parents[3]


def outside_repo(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise SystemExit(f"작업 폴더가 저장소 안입니다: {resolved}")
    return resolved


def sha1(path: Path) -> str:
    # 보안용이 아니라 Commons가 알려 주는 파일 sha1과 맞춰 보는 용도다.
    return hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()


def to_srgb(im: Image.Image) -> Image.Image:
    icc = im.info.get("icc_profile")
    if im.mode == "P":
        im = im.convert("RGBA")
    if im.mode in ("RGBA", "LA"):
        flat = Image.new("RGB", im.size, "white")
        flat.paste(im.convert("RGBA"), mask=im.convert("RGBA").getchannel("A"))
        im = flat
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            srgb = ImageCms.createProfile("sRGB")
            im = ImageCms.profileToProfile(im, src, srgb, outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError) as err:
            print(f"  색 프로필을 적용하지 못해 그대로 RGB로 바꿈: {err}")
    return im.convert("RGB")


def crop_box(w: int, h: int, focus: tuple[float, float]) -> tuple[int, int, int, int]:
    cw, ch = (round(h * RATIO), h) if w / h > RATIO else (w, round(w / RATIO))
    fx, fy = focus
    left = min(max(round(fx * w - cw / 2), 0), w - cw)
    top = min(max(round(fy * h - ch / 2), 0), h - ch)
    return left, top, left + cw, top + ch


def convert(
    src: Path, dest_dir: Path, adm: str, focus: tuple[float, float]
) -> tuple[list[int], list[int]] | None:
    with Image.open(src) as opened:
        im = to_srgb(ImageOps.exif_transpose(opened))
    box = crop_box(*im.size, focus)
    if box[2] - box[0] < HERO[0] or box[3] - box[1] < HERO[1]:
        print(f"{adm}: 건너뜀(작음 {box[2] - box[0]}×{box[3] - box[1]})")
        return None
    cropped = im.crop(box)
    # exif·icc_profile을 넘기지 않으면 Pillow는 메타데이터 없이 쓴다.
    cropped.resize(HERO, Image.Resampling.LANCZOS).save(
        dest_dir / f"{adm}.webp", "WEBP", quality=QUALITY, method=6
    )
    cropped.resize(THUMB, Image.Resampling.LANCZOS).save(
        dest_dir / f"{adm}-thumb.webp", "WEBP", quality=QUALITY, method=6
    )
    return [box[2] - box[0], box[3] - box[1]], list(im.size)


def main() -> None:
    # Windows 콘솔(cp949)은 줄표 등 일부 글자를 못 써서 멈춘다.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    out, picks_path = outside_repo(Path(sys.argv[1])), Path(sys.argv[2])
    dest_dir = out / "converted"
    dest_dir.mkdir(exist_ok=True)
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    for adm, pick in picks.items():
        if not re.fullmatch(r"\d{10}", adm):
            raise SystemExit(f"행정동 코드가 아님: {adm}")
        if not pick:
            continue
        # 옛 변환 결과를 먼저 지운다(실패하면 아무것도 남지 않게).
        for old in dest_dir.glob(f"{adm}*"):
            old.unlink()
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
        raw_sha1 = sha1(raws[0])
        if raw_sha1 != record.get("sha1"):
            print(f"{adm}: 원본 파일이 받은 때와 다름(sha1) — fetch 다시")
            continue
        focus = tuple(pick.get("focus") or (0.5, 0.5))
        result = convert(raws[0], dest_dir, adm, focus)
        if result is None:
            continue
        crop, source = result
        info = {
            "title": record["title"],
            "raw_sha1": raw_sha1,
            "focus": focus,
            "crop": crop,
            "source": source,
            "hero_sha1": sha1(dest_dir / f"{adm}.webp"),
            "thumb_sha1": sha1(dest_dir / f"{adm}-thumb.webp"),
        }
        (dest_dir / f"{adm}.json").write_text(json.dumps(info), encoding="utf-8")
        kb = (dest_dir / f"{adm}.webp").stat().st_size // 1024
        print(f"{adm}: {crop[0]}×{crop[1]}에서 자름, {kb}KB")


if __name__ == "__main__":
    main()
