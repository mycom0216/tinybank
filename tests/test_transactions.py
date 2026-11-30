"""입금·출금·이체·원자성·한도·내역 테스트 (FR-006 ~ FR-015 관련)."""

import sqlite3
from datetime import datetime, timedelta

import support  # noqa: F401
from support import BankTestCase

from tinybank.errors import (
    AccountNotFoundError,
    DailyLimitExceededError,
    InsufficientFundsError,
    InvalidAmountError,
    InvalidInputError,
)
from tinybank.service import transaction_service as ts
from tinybank.service import verify_service


class DepositWithdrawTests(BankTestCase):
    """입금/출금 테스트."""

    def test_deposit_increases_balance_and_writes_two_lines(self):
        """입금하면 잔액이 늘고 원장에 차변/대변 2줄이 생긴다."""
        no = self.new_account()
        ts.deposit(self.conn, no, 10_000)
        self.assertEqual(self.balance(no), 10_000)
        self.assertEqual(self.balance("SYS-CASH"), 10_000)  # 금고 현금도 같이 증가
        self.assertEqual(self.count("ledger_entries"), 2)

    def test_withdraw_decreases_balance(self):
        """출금하면 잔액이 줄고 금고 현금도 줄어든다."""
        no = self.new_account()
        ts.deposit(self.conn, no, 10_000)
        ts.withdraw(self.conn, no, 3_000)
        self.assertEqual(self.balance(no), 7_000)
        self.assertEqual(self.balance("SYS-CASH"), 7_000)

    def test_withdraw_insufficient_funds_rolls_back(self):
        """잔액 부족 출금은 거부되고, 거래 헤더/원장이 하나도 남지 않는다."""
        no = self.new_account()
        ts.deposit(self.conn, no, 1_000)
        before = (self.count("transactions"), self.count("ledger_entries"))
        with self.assertRaises(InsufficientFundsError):
            ts.withdraw(self.conn, no, 1_001)
        self.assertEqual((self.count("transactions"), self.count("ledger_entries")), before)
        self.assertEqual(self.balance(no), 1_000)

    def test_withdraw_exact_balance_allowed(self):
        """잔액 전액 출금(경계값)은 허용된다."""
        no = self.new_account()
        ts.deposit(self.conn, no, 500)
        ts.withdraw(self.conn, no, 500)
        self.assertEqual(self.balance(no), 0)

    def test_invalid_amounts_rejected(self):
        """0, 음수, 실수, bool, 상한 초과 금액은 거부된다."""
        no = self.new_account()
        for bad in (0, -1, 1.5, True, 10**13):
            with self.assertRaises(InvalidAmountError, msg=repr(bad)):
                ts.deposit(self.conn, no, bad)
        self.assertEqual(self.count("transactions"), 0)

    def test_deposit_to_unknown_or_system_account(self):
        """없는 계좌/시스템 계좌에는 입금할 수 없다."""
        with self.assertRaises(AccountNotFoundError):
            ts.deposit(self.conn, "nope", 100)
        with self.assertRaises(AccountNotFoundError):
            ts.deposit(self.conn, "SYS-CASH", 100)


class TransferTests(BankTestCase):
    """이체 테스트."""

    def setUp(self):
        """보내는 계좌 A(잔액 100,000)와 받는 계좌 B 를 준비한다."""
        super().setUp()
        self.a = self.new_account("에이", limit=300_000)
        self.b = self.new_account("비")
        ts.deposit(self.conn, self.a, 100_000)

    def test_transfer_moves_money(self):
        """이체 후 A 는 줄고 B 는 늘며 합계는 그대로다."""
        ts.transfer(self.conn, self.a, self.b, 40_000, "정산")
        self.assertEqual((self.balance(self.a), self.balance(self.b)), (60_000, 40_000))

    def test_transfer_insufficient_funds_changes_nothing(self):
        """잔액 부족 이체는 양쪽 잔액, 한도 사용액 모두 변하지 않는다."""
        with self.assertRaises(InsufficientFundsError):
            ts.transfer(self.conn, self.a, self.b, 100_001)
        self.assertEqual((self.balance(self.a), self.balance(self.b)), (100_000, 0))
        self.assertEqual(self.count("daily_transfer_usage"), 0)  # 실패 이체는 한도를 소모하지 않는다

    def test_transfer_to_self_rejected(self):
        """자기 자신에게는 이체할 수 없다."""
        with self.assertRaises(InvalidInputError):
            ts.transfer(self.conn, self.a, self.a, 10)

    def test_transfer_unknown_or_system_destination(self):
        """받는 계좌가 없거나 시스템 계좌면 거부되고 잔액은 그대로다."""
        with self.assertRaises(AccountNotFoundError):
            ts.transfer(self.conn, self.a, "nope", 10)
        with self.assertRaises(AccountNotFoundError):
            ts.transfer(self.conn, self.a, "SYS-CASH", 10)
        self.assertEqual(self.balance(self.a), 100_000)

    def test_transfer_atomic_when_credit_leg_fails(self):
        """받는 쪽 잔액 갱신이 DB 오류로 실패하면, 이미 처리된 보내는 쪽 차감도 롤백된다."""
        # B 계좌의 잔액을 갱신하려 하면 오류를 내는 트리거를 심어 "중간 실패"를 흉내 낸다.
        self.conn.execute(
            "CREATE TEMP TRIGGER boom BEFORE UPDATE OF balance ON accounts "
            "WHEN NEW.account_no = '%s' BEGIN SELECT RAISE(ABORT, 'boom'); END" % self.b
        )
        with self.assertRaises(sqlite3.DatabaseError):
            ts.transfer(self.conn, self.a, self.b, 10_000)
        self.assertEqual(self.balance(self.a), 100_000)  # 차감이 되돌려졌는지
        self.assertEqual(self.count("transactions"), 1)  # 최초 입금 1건만
        self.assertFalse(self.conn.in_transaction)       # 트랜잭션이 정리되었는지


class DailyLimitTests(BankTestCase):
    """1일 이체 한도 테스트."""

    def setUp(self):
        """한도 100,000원인 보내는 계좌(잔액 1,000,000)와 받는 계좌를 준비한다."""
        super().setUp()
        self.a = self.new_account("에이", limit=100_000)
        self.b = self.new_account("비")
        ts.deposit(self.conn, self.a, 1_000_000)
        self.day1 = datetime(2026, 3, 10, 12, 0)

    def test_exactly_at_limit_allowed(self):
        """한도와 정확히 같은 금액(경계값)은 허용된다."""
        ts.transfer(self.conn, self.a, self.b, 100_000, now=self.day1)
        self.assertEqual(self.balance(self.b), 100_000)

    def test_over_limit_rejected(self):
        """한도를 1원이라도 넘으면 거부된다."""
        with self.assertRaises(DailyLimitExceededError):
            ts.transfer(self.conn, self.a, self.b, 100_001, now=self.day1)
        self.assertEqual(self.balance(self.b), 0)

    def test_cumulative_limit_in_one_day(self):
        """같은 날 여러 번 이체하면 누적액으로 한도를 검사한다."""
        ts.transfer(self.conn, self.a, self.b, 60_000, now=self.day1)
        with self.assertRaises(DailyLimitExceededError) as ctx:
            ts.transfer(self.conn, self.a, self.b, 50_000, now=self.day1)
        self.assertIn("남은 한도 40,000원", str(ctx.exception))
        ts.transfer(self.conn, self.a, self.b, 40_000, now=self.day1)  # 남은 한도만큼은 가능

    def test_limit_resets_next_day(self):
        """날짜가 바뀌면 사용액이 0부터 다시 시작한다."""
        ts.transfer(self.conn, self.a, self.b, 100_000, now=self.day1)
        ts.transfer(self.conn, self.a, self.b, 100_000, now=self.day1 + timedelta(days=1))
        self.assertEqual(self.balance(self.b), 200_000)

    def test_withdraw_not_counted_in_limit(self):
        """출금은 이체 한도에 포함되지 않는다."""
        ts.withdraw(self.conn, self.a, 500_000, now=self.day1)
        ts.transfer(self.conn, self.a, self.b, 100_000, now=self.day1)


class HistoryTests(BankTestCase):
    """거래내역 조회 테스트."""

    def test_history_signed_amount_balance_and_counterparty(self):
        """내역은 시간순이고 증감 부호, 거래 후 잔액, 상대 계좌가 정확하다."""
        a, b = self.new_account("에이"), self.new_account("비")
        ts.deposit(self.conn, a, 50_000, "급여")
        ts.transfer(self.conn, a, b, 20_000, "정산")
        ts.withdraw(self.conn, a, 5_000)
        hist = ts.get_history(self.conn, a)
        self.assertEqual([h.signed_amount for h in hist], [50_000, -20_000, -5_000])
        self.assertEqual([h.balance_after for h in hist], [50_000, 30_000, 25_000])
        self.assertEqual([h.counterparty for h in hist], ["SYS-CASH", b, "SYS-CASH"])
        self.assertEqual(ts.get_history(self.conn, b)[0].signed_amount, 20_000)

    def test_history_limit(self):
        """limit 를 주면 최근 N건만 나오고, 0 이하는 거부된다."""
        a = self.new_account()
        for _ in range(5):
            ts.deposit(self.conn, a, 100)
        self.assertEqual(len(ts.get_history(self.conn, a, limit=2)), 2)
        with self.assertRaises(InvalidInputError):
            ts.get_history(self.conn, a, limit=0)


class VerifyAfterOperationsTests(BankTestCase):
    """여러 거래 후에도 원장 불변식이 유지되는지 확인한다."""

    def test_invariants_hold_after_mixed_operations(self):
        """정상/실패 거래를 섞어도 verify 는 전부 통과해야 한다."""
        a, b = self.new_account("에이"), self.new_account("비")
        ts.deposit(self.conn, a, 300_000)
        ts.transfer(self.conn, a, b, 100_000)
        for bad in (lambda: ts.withdraw(self.conn, b, 999_999), lambda: ts.transfer(self.conn, a, b, 5_000_000)):
            with self.assertRaises(Exception):
                bad()
        ts.withdraw(self.conn, b, 40_000)
        self.assertTrue(verify_service.verify_ledger(self.conn).ok)
