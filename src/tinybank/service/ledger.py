"""복식부기 원장 기록 모듈 (모든 돈의 이동이 지나가는 단 하나의 관문).

목적: 거래 헤더(transactions)와 분개 라인(ledger_entries)을 기록하고 계좌 잔액을 갱신한다.
역할: "차변 합계 == 대변 합계" 불변식과 "고객 잔액 >= 0" 규칙을 여기서 강제한다.
      입금/출금/이체/이자가 모두 post_transaction() 을 호출하므로 규칙이 한 곳에만 존재한다.
사용처: tinybank.service.transaction_service, tinybank.service.interest_service
주의: 호출자가 transaction() 안에서 호출해야 한다. (여기서는 BEGIN/COMMIT 을 하지 않는다)
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Sequence

from ..errors import (
    InsufficientFundsError,
    InvalidAmountError,
    LedgerImbalanceError,
)
from ..models import CREDIT, DEBIT, KIND_SYSTEM, LedgerLine

# 한 번에 다룰 수 있는 최대 금액 (실수로 0을 너무 많이 붙인 입력을 막는 안전장치)
MAX_AMOUNT = 1_000_000_000_000


def validate_amount(amount: object) -> int:
    """금액이 1 이상 MAX_AMOUNT 이하의 정수인지 검사한다.

    인자: amount - 검사할 값.
    반환: 검증된 int.
    예외: InvalidAmountError - 정수가 아님(bool/float 포함), 0 이하, 상한 초과.
    """
    # bool 은 int 의 하위 클래스라서 True 가 1원으로 통과하지 않도록 따로 막는다.
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise InvalidAmountError("금액은 정수(원 단위)여야 합니다")
    if amount <= 0:
        raise InvalidAmountError("금액은 1원 이상이어야 합니다")
    if amount > MAX_AMOUNT:
        raise InvalidAmountError(f"금액은 {MAX_AMOUNT:,}원을 넘을 수 없습니다")
    return amount


# 복식 원장의 차변·대변이 전체 거래 기준으로 균형을 이뤄야 장부가 맞습니다.
# 잔액 조회 결과만 보지 말고 거래의 두 방향이 한 묶음으로 남았는지 실패 시나리오에서도 확인하세요.
def check_balanced(lines: Sequence[LedgerLine]) -> None:
    """전표 라인들의 차변 합계와 대변 합계가 같은지 검사한다.

    인자: lines - 분개 라인 목록.
    반환: 없음.
    예외: LedgerImbalanceError - 라인이 2개 미만이거나 합계가 다름.
    """
    # 복식부기는 "한 줄만 있는 거래"를 허용하지 않는다. 돈은 어디선가 와서 어디론가 간다.
    if len(lines) < 2:
        raise LedgerImbalanceError("전표는 최소 2개 라인(차변+대변)이 필요합니다")
    debit = sum(l.amount for l in lines if l.direction == DEBIT)
    credit = sum(l.amount for l in lines if l.direction == CREDIT)
    if debit != credit:
        raise LedgerImbalanceError(f"차변({debit:,}) != 대변({credit:,})")


def post_transaction(
    conn: sqlite3.Connection,
    tx_type: str,
    memo: str,
    lines: Sequence[LedgerLine],
    now: datetime,
) -> int:
    """전표 한 건을 기록하고 관련 계좌 잔액을 갱신한다.

    처리 순서: (1) 금액·균형 검증 -> (2) transactions 헤더 INSERT
               -> (3) 라인마다 잔액 갱신 + ledger_entries INSERT.
    인자:
        conn: 이미 BEGIN 된 연결. tx_type: DEPOSIT/WITHDRAW/TRANSFER/INTEREST.
        memo: 메모. lines: 분개 라인들. now: 거래 시각(테스트에서 날짜를 바꿀 수 있게 주입).
    반환: 새 거래 ID (transactions.id).
    예외:
        InvalidAmountError / LedgerImbalanceError: 입력 전표가 잘못됨.
        InsufficientFundsError: 고객 계좌 잔액이 음수가 될 때.
        sqlite3.Error: DB 오류. (호출자의 transaction() 이 ROLLBACK 한다)
    """
    for line in lines:
        validate_amount(line.amount)
    check_balanced(lines)

    cur = conn.execute(
        "INSERT INTO transactions (tx_type, memo, tx_date, created_at) VALUES (?, ?, ?, ?)",
        (tx_type, memo, now.date().isoformat(), now.isoformat(timespec="seconds")),
    )
    tx_id = cur.lastrowid

    for line in lines:
        # 같은 계좌가 한 전표에 두 번 나와도 매번 최신 잔액을 읽도록 루프 안에서 SELECT 한다.
        acc = conn.execute(
            "SELECT id, account_no, kind, normal_side, balance FROM accounts WHERE id = ?",
            (line.account_id,),
        ).fetchone()

        # 계좌의 "늘어나는 쪽"과 같은 방향이면 잔액 증가, 반대면 감소.
        #  예) 고객 계좌(normal=CREDIT): 대변 +, 차변 -  /  현금(normal=DEBIT): 차변 +, 대변 -
        # 차변·대변의 회계 방향과 사용자 관점의 금액 부호를 분리한다. 분개는 양수 금액 그대로 저장하고 방향이 계좌의 정상 잔액 측과 일치하는지에 따라 잔액 가감만 결정한다.
        delta = line.amount if line.direction == acc["normal_side"] else -line.amount
        new_balance = acc["balance"] + delta

        # 고객 계좌는 마이너스 불가. 시스템 계정은 제한 없음.
        if acc["kind"] != KIND_SYSTEM and new_balance < 0:
            raise InsufficientFundsError(
                f"잔액 부족: {acc['account_no']} 잔액 {acc['balance']:,}원, 요청 {line.amount:,}원"
            )

        conn.execute("UPDATE accounts SET balance = ? WHERE id = ?", (new_balance, acc["id"]))
        conn.execute(
            # 거래 후 잔액은 그 분개 직후의 스냅숏이다. 이후 거래로 현재 잔액이 달라져도 거래 내역에는 당시 값이 남는다.
            "INSERT INTO ledger_entries (transaction_id, account_id, direction, amount, balance_after)"
            " VALUES (?, ?, ?, ?, ?)",
            (tx_id, acc["id"], line.direction, line.amount, new_balance),
        )
    return tx_id
