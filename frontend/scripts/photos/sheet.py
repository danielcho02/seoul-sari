# 동마다 후보 작은 사진을 번호 붙인 한 장으로 모은다(눈으로 고르기용).
# 결과: <out>/sheets/<adm_cd10>.jpg
# usage: python -I scripts/photos/sheet.py <out> [adm_cd10 ...]
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

CELL = (480, 300)
COLS = 4
HEAD = 44


# 작업 폴더는 저장소 밖이어야 한다(내려받은 원본을 실수로 커밋하지 않게).
# scripts/photos → frontend → 저장소.
REPO = Path(__file__).resolve().parents[3]


def outside_repo(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise SystemExit(f"작업 폴더가 저장소 안입니다: {resolved}")
    return resolved


def font(size):
    for path in ("C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/malgun.ttf"):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def sheet(out: Path, adm: str) -> None:
    record = json.loads((out / "candidates" / f"{adm}.json").read_text(encoding="utf-8"))
    thumbs = sorted((out / "thumbs" / adm).glob("*.*"), key=lambda p: int(p.stem))
    rows = max(1, -(-len(thumbs) // COLS))
    canvas = Image.new("RGB", (CELL[0] * COLS, HEAD + CELL[1] * rows), "white")
    draw = ImageDraw.Draw(canvas)
    draw.text(
        (12, 8),
        f"{adm} {record['name']}  후보 {len(record['candidates'])}장",
        fill="black",
        font=font(24),
    )
    label = font(28)
    for i, path in enumerate(thumbs):
        x, y = CELL[0] * (i % COLS), HEAD + CELL[1] * (i // COLS)
        try:
            with Image.open(path) as im:
                tile = ImageOps.contain(
                    ImageOps.exif_transpose(im).convert("RGB"), (CELL[0] - 8, CELL[1] - 8)
                )
            canvas.paste(tile, (x + 4, y + 4))
        except OSError as err:
            draw.text((x + 12, y + 40), f"열 수 없음: {err}", fill="red", font=font(16))
        draw.rectangle((x + 4, y + 4, x + 52, y + 44), fill="black")
        draw.text((x + 12, y + 6), path.stem, fill="white", font=label)
    dest = out / "sheets" / f"{adm}.jpg"
    dest.parent.mkdir(exist_ok=True)
    canvas.save(dest, quality=82)
    print(dest)


def main() -> None:
    # Windows 콘솔(cp949)은 일부 글자를 못 써서 멈춘다.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    out = outside_repo(Path(sys.argv[1]))
    adms = sys.argv[2:] or sorted(p.name for p in (out / "thumbs").iterdir())
    for adm in adms:
        if not re.fullmatch(r"\d{10}", adm):
            raise SystemExit(f"행정동 코드가 아님: {adm}")
        sheet(out, adm)


if __name__ == "__main__":
    main()
