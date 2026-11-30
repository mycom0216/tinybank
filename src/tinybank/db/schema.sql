-- ============================================================
-- tinybank 스키마 (SQLite)
-- 목적 : 학습용 모의 은행의 모든 테이블/인덱스/트리거 정의.
-- 사용처: tinybank.db.connection.init_schema() 가 앱 시작 시 실행한다.
-- 주의 : 모든 문장은 IF NOT EXISTS / NOT EXISTS 조건이라서 여러 번 실행해도 안전하다.
-- 금액 : 원(KRW) 단위 정수(INTEGER)로만 저장한다. (실수 오차 방지)
-- ============================================================

-- 1) 고객 -----------------------------------------------------
CREATE TABLE IF NOT EXISTS customers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    created_at  TEXT    NOT NULL
);

-- 2) 계좌 -----------------------------------------------------
-- kind=SYSTEM 은 은행 내부 계정(현금, 이자비용)으로 복식부기의 "상대 계정" 역할을 한다.
-- normal_side : 그 계정의 잔액이 "늘어나는" 쪽.
--   고객 계좌(은행 입장에서 부채)는 CREDIT 이 늘어나는 쪽, 시스템 계정(자산/비용)은 DEBIT.
CREATE TABLE IF NOT EXISTS accounts (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id           INTEGER REFERENCES customers(id),
    account_no            TEXT    NOT NULL UNIQUE,
    kind                  TEXT    NOT NULL CHECK (kind IN ('CHECKING', 'SAVINGS', 'SYSTEM')),
    normal_side           TEXT    NOT NULL CHECK (normal_side IN ('DEBIT', 'CREDIT')),
    balance               INTEGER NOT NULL DEFAULT 0,
    daily_transfer_limit  INTEGER NOT NULL DEFAULT 1000000 CHECK (daily_transfer_limit >= 0),
    annual_rate_bp        INTEGER NOT NULL DEFAULT 0 CHECK (annual_rate_bp >= 0),
    opened_at             TEXT    NOT NULL,
    -- 고객 계좌는 마이너스 통장이 없으므로 잔액이 음수가 될 수 없다. (최후의 안전망)
    CHECK (kind = 'SYSTEM' OR balance >= 0),
    -- 시스템 계정은 고객이 없고, 고객 계좌는 반드시 고객이 있어야 한다.
    CHECK ((kind = 'SYSTEM' AND customer_id IS NULL)
        OR (kind <> 'SYSTEM' AND customer_id IS NOT NULL))
);

-- 3) 거래(전표 헤더) -------------------------------------------
-- 입금/출금/이체/이자 한 건이 transactions 한 행이고, 그 상세가 ledger_entries 여러 행이다.
CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_type     TEXT NOT NULL CHECK (tx_type IN ('DEPOSIT', 'WITHDRAW', 'TRANSFER', 'INTEREST')),
    memo        TEXT NOT NULL DEFAULT '',
    tx_date     TEXT NOT NULL,   -- 'YYYY-MM-DD' (1일 한도 집계 기준일)
    created_at  TEXT NOT NULL    -- ISO-8601 시각
);

-- 4) 원장(전표 상세, 복식부기 분개 라인) -----------------------
-- 한 거래 안에서 DEBIT 합계 == CREDIT 합계 여야 한다. (verify 명령이 검증)
CREATE TABLE IF NOT EXISTS ledger_entries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id  INTEGER NOT NULL REFERENCES transactions(id),
    account_id      INTEGER NOT NULL REFERENCES accounts(id),
    direction       TEXT    NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount          INTEGER NOT NULL CHECK (amount > 0),
    balance_after   INTEGER NOT NULL      -- 이 라인 반영 직후의 계좌 잔액(조회 편의용 스냅샷)
);

-- 5) 1일 이체 사용액 -------------------------------------------
-- (계좌, 날짜)별 이체 누적액. 한도 검사 때 빠르게 읽기 위한 집계 테이블.
CREATE TABLE IF NOT EXISTS daily_transfer_usage (
    account_id    INTEGER NOT NULL REFERENCES accounts(id),
    usage_date    TEXT    NOT NULL,
    total_amount  INTEGER NOT NULL CHECK (total_amount >= 0),
    PRIMARY KEY (account_id, usage_date)
);

-- 6) 월 이자 실행 이력 -----------------------------------------
-- (계좌, 월) 당 한 번만 이자를 지급하도록 UNIQUE 로 중복 지급을 막는다.
CREATE TABLE IF NOT EXISTS interest_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id       INTEGER NOT NULL REFERENCES accounts(id),
    year_month       TEXT    NOT NULL,            -- 'YYYY-MM'
    base_balance     INTEGER NOT NULL,            -- 이자 계산에 쓴 잔액
    interest_amount  INTEGER NOT NULL CHECK (interest_amount >= 0),
    transaction_id   INTEGER REFERENCES transactions(id),  -- 이자 0원이면 NULL
    created_at       TEXT    NOT NULL,
    UNIQUE (account_id, year_month)
);

-- 인덱스 ------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries (account_id, id);
CREATE INDEX IF NOT EXISTS idx_ledger_tx      ON ledger_entries (transaction_id);
CREATE INDEX IF NOT EXISTS idx_accounts_cust  ON accounts (customer_id);
CREATE INDEX IF NOT EXISTS idx_tx_date        ON transactions (tx_date);

-- 불변성 트리거 -----------------------------------------------
-- 원장은 "추가만 가능(append-only)". 틀린 거래는 수정하지 않고 반대 거래로 정정한다.
CREATE TRIGGER IF NOT EXISTS trg_ledger_no_update
BEFORE UPDATE ON ledger_entries
BEGIN
    SELECT RAISE(ABORT, 'ledger_entries 는 수정할 수 없습니다 (append-only)');
END;

CREATE TRIGGER IF NOT EXISTS trg_ledger_no_delete
BEFORE DELETE ON ledger_entries
BEGIN
    SELECT RAISE(ABORT, 'ledger_entries 는 삭제할 수 없습니다 (append-only)');
END;

CREATE TRIGGER IF NOT EXISTS trg_tx_no_update
BEFORE UPDATE ON transactions
BEGIN
    SELECT RAISE(ABORT, 'transactions 는 수정할 수 없습니다 (append-only)');
END;

CREATE TRIGGER IF NOT EXISTS trg_tx_no_delete
BEFORE DELETE ON transactions
BEGIN
    SELECT RAISE(ABORT, 'transactions 는 삭제할 수 없습니다 (append-only)');
END;

-- 시스템 계정 시드 --------------------------------------------
-- SYS-CASH     : 은행 금고(현금). 입금 시 늘고 출금 시 줄어든다. (자산, DEBIT 이 증가)
-- SYS-INTEREST : 이자 비용. 이자 지급 때마다 늘어난다.         (비용, DEBIT 이 증가)
-- INSERT OR IGNORE 대신 NOT EXISTS 를 쓰는 이유: AUTOINCREMENT 테이블은 무시된 INSERT 도
-- 시퀀스를 소비해서, 연결할 때마다 계좌 PK 가 건너뛰는 문제가 생기기 때문이다.
INSERT INTO accounts (customer_id, account_no, kind, normal_side, opened_at)
SELECT NULL, 'SYS-CASH', 'SYSTEM', 'DEBIT', datetime('now', 'localtime')
 WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE account_no = 'SYS-CASH');
INSERT INTO accounts (customer_id, account_no, kind, normal_side, opened_at)
SELECT NULL, 'SYS-INTEREST', 'SYSTEM', 'DEBIT', datetime('now', 'localtime')
 WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE account_no = 'SYS-INTEREST');
