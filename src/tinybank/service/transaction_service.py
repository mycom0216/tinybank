"""입금·출금·이체·거래내역 서비스.

목적: 사용자가 요청한 돈의 이동을 "하나의 DB 트랜잭션"으로 원자적으로 처리한다.
역할: 업무 검증(계좌 존재, 자기 자신 이체 금지, 1일 한도) 후 ledger.post_transaction 으로 기록.
      중간에 어떤 예외가 나도 transaction() 이 ROLLBACK 하므로 "반쪽 이체"가 남지 않는다.
사용처: tinybank.cli, tests/*
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from ..db import transaction
from ..errors import DailyLimitExceededError, InvalidInputError
from ..models import (
    CASH_ACCOUNT_NO,
    CREDIT,
    DEBIT,
    TX_DEPOSIT,
    TX_TRANSFER,
    TX_WITHDRAW,
    HistoryItem,
    LedgerLine,
)
from . import ledger
from .account_service import get_account, get_customer_account


def deposit(
    conn: sqlite3.Connection,
    account_no: str,
    amount: int,
    memo: str = "",
    now: Optional[datetime] = None,
) -> int:
    """계좌에 현금을 입금한다.

    분개: 차변 SYS-CASH(금고 현금 증가) / 대변 고객 계좌(예금 증가).
    인자: account_no - 입금 계좌, amount - 금액(원), memo - 메모, now - 거래 시각.
    반환: 거래 ID.
    예외: InvalidAmountError, AccountNotFoundError.
    """
    now = now or datetime.now()
    ledger.validate_amount(amount)
    with transaction(conn):
        acc = get_customer_account(conn, account_no)
        cash = get_account(conn, CASH_ACCOUNT_NO)
        return ledger.post_transaction(
            conn,
            TX_DEPOSIT,
            memo,
            [LedgerLine(cash.id, DEBIT, amount), LedgerLine(acc.id, CREDIT, amount)],
            now,
        )


def withdraw(
    conn: sqlite3.Connection,
    account_no: str,
    amount: int,
    memo: str = "",
    now: Optional[datetime] = None,
) -> int:
    """계좌에서 현금을 출금한다. (1일 한도는 "이체"에만 적용되고 출금에는 적용하지 않는다)

    분개: 차변 고객 계좌(예금 감소) / 대변 SYS-CASH(금고 현금 감소).
    인자: account_no - 출금 계좌, amount - 금액, memo - 메모, now - 거래 시각.
    반환: 거래 ID.
    예외: InvalidAmountError, AccountNotFoundError, InsufficientFundsError.
    """
    now = now or datetime.now()
    ledger.validate_amount(amount)
    with transaction(conn):
        acc = get_customer_account(conn, account_no)
        cash = get_account(conn, CASH_ACCOUNT_NO)
        return ledger.post_transaction(
            conn,
            TX_WITHDRAW,
            memo,
            [LedgerLine(acc.id, DEBIT, amount), LedgerLine(cash.id, CREDIT, amount)],
            now,
        )


def transfer(
    conn: sqlite3.Connection,
    from_no: str,
    to_no: str,
    amount: int,
    memo: str = "",
    now: Optional[datetime] = None,
) -> int:
    """계좌 간 이체. 출금 계좌 차감과 입금 계좌 가산이 한 트랜잭션 안에서 함께 성공/실패한다.

    검증 순서: 금액 -> 자기 자신 이체 금지 -> 계좌 존재 -> 1일 한도 -> 잔액(ledger 에서).
    분개: 차변 보내는 계좌 / 대변 받는 계좌.
    인자: from_no - 보내는 계좌, to_no - 받는 계좌, amount - 금액, memo, now.
    반환: 거래 ID.
    예외: InvalidAmountError, InvalidInputError(같은 계좌), AccountNotFoundError,
          DailyLimitExceededError(한도 초과), InsufficientFundsError(잔액 부족).
    """
    now = now or datetime.now()
    ledger.validate_amount(amount)
    if from_no == to_no:
        raise InvalidInputError("같은 계좌로는 이체할 수 없습니다")

    with transaction(conn):
        src = get_customer_account(conn, from_no)
        dst = get_customer_account(conn, to_no)
        today = now.date().isoformat()

        # --- 1일 이체 한도 검사 ---
        # 오늘 이 계좌에서 이미 나간 이체 누적액을 읽는다. 행이 없으면 0.
        row = conn.execute(
            "SELECT total_amount FROM daily_transfer_usage WHERE account_id = ? AND usage_date = ?",
            (src.id, today),
        ).fetchone()
        used = row["total_amount"] if row else 0
        # 잔액이 충분해도 해당 날짜 출금 계좌의 이체 누계는 별도로 제한한다. 쓰기 트랜잭션 안에서 누계 확인과 원장 기록을 함께 해야 동시 요청이 같은 남은 한도를 두 번 사용하지 않는다.
        if used + amount > src.daily_transfer_limit:
            remaining = max(src.daily_transfer_limit - used, 0)
            raise DailyLimitExceededError(
                f"1일 이체 한도 초과: 한도 {src.daily_transfer_limit:,}원, "
                f"오늘 사용 {used:,}원, 남은 한도 {remaining:,}원, 요청 {amount:,}원"
            )

        # --- 원장 기록(잔액 부족이면 여기서 예외 -> 전체 ROLLBACK) ---
        tx_id = ledger.post_transaction(
            conn,
            TX_TRANSFER,
            memo,
            [LedgerLine(src.id, DEBIT, amount), LedgerLine(dst.id, CREDIT, amount)],
            now,
        )

        # --- 사용액 갱신(UPSERT) --- 원장 기록이 성공한 뒤에만 실행되므로 실패한 이체는 한도를 소모하지 않는다.
        conn.execute(
            "INSERT INTO daily_transfer_usage (account_id, usage_date, total_amount) VALUES (?, ?, ?)"
            " ON CONFLICT (account_id, usage_date) DO UPDATE SET total_amount = total_amount + excluded.total_amount",
            (src.id, today, amount),
        )
        return tx_id


def get_history(
    conn: sqlite3.Connection, account_no: str, limit: Optional[int] = None
) -> list[HistoryItem]:
    """계좌의 거래내역을 오래된 순으로 조회한다.

    인자: account_no - 고객 계좌, limit - 최근 N건만(None 이면 전체).
    반환: HistoryItem 목록 (오래된 것 -> 최신).
    예외: AccountNotFoundError, InvalidInputError(limit 가 1 미만).
    """
    acc = get_customer_account(conn, account_no)
    if limit is not None and limit < 1:
        raise InvalidInputError("limit 는 1 이상이어야 합니다")

    # 같은 전표(transaction_id)의 "다른 라인"이 상대 계좌다. (입금/출금은 SYS-CASH, 이체는 상대 고객)
    sql = (
        "SELECT t.id AS tx_id, t.created_at, t.tx_type, t.memo,"
        "       le.direction, le.amount, le.balance_after, a.normal_side,"
        "       COALESCE(oa.account_no, '') AS counterparty"
        "  FROM ledger_entries le"
        "  JOIN transactions t ON t.id = le.transaction_id"
        "  JOIN accounts a ON a.id = le.account_id"
        "  LEFT JOIN ledger_entries ole ON ole.transaction_id = le.transaction_id AND ole.id <> le.id"
        "  LEFT JOIN accounts oa ON oa.id = ole.account_id"
        " WHERE le.account_id = ?"
        " ORDER BY le.id"
    )
    items = []
    for r in conn.execute(sql, (acc.id,)).fetchall():
        # 계좌의 증가 방향과 같으면 +, 아니면 -.
        sign = 1 if r["direction"] == r["normal_side"] else -1
        items.append(
            HistoryItem(
                tx_id=r["tx_id"],
                created_at=r["created_at"],
                tx_type=r["tx_type"],
                memo=r["memo"],
                signed_amount=sign * r["amount"],
                balance_after=r["balance_after"],
                counterparty=r["counterparty"],
            )
        )
    if limit is not None:
        items = items[-limit:]  # 최근 N건
    return items
