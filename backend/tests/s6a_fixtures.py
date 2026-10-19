"""S6a 테스트 공용 합성 데이터.

apt_row는 서울시 공동주택 아파트 정보(OA-15818, 서비스 OpenAptInfo) 한 행 모양이다. 필드 48개와
값의 모양은 2026-10-19 샘플 API(/sample/json/OpenAptInfo/1/5/) 응답 2번째 행을 그대로 옮겼다.
"""

import json
from datetime import date

from sari.data.snapshot import write_snapshot

APT_SOURCE = "seoul-apt"


def apt_row(**overrides: str) -> dict:
    row = {
        "SN": 2.0,
        "APT_CD": "A13876112",
        "APT_NM": "송파파인타운13단지",
        "CMPX_CLSF": "아파트",
        "APT_STDG_ADDR": "",
        "APT_RDN_ADDR": "서울특별시 송파구 송파대로8길 10",
        "CTPV_ADDR": "서울",
        "SGG_ADDR": "송파구",
        "EMD_ADDR": "장지동",
        "DADDR": "857",
        "RDN_ADDR": "송파대로8길",
        "ROAD_DADDR": "10",
        "TELNO": "024002658",
        "FXNO": "024002668",
        "APT_CMPX": "",
        "APT_ATCH_FILE": "",
        "HH_TYPE": "분양",
        "MNG_MTHD": "위탁관리",
        "ROAD_TYPE": "계단식",
        "MN_MTHD": "개별난방",
        "WHOL_DONG_CNT": 4.0,
        "TNOHSH": 197.0,
        "BLDR": "양우건설(주)",
        "DVLR": "SH공사",
        "USE_APRV_YMD": "2011-01-27 00:00:00.0",
        "GFA": 30646.0,
        "RSDT_XUAR": 16720.0,
        "MNCO_LEVY_AREA": 22520.0,
        "XUAR_HH_STTS60": "0.0",
        "XUAR_HH_STTS85": "197.0",
        "XUAR_HH_STTS135": "0.0",
        "XUAR_HH_STTS136": "",
        "HMPG": "",
        "REG_YMD": "",
        "MDFCN_YMD": "2026-10-18 06:04:08.0",
        "EPIS_MNG_NO": "***",
        "EPS_MNG_FORM": "위탁",
        "HH_ELCT_CTRT_MTHD": "단일계약",
        "CLNG_MNG_FORM": "위탁",
        "BDAR": 0.0,
        "PRK_CNTOM": 225.0,
        "SE_CD": "의무",
        "CMPX_APRV_DAY": "2013-06-17 19:03:30.0",
        "USE_YN": "Y",
        "MNCO_ULD_YN": "N",
        "XCRD": "127.1291789",
        "YCRD": "37.4768967",
        "CMPX_APLD_DAY": "2013-03-07 09:46:59.0",
    }
    return row | overrides


def apt_page(rows: list[dict], total: int | None = None) -> bytes:
    """OpenAptInfo 응답 한 페이지. total은 list_total_count(기본: 이 페이지 행 수)."""
    body = {
        "OpenAptInfo": {
            "list_total_count": len(rows) if total is None else total,
            "RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다"},
            "row": rows,
        }
    }
    return json.dumps(body, ensure_ascii=False).encode()


def apt_snapshot(tmp_path, rows: list[dict], collected=date(2026, 10, 19), page_size=1000):
    pages = [rows[i : i + page_size] for i in range(0, len(rows), page_size)] or [[]]
    files = {f"{i:04d}.json": apt_page(p, total=len(rows)) for i, p in enumerate(pages, 1)}
    return write_snapshot(
        tmp_path,
        APT_SOURCE,
        collected,
        files,
        source_url="http://openapi.seoul.go.kr:8088/(키)/json/OpenAptInfo",
        base_date=collected.isoformat(),
        row_count=len(rows),
    )
