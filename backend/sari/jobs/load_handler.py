"""적재 Lambda(VPC 안): S3 manifest 생성 이벤트 → /tmp에 스냅샷 → 출처별 적재기 (docs/plan.md 3장).

- 키는 `raw/<출처>/<YYYY-MM-DD>/manifest.json`만, 버킷은 `SARI_DATA_BUCKET`만 받는다.
  나머지는 ValueError다.
- manifest를 먼저 받고, 거기 적힌 파일만 같은 폴더에서 받는다. 그래서 데이터 파일을 먼저,
  manifest를 마지막에 올린다(docs/deploy.md). 순서를 어기면 빠진 파일 때문에 실패한다.
- 적재기 오류(LoadHeldError·RentLoadError 등)는 잡지 않는다. 호출이 실패해야 DLQ·알람이 동작한다.
- 지하철 그래프 원천은 DB에 넣지 않으므로(로컬 sari.commute.build) 받지 않고 건너뛴다.
- 사용자 데이터는 다루지 않는다. 로그에는 출처·수집일·파일 수·바이트·행 수만 남긴다.
"""

import hashlib
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import unquote_plus

import boto3
import psycopg

from sari import scores
from sari.commute import build
from sari.commute.build import SOURCES as _GRAPH_SOURCES
from sari.commute.graph import load_graph
from sari.commute.national_snapshot import SOURCE as NATIONAL_TIMETABLE_SOURCE
from sari.commute.snapshot import GRAPH, WALK
from sari.data import (
    adm_dong,
    amenity,
    building_release,
    kikmix,
    rent,
    rent_model_release,
    rone,
    safety,
)
from sari.data.rent_source import RAW_BACKFILL_RE
from sari.data.snapshot import (
    FILE_RE,
    MANIFEST,
    SOURCE_RE,
    read_manifest,
    read_snapshot,
    s3_file_name,
)
from sari.db.env import database_url

logger = logging.getLogger(__name__)

# 출처 규칙은 스냅샷을 쓸 때와 같다. 숫자는 [0-9]로 써서 유니코드 숫자를 막는다.
_KEY = re.compile(
    rf"raw/({SOURCE_RE.pattern})/([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})/{re.escape(MANIFEST)}"
)

LOADERS: dict[str, Callable[[psycopg.Connection, Path], object]] = {
    adm_dong.SOURCE: adm_dong.load_adm_dong,
    kikmix.SOURCE: kikmix.load_beop_map,
    rent.SOURCE: rent.load_rent,
    amenity.SBIZ_SOURCE: amenity.load_amenity,
    amenity.BUS_FILE_SOURCE: amenity.load_bus_stops,
    amenity.HIRA_HOSPITAL_SOURCE: amenity.load_hira,
    amenity.HIRA_PHARMACY_SOURCE: amenity.load_hira,
    **dict.fromkeys(rone.TABLES, rone.load_rates),
}
GRAPH_SOURCES = frozenset((*_GRAPH_SOURCES, NATIONAL_TIMETABLE_SOURCE))


class S3Client(Protocol):
    def download_file(self, Bucket: str, Key: str, Filename: str) -> None: ...


def parse_key(key: str) -> tuple[str, str]:
    """(출처, 수집일). 경로 조작(.., 절대 경로, 하위 폴더)은 정규식 전체 일치에서 걸린다."""
    match = _KEY.fullmatch(key)
    if not match:
        raise ValueError(f"raw/<출처>/<YYYY-MM-DD>/manifest.json 형식의 키가 아니다: {key!r}")
    source, collected = match.groups()
    try:
        date.fromisoformat(collected)
    except ValueError as e:
        raise ValueError(f"수집일이 날짜가 아닌 키: {key!r}") from e
    return source, collected


def _connect() -> psycopg.Connection:
    # Lambda에서는 PG* 환경변수(sari_loader, statement_timeout)를 쓴다. 로컬은 DATABASE_URL.
    return psycopg.connect(database_url())


def verify_rent_contracts(month: str) -> dict[str, Any]:
    """계약월별 실제 DB 데이터와 적재 기록을 읽기 전용으로 검증한다."""
    with _connect() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")

            actual = conn.execute(rent._MONTH_CHECKSUM, (month,)).fetchone()

            if actual is None:
                raise RuntimeError("계약월 체크섬 조회 실패")

            row_count, checksum = actual

            recorded = conn.execute(
                """
                SELECT row_count, checksum, snapshot
                FROM load_unit
                WHERE source = %s AND unit = %s
                """,
                (rent.SOURCE, month),
            ).fetchone()

            digest = hashlib.sha256()

            for (row,) in conn.execute(
                """
                SELECT row_to_json(r)::text
                FROM rent_contract r
                WHERE contract_month = %s
                ORDER BY natural_key
                """,
                (month,),
            ):
                digest.update(row.encode("utf-8") + b"\n")

            recorded_count = recorded[0] if recorded else None
            recorded_checksum = recorded[1] if recorded else None
            snapshot = recorded[2] if recorded else None

            matches = (
                recorded is not None
                and row_count == recorded_count
                and checksum == recorded_checksum
            )

            if recorded is None:
                status = "missing_load_unit"
            elif not matches:
                status = "mismatch"
            else:
                status = "verified"

            return {
                "status": status,
                "month": month,
                "row_count": row_count,
                "checksum": checksum,
                "content_sha256": digest.hexdigest(),
                "recorded_row_count": recorded_count,
                "recorded_checksum": recorded_checksum,
                "snapshot": snapshot,
                "matches_load_unit": matches,
            }


def refresh_rent_statistics(as_of: date) -> dict[str, Any]:
    """기존 통계 정책에 따라 rent_stats를 다시 생성한다."""
    with _connect() as conn:
        with conn.transaction():
            result = rent.refresh_rent_stats(conn, as_of)
            summary = asdict(result)
            summary["period_start"] = result.period_start.isoformat()
            summary["period_end"] = result.period_end.isoformat()

        return {
            "status": "refreshed",
            "as_of": as_of.isoformat(),
            **summary,
        }


def refresh_dong_scores() -> dict[str, Any]:
    """배포된 통근 데이터에 맞춰 대표점과 접근성 점수를 갱신한다."""
    derived = Path(__file__).resolve().parents[2] / "data" / "derived"
    graph_path = derived / GRAPH
    walk_path = derived / WALK

    graph = load_graph(graph_path)
    graph_hash = build.file_sha256(graph_path)

    walk = json.loads(walk_path.read_text(encoding="utf-8"))
    expected_points = {code: (row["lat"], row["lng"]) for code, row in walk["dongs"].items()}

    build.load_dong_walk(
        walk_path,
        graph_sha256=graph_hash,
        rep_points=expected_points,
    )

    stations = [
        scores.StationPoint(station.id, line, station.lng, station.lat)
        for station in graph.stations.values()
        for line in station.lines
    ]

    with _connect() as conn:
        with conn.transaction():
            safety.lock_publication(conn)
            current_points = build.rep_points(conn)

            if current_points.keys() != expected_points.keys():
                raise ValueError("행정동 목록이 통근 데이터와 다르다")

            moved = sorted(
                code
                for code, (lat, lng) in current_points.items()
                if abs(lat - expected_points[code][0]) > build.REP_POINT_TOLERANCE_DEG
                or abs(lng - expected_points[code][1]) > build.REP_POINT_TOLERANCE_DEG
            )

            if moved:
                if os.environ.get("SARI_ALLOW_REP_POINT_CHANGES") != "true":
                    raise ValueError("대표점 이동은 분리된 배포 검증 환경에서만 활성화한다")
                proposals = scores.propose_rep_points(conn, moved)

                if {p.adm_cd10 for p in proposals} != set(moved):
                    raise ValueError("대표점 제안이 일부 누락됐다")

                for proposal in proposals:
                    scores.apply_rep_point(conn, proposal)

            build.load_dong_walk(
                walk_path,
                graph_sha256=graph_hash,
                rep_points=build.rep_points(conn),
            )

            if moved:
                # 한 동의 개소 수가 달라져도 서울 전체의 백분위가 달라질 수 있다.
                conn.execute("DELETE FROM dong_safety_score")

            report = scores.compute_dong_scores(conn, stations, graph_hash)

        return {
            "status": "refreshed",
            "moved_dongs": moved,
            "graph_sha256": graph_hash,
            "walk_sha256": build.file_sha256(walk_path),
            **asdict(report),
        }


def publish_rone_rates(source: str) -> dict[str, Any]:
    """배포 설정에서 승인한 R-ONE 후보를 운영에 반영한다."""
    approved = os.environ.get(
        "SARI_APPROVED_RONE_SOURCE",
        "",
    )

    if source not in rone.TABLES or source != approved:
        raise ValueError("운영 반영이 승인되지 않은 R-ONE 원천")

    with _connect() as conn:
        count = rone.publish_rates(conn, source)

    return {
        "status": "published",
        "source": source,
        "published": count,
    }


def load_building_release(
    collected: date,
    expected_sha256: str,
    *,
    allow_dong_score_tolerance: bool = False,
) -> dict[str, Any]:
    """승인된 건물 가공 스냅샷을 기존 적재 Lambda로 반영한다."""
    bucket = os.environ.get("SARI_DATA_BUCKET", "")

    if not bucket:
        raise ValueError("SARI_DATA_BUCKET이 설정되지 않았다")

    source = building_release.SOURCE
    day = collected.isoformat()
    prefix = f"derived/{source}/{day}"

    s3 = cast(S3Client, boto3.client("s3"))

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp, prefix)

        _download(
            s3,
            bucket,
            prefix,
            folder,
            source,
            day,
            expected_manifest_sha256=expected_sha256,
        )

        graph_path, _ = build.commute_paths()

        reference = None

        if allow_dong_score_tolerance:
            reference_path = Path(tmp, "dong_score_reference.csv")

            _fetch(
                s3,
                bucket,
                f"{prefix}/dong_score_reference.csv",
                reference_path,
            )

            reference = reference_path.read_bytes()

        with _connect() as conn:
            if reference is None:
                result = building_release.load_release(
                    conn,
                    folder,
                    graph_path,
                )
            else:
                result = building_release.load_release(
                    conn,
                    folder,
                    graph_path,
                    dong_score_reference=reference,
                )

    logger.info("building release loaded: %r", result)
    return result


def load_rent_model_release(
    collected: date,
    expected_sha256: str,
) -> dict[str, Any]:
    """Publish a hash-pinned S7a prediction snapshot."""
    bucket = os.environ.get("SARI_DATA_BUCKET", "")

    if not bucket:
        raise ValueError("SARI_DATA_BUCKET is not configured")

    source = rent_model_release.SOURCE
    day = collected.isoformat()
    prefix = f"derived/{source}/{day}"
    s3 = cast(S3Client, boto3.client("s3"))

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp, prefix)

        _download(
            s3,
            bucket,
            prefix,
            folder,
            source,
            day,
            expected_manifest_sha256=expected_sha256,
        )

        graph_path, _ = build.commute_paths()

        with _connect() as conn:
            return rent_model_release.load_release(
                conn,
                folder,
                build.file_sha256(graph_path),
            )


def _internal_action(event: dict[str, Any]) -> dict[str, Any]:
    """허용된 내부 명령과 정확한 입력 형식만 받는다."""
    action = event.get("action")

    if action == "verify_rent_contracts":
        if set(event) != {"action", "month"}:
            raise ValueError("계약 검증 명령의 입력 필드 오류")

        month = event["month"]

        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ValueError("계약월은 YYYY-MM 형식이어야 한다")

        date.fromisoformat(f"{month}-01")

        return verify_rent_contracts(month)

    if action == "refresh_rent_stats":
        if set(event) != {"action", "as_of"}:
            raise ValueError("통계 갱신 명령의 입력 필드 오류")

        as_of = event["as_of"]

        if not isinstance(as_of, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", as_of):
            raise ValueError("기준일은 YYYY-MM-DD 형식이어야 한다")

        return refresh_rent_statistics(date.fromisoformat(as_of))

    if action == "refresh_dong_scores":
        if set(event) != {"action"}:
            raise ValueError("접근성 점수 갱신 명령의 입력 필드 오류")

        return refresh_dong_scores()

    if action == "publish_rone_rates":
        if set(event) != {"action", "source"}:
            raise ValueError("전환율 운영 반영 명령의 입력 필드 오류")

        source = event["source"]

        if not isinstance(source, str):
            raise ValueError("R-ONE 원천은 문자열이어야 한다")

        return publish_rone_rates(source)

    if action == "inspect_dong_scores":
        if set(event) != {"action"}:
            raise ValueError("행정동 점수 검증 명령의 입력 필드 오류")

        with _connect() as conn:
            return building_release.inspect_dong_scores(conn)

    if action == "load_rent_model_release":
        if set(event) != {"action", "collected", "manifest_sha256"}:
            raise ValueError("Invalid rent model release fields")

        collected = event["collected"]
        digest = event["manifest_sha256"]

        if not isinstance(collected, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
            collected,
        ):
            raise ValueError("Invalid collected date")

        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid manifest SHA-256")

        return load_rent_model_release(
            date.fromisoformat(collected),
            digest,
        )

    if action == "load_building_release":
        required = {"action", "collected", "manifest_sha256"}

        if set(event) not in (
            required,
            required | {"allow_dong_score_tolerance"},
        ):
            raise ValueError("건물 발행본 적재 명령의 입력 필드 오류")

        if (
            "allow_dong_score_tolerance" in event
            and event["allow_dong_score_tolerance"] is not True
        ):
            raise ValueError("동 점수 오차 허용 설정은 true여야 한다")

        collected = event["collected"]
        digest = event["manifest_sha256"]

        if not isinstance(collected, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
            collected,
        ):
            raise ValueError("건물 발행일은 YYYY-MM-DD 형식이어야 한다")

        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("건물 manifest SHA-256 형식 오류")

        if event.get("allow_dong_score_tolerance") is True:
            return load_building_release(
                date.fromisoformat(collected),
                digest,
                allow_dong_score_tolerance=True,
            )

        return load_building_release(
            date.fromisoformat(collected),
            digest,
        )

    raise ValueError("허용되지 않은 내부 명령")


def _fetch(s3: S3Client, bucket: str, key: str, path: Path) -> None:
    try:
        s3.download_file(Bucket=bucket, Key=key, Filename=str(path))
    except Exception as e:  # boto3 ClientError(404·403) 등. 어느 객체인지 붙여 다시 올린다.
        raise RuntimeError(f"s3://{bucket}/{key}를 받지 못했다: {e}") from e


def _download(
    s3: S3Client,
    bucket: str,
    prefix: str,
    folder: Path,
    source: str,
    collected: str,
    *,
    expected_manifest_sha256: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    folder.mkdir(parents=True)
    _fetch(s3, bucket, f"{prefix}/{MANIFEST}", folder / MANIFEST)
    raw_manifest = (folder / MANIFEST).read_bytes()
    if (
        expected_manifest_sha256 is not None
        and hashlib.sha256(raw_manifest).hexdigest() != expected_manifest_sha256
    ):
        raise ValueError("승인한 발행 manifest의 SHA-256과 일치하지 않는다")
    manifest = json.loads(raw_manifest.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"{prefix}/{MANIFEST}이 JSON 객체가 아니다")
    if (manifest.get("source"), manifest.get("collected")) != (source, collected):
        raise ValueError(
            f"manifest의 출처·수집일 {manifest.get('source')!r}·{manifest.get('collected')!r}이"
            f" 키 {prefix}와 다르다"
        )
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError(f"{prefix}/{MANIFEST}에 받을 파일 목록이 없다")
    bad = sorted(n for n in files if not FILE_RE.fullmatch(n) or n == MANIFEST)
    if bad:
        raise ValueError(f"manifest의 파일 이름이 규칙에 맞지 않는다: {bad}")
    layout = manifest.get("s3_file_layout")
    if layout not in (None, "sha256"):
        raise ValueError(f"지원하지 않는 S3 원본 파일 배치: {layout!r}")
    for name, digest in files.items():
        object_name = s3_file_name(name, digest) if layout == "sha256" else name
        _fetch(s3, bucket, f"{prefix}/{object_name}", folder / name)
    return manifest, list(files)


def load_safety_release(
    s3: S3Client,
    bucket: str,
    key: str,
    *,
    approved_manifest_sha256: str,
    connect: Callable[[], psycopg.Connection] | None = None,
    tmp_dir: Path | None = None,
) -> dict[str, Any]:
    """별도로 승인한 manifest에 묶인 두 원천을 함께 적재한다."""

    source, collected = parse_key(key)

    if source != safety.RELEASE_SOURCE:
        raise ValueError("안전시설 승인 스냅샷이 아니다")

    with tempfile.TemporaryDirectory(dir=tmp_dir) as tmp:
        prefix = key.rsplit("/", 1)[0]
        release_folder = Path(tmp, prefix)

        _download(
            s3,
            bucket,
            prefix,
            release_folder,
            source,
            collected,
            expected_manifest_sha256=approved_manifest_sha256,
        )

        manifest, files = read_snapshot(release_folder)

        if set(files) != {
            "approval.json",
            *safety.REFERENCE_FILES.values(),
        }:
            raise ValueError("승인 스냅샷 파일 구성 오류")

        if manifest["row_count"] != 1:
            raise ValueError("승인 스냅샷 행 수 오류")

        approval = json.loads(files["approval.json"])

        if set(approval["sources"]) != set(safety.SOURCES):
            raise ValueError("승인 원천 목록 불일치")

        folders = {}

        for name in safety.SOURCES:
            source_date = approval["sources"][name]["collected"]

            source_key = f"raw/{name}/{source_date}/{MANIFEST}"

            parse_key(source_key)

            source_prefix = source_key.rsplit("/", 1)[0]
            folder = Path(tmp, source_prefix)

            _download(
                s3,
                bucket,
                source_prefix,
                folder,
                name,
                source_date,
            )

            folders[name] = folder

        with (connect or _connect)() as conn:
            result = safety.load_approved_pair(
                conn,
                folders[safety.CCTV_SOURCE],
                folders[safety.BELL_SOURCE],
                approval,
                release=safety.SafetyRelease(
                    date.fromisoformat(collected),
                    key,
                    approved_manifest_sha256,
                ),
                reference_files={name: files[name] for name in safety.REFERENCE_FILES.values()},
            )

    logger.info(
        "안전시설 적재 완료: CCTV=%s, bell=%s, dong=%s",
        result["cctv_count"],
        result["bell_count"],
        result["dong_count"],
    )

    return {
        "status": "loaded",
        "source": source,
        "collected": collected,
        "cctv_count": result["cctv_count"],
        "cctv_checksum": result["cctv_checksum"],
        "bell_count": result["bell_count"],
        "bell_checksum": result["bell_checksum"],
        "dong_count": result["dong_count"],
        "null_dongs": result["null_dongs"],
    }


def load_monthly_rent(
    conn: psycopg.Connection,
    folder: Path,
) -> dict[str, Any]:
    """월간 계약 갱신과 시세 통계 재계산을 원자적으로 수행한다."""
    manifest = read_manifest(folder)

    if manifest.get("collection_mode") != "monthly_refresh":
        raise ValueError("월간 갱신 스냅샷이 아니다")

    if not RAW_BACKFILL_RE.fullmatch(manifest["source"]):
        raise ValueError("월간 갱신 스냅샷의 출처가 올바르지 않다")

    as_of = date.fromisoformat(manifest["collected"])

    with conn.transaction():
        contracts = rent.stage_rent_contracts(conn, folder)
        stats = rent.refresh_rent_stats(conn, as_of, preserve_current_period=True)

    return {
        "contracts": asdict(contracts),
        "stats": asdict(stats),
    }


def load_rone_rates(
    conn: psycopg.Connection,
    folder: Path,
) -> dict[str, Any]:
    """후보 전환율을 적재하고 승인된 원천만 운영에 반영한다."""
    manifest = read_manifest(folder)
    source = manifest["source"]

    approved = os.environ.get(
        "SARI_APPROVED_RONE_SOURCE",
        "",
    )

    if approved and approved not in rone.TABLES:
        raise ValueError("승인된 R-ONE 원천 설정이 잘못됐다")

    with conn.transaction():
        staged = rone.load_rates(conn, folder)

        published = 0

        if source == approved:
            published = rone.publish_rates(conn, source)

    return {
        "staged": staged,
        "published": published,
        "approved": source == approved,
    }


def load_object(
    s3: S3Client,
    bucket: str,
    key: str,
    *,
    connect: Callable[[], psycopg.Connection] | None = None,
    tmp_dir: Path | None = None,
) -> dict[str, Any]:

    source, collected = parse_key(key)

    if source in safety.SOURCES:
        logger.info(
            "%s %s: 안전시설 원천, 통합 승인 대기",
            source,
            collected,
        )

        return {
            "status": "awaiting_approval",
            "source": source,
            "collected": collected,
        }

    if source == safety.RELEASE_SOURCE:
        approved_digest = os.environ.get("SARI_APPROVED_SAFETY_RELEASE_SHA256", "")
        if not approved_digest:
            logger.info("%s %s: 배포 설정에서 발행 승인 대기", source, collected)
            return {"status": "awaiting_approval", "source": source, "collected": collected}
        if not re.fullmatch(r"[0-9a-f]{64}", approved_digest):
            raise ValueError("SARI_APPROVED_SAFETY_RELEASE_SHA256은 소문자 SHA-256이어야 한다")
        return load_safety_release(
            s3,
            bucket,
            key,
            approved_manifest_sha256=approved_digest,
            connect=connect,
            tmp_dir=tmp_dir,
        )

    if source in GRAPH_SOURCES:
        logger.info("%s %s: 지하철 그래프 원천이라 DB에 넣지 않는다", source, collected)
        return {"status": "skipped", "source": source, "collected": collected}
    loader = LOADERS.get(source)
    # 전월세 백필 원본은 시세 통계 계산 없이 계약만 먼저 적재한다.
    if loader is None and RAW_BACKFILL_RE.fullmatch(source):
        loader = rent.stage_rent_contracts

    if loader is None:
        raise ValueError(f"적재기가 없는 출처: {source!r} (키 {key!r})")
    prefix = key.rsplit("/", 1)[0]
    # /tmp는 따뜻한 실행 환경의 다음 호출로 이어지므로 성공·실패 모두 지운다.
    with tempfile.TemporaryDirectory(dir=tmp_dir) as tmp:
        # 적재기가 경로 끝 세 부분을 load_unit.snapshot에 남기므로 S3와 같은 모양으로 받는다.
        folder = Path(tmp, prefix)
        manifest, names = _download(s3, bucket, prefix, folder, source, collected)
        size = sum((folder / n).stat().st_size for n in names)
        logger.info(
            "%s 받음: 파일 %d개, %d바이트, manifest 행 %s",
            prefix,
            len(names),
            size,
            manifest.get("row_count"),
        )
        with (connect or _connect)() as conn:
            if manifest.get("collection_mode") == "monthly_refresh":
                result = load_monthly_rent(conn, folder)

            elif source in rone.TABLES:
                result = load_rone_rates(conn, folder)

            else:
                result = loader(conn, folder)
    logger.info("%s 적재 끝: %r", prefix, result)
    return {
        "status": "loaded",
        "source": source,
        "collected": collected,
        "files": len(names),
        "bytes": size,
    }


def handler(event: dict[str, Any], context: object) -> list[dict[str, Any]] | dict[str, Any]:
    # 루트 로거 기본 수준(WARNING)이면 INFO가 걸러져 단계별 행 수 로그가 남지 않는다.
    logging.getLogger().setLevel(logging.INFO)

    if "action" in event:
        return _internal_action(event)

    records = event.get("Records") or []
    if not records:
        raise ValueError("S3 이벤트에 Records가 없다")
    # 권한은 계정 범위라 같은 계정의 다른 버킷도 부를 수 있다. 스택의 데이터 버킷만 받는다.
    expected = os.environ.get("SARI_DATA_BUCKET", "")
    if not expected:
        raise ValueError("SARI_DATA_BUCKET이 비어 있어 이벤트 버킷을 확인할 수 없다")
    buckets = {r["s3"]["bucket"]["name"] for r in records}
    if buckets != {expected}:
        raise ValueError(f"데이터 버킷이 아닌 버킷의 이벤트: {sorted(buckets - {expected})}")
    s3 = cast(S3Client, boto3.client("s3"))  # boto3는 타입 정보가 없다
    # S3 알림의 키는 URL 인코딩돼 온다(AWS 문서). 풀지 않으면 인코딩된 정상 키를 거부하므로
    # 먼저 풀고, 푼 키를 parse_key로 검사한다.
    return [
        load_object(s3, r["s3"]["bucket"]["name"], unquote_plus(r["s3"]["object"]["key"]))
        for r in records
    ]
