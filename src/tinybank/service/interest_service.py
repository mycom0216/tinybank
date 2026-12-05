"""월 이자 계산·지급 서비스.

목적: 연이율이 있는 계좌에 월 이자를 계산해 원장에 기록한다.
역할: 이자 = 잔액 x 연이율(bp) / 10000 / 12 (원 미만 버림). 같은 달에 두 번 지급되지 않도록 멱등 처리.
      분개: 차변 SYS-INTEREST(은행의 이자 비용) / 대변 고객 계좌(예금 증가).
사용처: tinybank.cli (interest 명령), tests/*
단순화: 학습용이므로 "실행 시점 잔액"을 기준으로 한다. (실무는 일별 평균잔액을 쓴다)
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import datetime
from typing import Optional

from ..db import transaction
from ..errors import InvalidInputError
from ..models import (
    CREDIT,
    DEBIT,
    INTEREST_ACCOUNT_NO,
    TX_INTEREST,
    InterestResult,
    LedgerLine,
)
from . import ledger
from .account_service import get_account

_YM_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def calc_monthly_interest(balance: int, annual_rate_bp: int) -> int:
    """월 이자를 정수 연산으로 계산한다. (원 미만 버림)

    인자: balance - 기준 잔액(원), annual_rate_bp - 연이율(bp, 200 = 2.00%).
    반환: 이자(원). 예) 1,000,000원, 200bp -> 1,666원.
    """
    # 실수 대신 정수 나눗셈(//)을 써서 부동소수점 오차 없이 "버림"을 구현한다.
    return balance * annual_rate_bp // (10_000 * 12)


def run_monthly_interest(
    conn: sqlite3.Connection, year_month: str, now: Optional[datetime] = None
) -> list[InterestResult]:
    """모든 이율 > 0 인 고객 계좌에 대해 해당 월 이자를 지급한다.

    계좌마다 별도 트랜잭션을 쓴다: 한 계좌의 문제가 다른 계좌의 지급을 막지 않게 하기 위함.
    이미 처리된 (계좌, 월)은 SKIPPED 로 건너뛰어 여러 번 실행해도 안전하다.

    인자: year_month - 'YYYY-MM', now - 실행 시각.
    반환: 계좌별 InterestResult 목록.
    예외: InvalidInputError - 연월 형식 오류.
    """
    m = _YM_RE.match(year_month or "")
    if not m:
        raise InvalidInputError("연월은 YYYY-MM 형식이어야 합니다 (예: 2026-01)")
    now = now or datetime.now()

    # 거래일자는 해당 월의 마지막 날로 기록한다. (월말 이자 지급 관행)
    year, month = int(m.group(1)), int(m.group(2))
    last_day = calendar.monthrange(year, month)[1]
    tx_time = datetime(year, month, last_day, 23, 59, 0)

    targets = conn.execute(
        "SELECT id, account_no FROM accounts WHERE kind <> 'SYSTEM' AND annual_rate_bp > 0 ORDER BY id"
    ).fetchall()
    interest_acc = get_account(conn, INTEREST_ACCOUNT_NO)

    results: list[InterestResult] = []
    for t in targets:
        with transaction(conn):
            # 트랜잭션 안에서 다시 읽는다(최신 잔액 보장).
            acc = conn.execute(
                "SELECT id, account_no, balance, annual_rate_bp FROM accounts WHERE id = ?", (t["id"],)
            ).fetchone()
            done = conn.execute(
                "SELECT interest_amount, base_balance FROM interest_runs WHERE account_id = ? AND year_month = ?",
                (acc["id"], year_month),
            ).fetchone()
            # 재실행 시 기준 잔액도 예전 지급 내역에서 가져온다. 현재 잔액이 달라졌더라도 해당 월에 어떤 금액으로 이미 처리했는지 같은 결과를 설명할 수 있다.
            if done:
                results.append(
                    InterestResult(acc["account_no"], year_month, done["base_balance"], done["interest_amount"], "SKIPPED")
                )
                continue

            interest = calc_monthly_interest(acc["balance"], acc["annual_rate_bp"])
            tx_id = None
            if interest > 0:
                tx_id = ledger.post_transaction(
                    conn,
                    TX_INTEREST,
                    f"{year_month} 이자",
                    [LedgerLine(interest_acc.id, DEBIT, interest), LedgerLine(acc["id"], CREDIT, interest)],
                    tx_time,
                )
            # 이자가 0원이어도 이력은 남겨 "이 달은 처리했다"를 기록한다.
            conn.execute(
                "INSERT INTO interest_runs (account_id, year_month, base_balance, interest_amount,"
                " transaction_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (acc["id"], year_month, acc["balance"], interest, tx_id, now.isoformat(timespec="seconds")),
            )
            results.append(
                InterestResult(
                    acc["account_no"], year_month, acc["balance"], interest, "PAID" if interest > 0 else "ZERO"
                )
            )
    return results
