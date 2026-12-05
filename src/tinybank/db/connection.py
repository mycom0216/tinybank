"""DB 연결·스키마 초기화·트랜잭션 헬퍼.

목적: SQLite 연결을 일관된 설정으로 만들고, 스키마를 자동 생성하며,
      "전부 성공 또는 전부 취소"를 보장하는 transaction() 컨텍스트 매니저를 제공한다.
역할: 모든 서비스 모듈이 이 모듈의 connect()/transaction()을 통해서만 DB를 다룬다.
사용처: tinybank.cli, tinybank.service.*, tests/*
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

# schema.sql 은 이 파일과 같은 폴더에 있다.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """SQLite 연결을 만들고 스키마를 자동 생성한다.

    인자:
        db_path: DB 파일 경로 또는 ":memory:" (테스트용 메모리 DB).
    반환:
        row_factory=Row, 외래키 활성화, 수동 트랜잭션 모드의 Connection.
    예외:
        sqlite3.Error: 파일을 열 수 없을 때.
    """
    path = str(db_path)
    if path != ":memory:":
        # 상위 폴더가 없으면 만든다. (첫 실행 시 data/ 가 없을 수도 있다)
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    # isolation_level=None : 파이썬이 자동으로 BEGIN 을 넣지 않게 하고,
    # 우리가 transaction() 에서 BEGIN/COMMIT/ROLLBACK 을 직접 제어한다.
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row  # 컬럼 이름으로 접근(row["balance"])하기 위해
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite 는 기본이 OFF 라서 반드시 켠다
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """schema.sql 을 실행해 테이블·인덱스·트리거·시스템 계정을 만든다.

    인자:
        conn: 열려 있는 연결.
    반환:
        없음. (이미 있으면 아무 일도 하지 않는다)
    """
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """원자적 트랜잭션 컨텍스트. with 블록이 끝나면 COMMIT, 예외가 나면 ROLLBACK.

    BEGIN IMMEDIATE 를 쓰는 이유: 시작 시점에 쓰기 잠금을 잡아서,
    두 프로세스가 같은 잔액을 동시에 읽고 덮어쓰는 "갱신 손실"을 막는다.

    인자:
        conn: connect() 로 만든 연결.
    반환:
        같은 conn (with ... as c 로 받을 수 있다).
    예외:
        RuntimeError: 이미 트랜잭션 안에서 중첩 호출했을 때.
        그 외: 블록 안에서 발생한 예외는 ROLLBACK 후 그대로 다시 던진다.
    """
    if conn.in_transaction:
        raise RuntimeError("트랜잭션 중첩은 지원하지 않습니다")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    # 업무 예외뿐 아니라 실행 중단에서도 이미 수행한 SQL을 되돌린 뒤 예외를 호출자에게 전달한다. 검증 실패를 성공으로 숨기지 않는 경계다.
    except BaseException:
        # 어떤 예외든(잔액 부족, 한도 초과, 버그...) 변경 사항을 전부 되돌린다.
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
