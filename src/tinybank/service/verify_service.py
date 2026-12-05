"""원장 불변식 검증 서비스 (복식부기 감사).

목적: DB 에 저장된 데이터가 복식부기 규칙을 지키는지 읽기 전용으로 점검한다.
역할: 아래 5가지를 검사해 VerifyReport 로 돌려준다.
  1. 전표별 차변 합계 == 대변 합계
  2. 전체 차변 합계 == 전체 대변 합계
  3. 계좌 잔액 == 원장 라인으로 다시 계산한 값
  4. 고객 계좌 잔액이 음수가 아님
  5. 1일 이체 사용액 집계 == 원장의 이체 차변 합계
사용처: tinybank.cli (verify 명령), tests/*
"""

from __future__ import annotations

import sqlite3

from ..models import CheckResult, VerifyReport


def verify_ledger(conn: sqlite3.Connection) -> VerifyReport:
    """원장 불변식을 모두 검사한다.

    인자: conn - 연결. 반환: VerifyReport (report.ok 가 전체 통과 여부).
    예외: sqlite3.Error - DB 읽기 오류.
    """
    report = VerifyReport()

    # 1) 전표별 균형 ------------------------------------------------
    # 라인이 하나도 없는 헤더도 잡기 위해 transactions 에서 LEFT JOIN 한다.
    bad = conn.execute(
        "SELECT t.id,"
        "       COALESCE(SUM(CASE WHEN le.direction='DEBIT'  THEN le.amount END), 0) AS d,"
        "       COALESCE(SUM(CASE WHEN le.direction='CREDIT' THEN le.amount END), 0) AS c"
        "  FROM transactions t LEFT JOIN ledger_entries le ON le.transaction_id = t.id"
        " GROUP BY t.id HAVING d <> c OR COUNT(le.id) < 2"
    ).fetchall()
    report.checks.append(
        CheckResult(
            "전표별 차변==대변",
            not bad,
            "" if not bad else "불균형 전표 ID: " + ", ".join(str(r["id"]) for r in bad),
        )
    )

    # 2) 전체 합계 --------------------------------------------------
    # 전체 합이 같아도 두 불균형 전표가 서로 상쇄될 수 있다. 따라서 이 결과는 전표별 검사를 대체하지 못한다.
    tot = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN direction='DEBIT'  THEN amount END), 0) AS d,"
        "       COALESCE(SUM(CASE WHEN direction='CREDIT' THEN amount END), 0) AS c FROM ledger_entries"
    ).fetchone()
    report.checks.append(
        CheckResult(
            "전체 차변합==대변합",
            tot["d"] == tot["c"],
            f"차변 {tot['d']:,} / 대변 {tot['c']:,}",
        )
    )

    # 3) 계좌 잔액 재계산 -------------------------------------------
    # 잔액 = (증가 방향 라인 합) - (감소 방향 라인 합). 저장된 balance 와 다르면 누군가 직접 고친 것이다.
    mism = conn.execute(
        "SELECT a.account_no, a.balance AS stored,"
        "       COALESCE(SUM(CASE WHEN le.direction = a.normal_side THEN le.amount ELSE -le.amount END), 0) AS calc"
        "  FROM accounts a LEFT JOIN ledger_entries le ON le.account_id = a.id"
        " GROUP BY a.id HAVING stored <> calc"
    ).fetchall()
    report.checks.append(
        CheckResult(
            "계좌 잔액==원장 재계산",
            not mism,
            "" if not mism else "; ".join(f"{r['account_no']}: 저장 {r['stored']:,} != 계산 {r['calc']:,}" for r in mism),
        )
    )

    # 4) 음수 잔액 --------------------------------------------------
    neg = conn.execute("SELECT account_no FROM accounts WHERE kind <> 'SYSTEM' AND balance < 0").fetchall()
    report.checks.append(
        CheckResult(
            "고객 잔액 >= 0",
            not neg,
            "" if not neg else "음수 잔액 계좌: " + ", ".join(r["account_no"] for r in neg),
        )
    )

    # 5) 1일 이체 사용액 정합성 -------------------------------------
    # 이체 전표의 차변(보내는 쪽) 합계를 (계좌, 날짜)별로 다시 구해 집계 테이블과 비교한다.
    # 원장과 집계 양쪽의 키를 비교한다. 집계가 누락되거나 원장에 대응 행이 없는 경우도 잡는다.
    usage_bad = conn.execute(
        "WITH ledger_usage AS ("
        "  SELECT le.account_id, t.tx_date AS usage_date, SUM(le.amount) AS calc"
        "    FROM ledger_entries le JOIN transactions t ON t.id = le.transaction_id"
        "   WHERE le.direction = 'DEBIT' AND t.tx_type = 'TRANSFER'"
        "   GROUP BY le.account_id, t.tx_date"
        "), usage_keys AS ("
        "  SELECT account_id, usage_date FROM ledger_usage"
        "  UNION SELECT account_id, usage_date FROM daily_transfer_usage"
        ")"
        " SELECT k.account_id, k.usage_date FROM usage_keys k"
        " LEFT JOIN ledger_usage l USING (account_id, usage_date)"
        " LEFT JOIN daily_transfer_usage u USING (account_id, usage_date)"
        " WHERE u.total_amount IS NULL OR l.calc IS NULL OR u.total_amount <> l.calc"
        " ORDER BY k.account_id, k.usage_date"
    ).fetchall()
    report.checks.append(
        CheckResult(
            "1일 이체 사용액 집계 일치",
            not usage_bad,
            "" if not usage_bad else f"{len(usage_bad)}건 불일치",
        )
    )
    return report
