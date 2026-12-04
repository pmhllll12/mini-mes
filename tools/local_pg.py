"""
Docker 없이 로컬 Postgres 16 띄우기 (pip 패키지 pgserver의 내장 바이너리) - API 테스트·개발용

Docker가 없는 Windows PC(2026-12-02)에서 api/tests를 돌리기 위해 추가. compose와 같은 DB 이름·계정을 만들고
db/schema.sql을 적용한 뒤 DATABASE_URL을 출력한다. 서버는 프로세스가 끝나도 계속 떠 있다 (--stop으로 종료).

사용 (.venv-api 가상환경: pip install -r api/requirements-dev.txt pgserver tzdata):
    .venv-api/Scripts/python.exe tools/local_pg.py            # 시작(이미 떠 있으면 재사용) + 스키마 적용
    .venv-api/Scripts/python.exe tools/local_pg.py --reset    # 데이터 폴더를 지우고 새로 (스키마 변경 시)
    .venv-api/Scripts/python.exe tools/local_pg.py --stop
출력된 DATABASE_URL을 환경변수로 주고 테스트: cd api && DATABASE_URL=... ../.venv-api/Scripts/python.exe -m pytest
데이터 폴더: .pgdata/ (gitignore)
"""
import argparse
import shutil
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT / ".pgdata"
SCHEMA = PROJECT / "db" / "schema.sql"
USER, PASSWORD, DBNAME = "mes_user", "mes_password", "mini_mes"


def ensure_timezone_data() -> bool:
    """pgserver Windows 빌드(0.1.4)에는 share/postgresql/timezone이 없어 'Asia/Seoul'을 모른다
    (api 정밀가공 집계가 timezone('Asia/Seoul', ...)을 써서 테스트 4개 실패). tzdata 패키지의 같은 TZif 파일을 복사.
    반환: 새로 복사했으면 True (이미 떠 있는 서버는 재시작해야 반영)"""
    import pgserver
    import tzdata
    target = Path(pgserver.__file__).parent / "pginstall" / "share" / "postgresql" / "timezone"
    if (target / "Asia" / "Seoul").is_file():
        return False
    src = Path(tzdata.__file__).parent / "zoneinfo"
    shutil.copytree(src, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--stop", action="store_true")
    args = ap.parse_args(argv)

    import pgserver
    import psycopg2

    tz_copied = ensure_timezone_data()
    if args.stop or args.reset or tz_copied:
        if DATA_DIR.exists():
            try:
                pgserver.get_server(DATA_DIR, cleanup_mode="stop").cleanup()
            except Exception as e:  # 이미 꺼져 있으면 무시
                print(f"(종료 중 무시한 오류: {e})", file=sys.stderr)
        if args.stop:
            print("stopped")
            return 0
        if args.reset:
            shutil.rmtree(DATA_DIR, ignore_errors=True)

    srv = pgserver.get_server(DATA_DIR, cleanup_mode=None)
    admin_uri = srv.get_uri()
    conn = psycopg2.connect(admin_uri)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (USER,))
        if not cur.fetchone():
            cur.execute(f"CREATE ROLE {USER} LOGIN PASSWORD %s", (PASSWORD,))
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DBNAME,))
        created = not cur.fetchone()
        if created:
            cur.execute(f"CREATE DATABASE {DBNAME} OWNER {USER}")
    conn.close()

    host_port = admin_uri.split("@", 1)[1].split("/", 1)[0]
    # pgserver의 pgvector(0.6.2)는 trusted 확장이 아니라 일반 사용자(mes_user)가 만들 수 없다 -> 관리자로 먼저 만든다
    # (schema.sql의 CREATE EXTENSION IF NOT EXISTS는 이미 있으면 그냥 넘어감. compose·CI는 mes_user가 superuser라 필요 없음)
    conn = psycopg2.connect(admin_uri.rsplit("/", 1)[0] + f"/{DBNAME}")
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.close()

    url = f"postgresql://{USER}:{PASSWORD}@{host_port}/{DBNAME}"
    # schema.sql은 IF NOT EXISTS·ON CONFLICT라 여러 번 적용해도 된다 (compose와 달리 매번 적용 - 새 테이블 반영)
    conn = psycopg2.connect(url)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(SCHEMA.read_text(encoding="utf-8"))
    conn.close()
    print(f"{'created' if created else 'reused'} {DBNAME}, schema applied")
    print(f"DATABASE_URL={url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
