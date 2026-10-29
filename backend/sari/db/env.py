import os


def database_url() -> str:
    """psycopg.connect에 넘길 DSN. 접속 설정이 하나도 없으면 오류를 낸다.

    빈 DSN을 넘기면 libpq가 PG* 변수나 기본값(로컬 소켓, OS 사용자)으로 조용히 붙는다.
    Lambda는 PG* 변수로 접속하므로(infra/template.yaml) PGHOST가 있으면 빈 DSN을 허용한다.
    """
    url = os.environ.get("DATABASE_URL", "")
    if not url and not os.environ.get("PGHOST"):
        raise RuntimeError("DATABASE_URL(또는 PGHOST) 환경변수가 없거나 비어 있다")
    return url
