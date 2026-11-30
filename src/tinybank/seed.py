"""샘플 데이터 시드 모듈.

목적: data/seed.json 의 가상 고객·계좌·입금·이체를 DB 에 넣어 바로 체험할 수 있게 한다.
역할: 실제 서비스 함수(open_account/deposit/transfer)를 그대로 호출하므로 시드 데이터도 원장 규칙을 지킨다.
사용처: tinybank.cli (seed 명령), tests/*
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .errors import InvalidInputError
from .service import account_service, transaction_service

# 프로젝트 루트/data/seed.json (src/tinybank/seed.py 기준 두 단계 위가 루트)
DEFAULT_SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "seed.json"


def seed_database(conn: sqlite3.Connection, seed_path: str | Path = DEFAULT_SEED_PATH) -> dict[str, str]:
    """시드 파일을 읽어 샘플 데이터를 만든다. 이미 고객이 있으면 아무것도 하지 않는다.

    인자: conn - 연결, seed_path - JSON 경로.
    반환: {별칭: 계좌번호} 딕셔너리. (이미 데이터가 있으면 빈 딕셔너리)
    예외: InvalidInputError - 파일이 없거나 별칭이 잘못됨.
    """
    # 두 번 실행해서 데이터가 중복되지 않도록, 고객이 한 명이라도 있으면 건너뛴다.
    if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] > 0:
        return {}

    path = Path(seed_path)
    if not path.exists():
        raise InvalidInputError(f"시드 파일이 없습니다: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))

    refs: dict[str, str] = {}
    for a in data.get("accounts", []):
        acc = account_service.open_account(
            conn,
            a["customer"],
            a["kind"],
            daily_limit=a.get("daily_limit", account_service.DEFAULT_DAILY_LIMIT),
            annual_rate_bp=a.get("annual_rate_bp"),
        )
        refs[a["ref"]] = acc.account_no

    def resolve(ref: str) -> str:
        """시드 별칭을 실제 계좌번호로 바꾼다. 없으면 InvalidInputError."""
        if ref not in refs:
            raise InvalidInputError(f"시드에 없는 계좌 별칭: {ref}")
        return refs[ref]

    for d in data.get("deposits", []):
        transaction_service.deposit(conn, resolve(d["to"]), d["amount"], d.get("memo", ""))
    for t in data.get("transfers", []):
        transaction_service.transfer(conn, resolve(t["from"]), resolve(t["to"]), t["amount"], t.get("memo", ""))
    return refs
