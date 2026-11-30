"""도메인 모델(dataclass) 정의.

목적: DB 행(sqlite3.Row)을 타입이 있는 파이썬 객체로 바꿔 서비스/CLI 코드가 읽기 쉽게 한다.
역할: 데이터만 담는다. 비즈니스 로직은 tinybank.service 에 둔다.
사용처: tinybank.service.*, tinybank.cli, tests/*
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Optional

# 코드값 상수 (docs/03-데이터정의서.md 의 코드값 정의와 동일)
KIND_CHECKING = "CHECKING"
KIND_SAVINGS = "SAVINGS"
KIND_SYSTEM = "SYSTEM"
CUSTOMER_KINDS = (KIND_CHECKING, KIND_SAVINGS)

DEBIT = "DEBIT"
CREDIT = "CREDIT"

TX_DEPOSIT = "DEPOSIT"
TX_WITHDRAW = "WITHDRAW"
TX_TRANSFER = "TRANSFER"
TX_INTEREST = "INTEREST"

CASH_ACCOUNT_NO = "SYS-CASH"
INTEREST_ACCOUNT_NO = "SYS-INTEREST"


@dataclass(frozen=True)
class Account:
    """계좌 한 건.

    속성:
        id: 내부 PK. account_no: 외부에 보이는 계좌번호. customer_id: 고객 FK(시스템 계정은 None).
        kind: CHECKING/SAVINGS/SYSTEM. normal_side: 잔액이 늘어나는 쪽(DEBIT/CREDIT).
        balance: 현재 잔액(원). daily_transfer_limit: 1일 이체 한도(원).
        annual_rate_bp: 연이율(bp, 100bp = 1%). opened_at: 개설 시각.
    """

    id: int
    customer_id: Optional[int]
    account_no: str
    kind: str
    normal_side: str
    balance: int
    daily_transfer_limit: int
    annual_rate_bp: int
    opened_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Account":
        """sqlite3.Row 를 Account 로 변환한다.

        인자: row - accounts 테이블의 한 행. 반환: Account.
        """
        return cls(
            id=row["id"],
            customer_id=row["customer_id"],
            account_no=row["account_no"],
            kind=row["kind"],
            normal_side=row["normal_side"],
            balance=row["balance"],
            daily_transfer_limit=row["daily_transfer_limit"],
            annual_rate_bp=row["annual_rate_bp"],
            opened_at=row["opened_at"],
        )


@dataclass(frozen=True)
class LedgerLine:
    """전표의 한 줄(분개 라인). 거래를 만들 때 서비스가 전달하는 입력 단위.

    속성: account_id - 대상 계좌 PK, direction - DEBIT/CREDIT, amount - 양의 정수(원).
    """

    account_id: int
    direction: str
    amount: int


@dataclass(frozen=True)
class HistoryItem:
    """거래내역 조회 결과 한 줄.

    속성:
        tx_id: 거래 ID. created_at: 거래 시각. tx_type: 거래 종류. memo: 메모.
        signed_amount: 이 계좌 기준 증감액(+ 잔액 증가, - 감소).
        balance_after: 거래 직후 잔액. counterparty: 상대 계좌번호(없으면 빈 문자열).
    """

    tx_id: int
    created_at: str
    tx_type: str
    memo: str
    signed_amount: int
    balance_after: int
    counterparty: str


@dataclass(frozen=True)
class InterestResult:
    """월 이자 계산 결과 한 건.

    속성:
        account_no: 계좌번호. year_month: 'YYYY-MM'. base_balance: 계산에 쓴 잔액.
        interest: 지급 이자(원). status: PAID(지급) / ZERO(0원이라 미지급) / SKIPPED(이미 처리됨).
    """

    account_no: str
    year_month: str
    base_balance: int
    interest: int
    status: str


@dataclass(frozen=True)
class CheckResult:
    """무결성 검사 항목 하나의 결과. 속성: name - 검사 이름, ok - 통과 여부, detail - 설명/위반 내용."""

    name: str
    ok: bool
    detail: str = ""


@dataclass
class VerifyReport:
    """verify 명령의 전체 결과. 속성: checks - CheckResult 목록. ok 속성으로 전체 통과 여부를 본다."""

    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """모든 검사가 통과했으면 True 를 반환한다."""
        return all(c.ok for c in self.checks)
