"""월 이자, 원장 불변식 검증, 원장 불변성(append-only), 복식부기 관문 테스트 (FR-016 ~ FR-020)."""

import sqlite3

import support  # noqa: F401
from support import BankTestCase

from tinybank.errors import InvalidInputError, LedgerImbalanceError
from tinybank.models import CREDIT, DEBIT, LedgerLine
from tinybank.service import interest_service, ledger, transaction_service as ts, verify_service
from datetime import datetime


class InterestTests(BankTestCase):
    """월 이자 계산/지급 테스트."""

    def test_calc_monthly_interest_floor(self):
        """100만원 x 연 2% / 12 = 1,666.67 -> 버림 1,666원."""
        self.assertEqual(interest_service.calc_monthly_interest(1_000_000, 200), 1_666)
        self.assertEqual(interest_service.calc_monthly_interest(0, 200), 0)
        self.assertEqual(interest_service.calc_monthly_interest(100, 200), 0)  # 1원 미만은 0

    def test_run_interest_pays_and_balances(self):
        """이자가 계좌에 가산되고 SYS-INTEREST 비용 계정도 같은 금액만큼 늘어난다."""
        sav = self.new_account("가", "SAVINGS")
        ts.deposit(self.conn, sav, 1_000_000)
        res = interest_service.run_monthly_interest(self.conn, "2026-01")
        self.assertEqual([(r.interest, r.status) for r in res], [(1_666, "PAID")])
        self.assertEqual(self.balance(sav), 1_001_666)
        self.assertEqual(self.balance("SYS-INTEREST"), 1_666)
        self.assertTrue(verify_service.verify_ledger(self.conn).ok)

    def test_run_interest_idempotent(self):
        """같은 달을 두 번 실행해도 이자는 한 번만 지급된다."""
        sav = self.new_account("가", "SAVINGS")
        ts.deposit(self.conn, sav, 1_000_000)
        interest_service.run_monthly_interest(self.conn, "2026-01")
        again = interest_service.run_monthly_interest(self.conn, "2026-01")
        self.assertEqual(again[0].status, "SKIPPED")
        self.assertEqual(self.balance(sav), 1_001_666)
        # 다른 달은 새로 지급된다(복리: 늘어난 잔액 기준).
        feb = interest_service.run_monthly_interest(self.conn, "2026-02")
        self.assertEqual(feb[0].status, "PAID")

    def test_checking_zero_rate_skipped_and_zero_interest_recorded(self):
        """이율 0% 계좌는 대상이 아니고, 이자가 0원이면 거래 없이 이력만 남는다."""
        self.new_account("나", "CHECKING")
        self.assertEqual(interest_service.run_monthly_interest(self.conn, "2026-01"), [])
        sav = self.new_account("다", "SAVINGS")
        ts.deposit(self.conn, sav, 100)  # 이자 0원
        res = interest_service.run_monthly_interest(self.conn, "2026-01")
        self.assertEqual(res[0].status, "ZERO")
        self.assertEqual(self.count("interest_runs"), 1)

    def test_invalid_year_month(self):
        """YYYY-MM 형식이 아니면 거부된다."""
        for bad in ("2026-13", "26-01", "2026/01", ""):
            with self.assertRaises(InvalidInputError, msg=bad):
                interest_service.run_monthly_interest(self.conn, bad)


class LedgerGateTests(BankTestCase):
    """복식부기 관문(post_transaction) 직접 테스트."""

    def test_unbalanced_entry_rejected(self):
        """차변과 대변이 다른 전표는 LedgerImbalanceError 로 거부된다."""
        a = self.new_account()
        cash_id = self.conn.execute("SELECT id FROM accounts WHERE account_no='SYS-CASH'").fetchone()[0]
        acc_id = self.conn.execute("SELECT id FROM accounts WHERE account_no=?", (a,)).fetchone()[0]
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            with self.assertRaises(LedgerImbalanceError):
                ledger.post_transaction(
                    self.conn, "DEPOSIT", "", [LedgerLine(cash_id, DEBIT, 100), LedgerLine(acc_id, CREDIT, 99)],
                    datetime.now(),
                )
            with self.assertRaises(LedgerImbalanceError):  # 한 줄짜리 전표
                ledger.post_transaction(self.conn, "DEPOSIT", "", [LedgerLine(acc_id, CREDIT, 100)], datetime.now())
        finally:
            self.conn.execute("ROLLBACK")


class VerifyTests(BankTestCase):
    """verify_ledger 가 변조를 실제로 잡아내는지 테스트."""

    def setUp(self):
        """입금·이체가 있는 정상 상태를 만든다."""
        super().setUp()
        self.a, self.b = self.new_account("에이"), self.new_account("비")
        ts.deposit(self.conn, self.a, 100_000)
        ts.transfer(self.conn, self.a, self.b, 30_000)

    def test_clean_db_passes(self):
        """정상 DB 는 5개 검사가 모두 통과한다."""
        report = verify_service.verify_ledger(self.conn)
        self.assertTrue(report.ok)
        self.assertEqual(len(report.checks), 5)

    def test_tampered_balance_detected(self):
        """accounts.balance 를 직접 고치면 '잔액==원장 재계산' 검사가 실패한다."""
        self.conn.execute("UPDATE accounts SET balance = balance + 1 WHERE account_no = ?", (self.a,))
        report = verify_service.verify_ledger(self.conn)
        self.assertFalse(report.ok)
        failed = [c.name for c in report.checks if not c.ok]
        self.assertIn("계좌 잔액==원장 재계산", failed)

    def test_unbalanced_ledger_line_detected(self):
        """원장에 짝 없는 라인을 몰래 INSERT 하면 균형 검사가 실패한다."""
        acc_id = self.conn.execute("SELECT id FROM accounts WHERE account_no=?", (self.a,)).fetchone()[0]
        self.conn.execute(
            "INSERT INTO ledger_entries (transaction_id, account_id, direction, amount, balance_after)"
            " VALUES (1, ?, 'CREDIT', 777, 0)",
            (acc_id,),
        )
        failed = [c.name for c in verify_service.verify_ledger(self.conn).checks if not c.ok]
        self.assertIn("전표별 차변==대변", failed)
        self.assertIn("전체 차변합==대변합", failed)

    def test_usage_mismatch_detected(self):
        """1일 사용액 집계를 임의로 바꾸면 검출된다."""
        self.conn.execute("UPDATE daily_transfer_usage SET total_amount = 1")
        failed = [c.name for c in verify_service.verify_ledger(self.conn).checks if not c.ok]
        self.assertEqual(failed, ["1일 이체 사용액 집계 일치"])

    def test_missing_usage_detected(self):
        """원장에는 이체가 남아 있고 집계 행만 빠진 경우도 실패한다."""
        self.conn.execute("DELETE FROM daily_transfer_usage")
        report = verify_service.verify_ledger(self.conn)
        self.assertFalse(report.ok)
        self.assertEqual(
            [(check.name, check.detail) for check in report.checks if not check.ok],
            [("1일 이체 사용액 집계 일치", "1건 불일치")],
        )

    def test_orphan_usage_detected(self):
        """원장에 이체가 없는 날짜의 집계 행을 찾아낸다."""
        self.conn.execute(
            "INSERT INTO daily_transfer_usage (account_id, usage_date, total_amount)"
            " SELECT id, '2000-01-01', 1 FROM accounts WHERE account_no = ?",
            (self.a,),
        )
        report = verify_service.verify_ledger(self.conn)
        self.assertFalse(report.ok)
        self.assertEqual(
            [check.name for check in report.checks if not check.ok],
            ["1일 이체 사용액 집계 일치"],
        )

    def test_ledger_is_append_only(self):
        """원장 라인의 UPDATE/DELETE 는 트리거가 막는다."""
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE ledger_entries SET amount = 1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM ledger_entries")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM transactions")

    def test_db_check_constraint_blocks_negative_customer_balance(self):
        """서비스 검증을 우회해도 DB CHECK 제약이 고객 음수 잔액을 막는다."""
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE accounts SET balance = -1 WHERE account_no = ?", (self.a,))
