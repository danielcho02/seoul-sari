"""수집 Lambda(VPC 밖) 뼈대: 서울 열린데이터를 불러 S3 raw/<출처>/<수집일>/에 쓰는 자리다.

키(SEOUL_OPEN_API_KEY, 템플릿 NoEcho 파라미터)가 없으면 아무것도 부르지 않고 끝난다.
수집 코드(OA-21276 계약월 페이지 → write_snapshot과 같은 경로, manifest는 마지막에)는 키 발급 뒤
S1b에서 붙인다. 그 전에 키만 넣으면 수집한 것처럼 보이지 않도록 실패한다(오류 알람).
"""

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: object) -> dict[str, str]:
    if not os.environ.get("SEOUL_OPEN_API_KEY"):
        logger.warning("SEOUL_OPEN_API_KEY가 없어 수집하지 않는다(출처 %s)", event.get("source"))
        return {"status": "skipped", "reason": "no_api_key"}
    raise NotImplementedError(
        "서울 열린데이터 수집 코드가 아직 없다(S1b에서 붙인다). 그때까지 키를 비워 둔다."
    )
