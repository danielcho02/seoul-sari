"""수집 Lambda(VPC 밖): 외부 API 수집 및 S3 원본 스냅샷 발행."""

import argparse
import json
import logging
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from sari.data import rent_backfill, rone, rone_collect
from sari.data.snapshot import MANIFEST, read_file, read_manifest, s3_file_name

logger = logging.getLogger(__name__)


def _put_immutable(
    s3: Any,
    bucket: str,
    key: str,
    data: bytes,
) -> None:
    """기존 객체를 덮어쓰지 않고 동일한 객체만 재사용한다."""
    try:
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            IfNoneMatch="*",
        )
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise

        response = s3.get_object(Bucket=bucket, Key=key)

        with response["Body"] as body:
            existing = body.read()

        if existing != data:
            raise ValueError(f"같은 경로에 내용이 다른 스냅샷이 존재한다: {key}") from None


def upload_snapshot(
    s3: Any,
    bucket: str,
    folder: Path,
) -> str:
    """검증된 원본을 올리고 manifest를 마지막에 발행한다."""
    manifest = read_manifest(folder)
    prefix = "/".join(folder.parts[-3:])

    if prefix != (f"raw/{manifest['source']}/{manifest['collected']}"):
        raise ValueError("스냅샷 경로와 manifest가 일치하지 않는다")

    if not manifest["files"] or MANIFEST in manifest["files"]:
        raise ValueError("스냅샷에 원본 파일이 없다")

    # 업로드 전에 모든 원본의 SHA-256을 검사한다.
    for name in manifest["files"]:
        read_file(folder, manifest, name)

    for name, digest in sorted(manifest["files"].items()):
        _put_immutable(
            s3,
            bucket,
            f"{prefix}/{s3_file_name(name, digest)}",
            read_file(folder, manifest, name),
        )

    key = f"{prefix}/{MANIFEST}"

    _put_immutable(
        s3,
        bucket,
        key,
        json.dumps({**manifest, "s3_file_layout": "sha256"}, ensure_ascii=False).encode("utf-8"),
    )

    return key


def _month_start(today: date, offset: int) -> date:
    year, month = divmod(
        today.year * 12 + today.month - 1 + offset,
        12,
    )
    return date(year, month + 1, 1)


def handler(
    event: dict[str, Any],
    context: object,
) -> dict[str, Any]:
    logging.getLogger().setLevel(logging.INFO)

    source = event.get("source")

    if source == "seoul-rent":
        if not os.environ.get("SEOUL_OPEN_API_KEY"):
            logger.warning("SEOUL_OPEN_API_KEY가 없어 수집하지 않는다")
            return {"status": "skipped", "reason": "no_api_key"}

    elif source == "rone":
        if not os.environ.get("RONE_API_KEY"):
            logger.warning("RONE_API_KEY가 없어 수집하지 않는다")
            return {"status": "skipped", "reason": "no_api_key"}

        approved = os.environ.get("SARI_APPROVED_RONE_SOURCE", "")

        if not approved:
            return {
                "status": "skipped",
                "reason": "no_approved_source",
            }

        if approved not in rone.TABLES:
            raise ValueError("승인된 R-ONE 원천 설정이 잘못됐다")

    else:
        raise ValueError("지원하지 않는 수집 출처")

    bucket = os.environ.get("SARI_DATA_BUCKET", "")

    if not bucket:
        raise ValueError("SARI_DATA_BUCKET이 설정되지 않았다")

    today = datetime.now(timezone(timedelta(hours=9))).date()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        if source == "seoul-rent":
            folder = rent_backfill.collect_monthly(
                root,
                as_of=today,
            )
        else:
            folder = rone_collect.collect_rates(
                key=os.environ["RONE_API_KEY"],
                source=os.environ["SARI_APPROVED_RONE_SOURCE"],
                start_month=_month_start(today, -27),
                end_month=_month_start(today, -1),
                collected=today,
                root=root,
            )

        manifest = read_manifest(folder)

        key = upload_snapshot(
            boto3.client("s3"),
            bucket,
            folder,
        )

    logger.info(
        "%s 수집 완료: 파일 %d개, 원본 %s행",
        manifest["source"],
        len(manifest["files"]),
        manifest["row_count"],
    )

    return {
        "status": "collected",
        "source": manifest["source"],
        "collected": manifest["collected"],
        "row_count": manifest["row_count"],
        "manifest_key": key,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="로컬 스냅샷을 S3에 발행")
    parser.add_argument("--bucket", required=True)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    print(upload_snapshot(boto3.client("s3"), args.bucket, args.snapshot))


if __name__ == "__main__":
    main()
