"""공식 CSV 파일을 기존 편의시설·버스정류소 스냅샷으로 등록한다."""

import argparse
import csv
import errno
import io
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from sari.data.amenity import (
    BUS_FILE_SOURCE,
    CATEGORIES,
    SBIZ_SOURCE,
    parse_bus_stops,
    parse_sbiz,
)
from sari.data.snapshot import read_snapshot, write_snapshot

SBIZ_URL = "https://www.data.go.kr/data/15083033/fileData.do"
BUS_URL = "https://data.seoul.go.kr/dataList/OA-15067/S/1/datasetView.do"


def decode_csv(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp949")


def count_csv_rows(raw: bytes) -> int:
    reader = csv.reader(io.StringIO(decode_csv(raw)))
    header = next(reader, None)

    if not header:
        raise ValueError("CSV 헤더가 없습니다.")

    return sum(1 for row in reader if any(v.strip() for v in row))


def prepare_one(
    *,
    root: Path,
    path: Path,
    source: str,
    source_url: str,
    base_date: str,
):
    # 기준일은 원본 파일의 실제 기준일을 사용한다.
    base_date = date.fromisoformat(base_date).isoformat()

    raw = path.read_bytes()
    total = count_csv_rows(raw)

    if source == SBIZ_SOURCE:
        rows, dropped = parse_sbiz(raw)
        counts = Counter(row.category for row in rows)

        missing = sorted(set(CATEGORIES) - set(counts))
        if missing:
            raise ValueError(f"상가 데이터에 없는 필수 카테고리: {missing}")

        print("시설별 건수:", dict(sorted(counts.items())))

    elif source == BUS_FILE_SOURCE:
        rows, dropped = parse_bus_stops(raw)

    else:
        raise ValueError(f"지원하지 않는 출처: {source}")

    if not rows:
        raise ValueError(f"{source}: 유효한 시설 데이터가 없습니다.")

    collected = date.today()
    target = root / "raw" / source / collected.isoformat()

    def validate(folder: Path) -> None:
        if not folder.is_dir():
            raise FileExistsError(f"스냅샷 경로가 폴더가 아닙니다: {folder}")

        # 스냅샷의 원본 파일과 SHA-256을 검증한다.
        manifest, saved = read_snapshot(folder)

        # manifest에 없는 추가 파일도 허용하지 않는다.
        actual_files = {entry.name for entry in folder.iterdir()}

        if (
            manifest.get("source") != source
            or manifest.get("source_url") != source_url
            or date.fromisoformat(manifest["base_date"]).isoformat() != base_date
            or manifest.get("collected") != collected.isoformat()
            or manifest.get("row_count") != total
            or set(saved) != {"source.csv"}
            or saved.get("source.csv") != raw
            or actual_files != {"manifest.json", "source.csv"}
        ):
            raise FileExistsError(f"이미 다른 내용의 스냅샷이 존재합니다: {folder}")

    if target.exists():
        validate(target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".snapshot-", dir=target.parent) as staging_root:
            staged = write_snapshot(
                root=Path(staging_root),
                source=source,
                collected=collected,
                files={"source.csv": raw},
                source_url=source_url,
                base_date=base_date,
                row_count=total,
            )
            validate(staged)

            if target.exists():
                validate(target)
            else:
                try:
                    staged.rename(target)
                except OSError as exc:
                    if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                        raise
                    # 다른 실행이 먼저 등록했다면 내용이 같은 경우에만 재사용한다.
                    validate(target)

    print(f"\n[{source}]")
    print("원본 행 수:", total)
    print("파싱된 대상 시설:", len(rows))
    print("파싱 제외 사유:", dropped)
    print("스냅샷 경로:", target)
    print("SHA-256 검증: 통과")

    return target


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--sbiz", type=Path, required=True)
    parser.add_argument("--bus", type=Path, required=True)

    parser.add_argument("--sbiz-base-date", required=True)
    parser.add_argument("--bus-base-date", required=True)

    parser.add_argument("--root", type=Path, default=Path("data"))

    args = parser.parse_args()

    prepare_one(
        root=args.root,
        path=args.sbiz,
        source=SBIZ_SOURCE,
        source_url=SBIZ_URL,
        base_date=args.sbiz_base_date,
    )

    prepare_one(
        root=args.root,
        path=args.bus,
        source=BUS_FILE_SOURCE,
        source_url=BUS_URL,
        base_date=args.bus_base_date,
    )


if __name__ == "__main__":
    main()
