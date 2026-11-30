"""계좌 개설·조회·한도 설정 서비스.

목적: 고객/계좌 생성과 조회 업무를 처리한다.
역할: 계좌번호 발급, 종류별 기본 이율 적용, 1일 이체 한도 변경.
사용처: tinybank.cli, tinybank.service.transaction_service, tests/*
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from ..db import transaction
from ..errors import AccountNotFoundError, InvalidAmountError, InvalidInputError
from ..models import CUSTOMER_KINDS, KIND_SYSTEM, Account

# 기본값: 1일 이체 한도 100만원, 적금(SAVINGS) 연 2.00%, 입출금(CHECKING) 연 0%
DEFAULT_DAILY_LIMIT = 1_000_000
DEFAULT_RATE_BP = {"CHECKING": 0, "SAVINGS": 200}


def open_account(
    conn: sqlite3.Connection,
    customer_name: str,
    kind: str = "CHECKING",
    daily_limit: int = DEFAULT_DAILY_LIMIT,
    annual_rate_bp: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Account:
    """계좌를 개설한다. 같은 이름의 고객이 있으면 재사용하고, 없으면 새로 만든다.

    인자:
        conn: 연결. customer_name: 고객 이름. kind: CHECKING 또는 SAVINGS.
        daily_limit: 1일 이체 한도(원, 0 이상). annual_rate_bp: 연이율 bp, None 이면 종류별 기본값.
        now: 개설 시각(None 이면 현재).
    반환: 새로 만들어진 Account.
    예외: InvalidInputError - 이름이 비었거나 종류가 잘못됨. InvalidAmountError - 한도/이율이 음수.
    """
    now = now or datetime.now()
    name = (customer_name or "").strip()
    if not name:
        raise InvalidInputError("고객 이름은 비어 있을 수 없습니다")
    if kind not in CUSTOMER_KINDS:
        raise InvalidInputError(f"계좌 종류는 {', '.join(CUSTOMER_KINDS)} 중 하나여야 합니다")
    if not isinstance(daily_limit, int) or isinstance(daily_limit, bool) or daily_limit < 0:
        raise InvalidAmountError("1일 이체 한도는 0 이상의 정수여야 합니다")
    rate = DEFAULT_RATE_BP[kind] if annual_rate_bp is None else annual_rate_bp
    if not isinstance(rate, int) or isinstance(rate, bool) or rate < 0:
        raise InvalidAmountError("연이율(bp)은 0 이상의 정수여야 합니다")

    ts = now.isoformat(timespec="seconds")
    with transaction(conn):
        # 고객 get-or-create: 이름은 UNIQUE 이므로 먼저 찾아보고 없을 때만 INSERT 한다.
        row = conn.execute("SELECT id FROM customers WHERE name = ?", (name,)).fetchone()
        if row:
            customer_id = row["id"]
        else:
            customer_id = conn.execute(
                "INSERT INTO customers (name, created_at) VALUES (?, ?)", (name, ts)
            ).lastrowid

        # 계좌번호 = '110-' + (다음 계좌 PK 를 6자리로). BEGIN IMMEDIATE 로 잠겨 있어 중복되지 않는다.
        next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM accounts").fetchone()[0]
        account_no = f"110-{next_id:06d}"
        conn.execute(
            "INSERT INTO accounts (customer_id, account_no, kind, normal_side, balance,"
            " daily_transfer_limit, annual_rate_bp, opened_at)"
            " VALUES (?, ?, ?, 'CREDIT', 0, ?, ?, ?)",
            (customer_id, account_no, kind, daily_limit, rate, ts),
        )
    return get_account(conn, account_no)


def get_account(conn: sqlite3.Connection, account_no: str) -> Account:
    """계좌번호로 계좌를 조회한다.

    인자: conn - 연결, account_no - 계좌번호. 반환: Account.
    예외: AccountNotFoundError - 해당 계좌가 없을 때.
    """
    row = conn.execute("SELECT * FROM accounts WHERE account_no = ?", (account_no,)).fetchone()
    if row is None:
        raise AccountNotFoundError(f"계좌를 찾을 수 없습니다: {account_no}")
    return Account.from_row(row)


def get_customer_account(conn: sqlite3.Connection, account_no: str) -> Account:
    """고객 계좌만 조회한다. 시스템 계정(SYS-*)이면 거부한다.

    목적: 사용자가 SYS-CASH 로 이체하는 등 내부 계정을 직접 건드리지 못하게 한다.
    예외: AccountNotFoundError - 없거나 시스템 계정일 때.
    """
    acc = get_account(conn, account_no)
    if acc.kind == KIND_SYSTEM:
        raise AccountNotFoundError(f"고객 계좌가 아닙니다: {account_no}")
    return acc


def list_accounts(conn: sqlite3.Connection, include_system: bool = False) -> list[tuple[str, Account]]:
    """계좌 목록을 (고객이름, Account) 쌍으로 반환한다.

    인자: include_system - True 면 시스템 계정도 포함(이름은 '(은행)').
    반환: 계좌 PK 순서의 목록.
    """
    rows = conn.execute(
        "SELECT a.*, COALESCE(c.name, '(은행)') AS customer_name"
        " FROM accounts a LEFT JOIN customers c ON c.id = a.customer_id"
        " WHERE (? OR a.kind <> 'SYSTEM') ORDER BY a.id",
        (1 if include_system else 0,),
    ).fetchall()
    return [(r["customer_name"], Account.from_row(r)) for r in rows]


def set_daily_limit(conn: sqlite3.Connection, account_no: str, limit: int) -> Account:
    """계좌의 1일 이체 한도를 변경한다.

    인자: account_no - 대상 고객 계좌, limit - 새 한도(0 이상 정수).
    반환: 갱신된 Account.
    예외: InvalidAmountError - 한도가 음수/비정수. AccountNotFoundError - 계좌 없음.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise InvalidAmountError("1일 이체 한도는 0 이상의 정수여야 합니다")
    acc = get_customer_account(conn, account_no)
    with transaction(conn):
        conn.execute("UPDATE accounts SET daily_transfer_limit = ? WHERE id = ?", (limit, acc.id))
    return get_account(conn, account_no)
