"""계좌 개설·조회·한도 설정 테스트 (FR-001 ~ FR-005 관련)."""

import support  # noqa: F401  (경로 설정)
from support import BankTestCase

from tinybank.errors import AccountNotFoundError, InvalidAmountError, InvalidInputError
from tinybank.service import account_service


class AccountTests(BankTestCase):
    """계좌 서비스 테스트 모음."""

    def test_system_accounts_seeded(self):
        """스키마 초기화만으로 SYS-CASH, SYS-INTEREST 가 존재한다."""
        accs = account_service.list_accounts(self.conn, include_system=True)
        self.assertEqual({a.account_no for _, a in accs}, {"SYS-CASH", "SYS-INTEREST"})

    def test_open_account_defaults(self):
        """입출금 계좌는 이율 0%, 적금은 연 2%(200bp)가 기본이다."""
        chk = account_service.get_account(self.conn, self.new_account("가", "CHECKING"))
        sav = account_service.get_account(self.conn, self.new_account("가", "SAVINGS"))
        self.assertEqual((chk.annual_rate_bp, sav.annual_rate_bp), (0, 200))
        self.assertEqual(chk.balance, 0)
        self.assertEqual(chk.daily_transfer_limit, 1_000_000)

    def test_account_numbers_unique_and_customer_reused(self):
        """같은 이름이면 고객은 재사용하고, 계좌번호는 항상 다르다."""
        a = self.new_account("홍길동")
        b = self.new_account("홍길동")
        self.assertNotEqual(a, b)
        self.assertEqual(self.count("customers"), 1)

    def test_open_account_validation(self):
        """빈 이름, 잘못된 종류, 음수 한도/이율은 거부된다."""
        with self.assertRaises(InvalidInputError):
            account_service.open_account(self.conn, "  ")
        with self.assertRaises(InvalidInputError):
            account_service.open_account(self.conn, "가", "GOLD")
        with self.assertRaises(InvalidAmountError):
            account_service.open_account(self.conn, "가", daily_limit=-1)
        with self.assertRaises(InvalidAmountError):
            account_service.open_account(self.conn, "가", annual_rate_bp=-5)
        self.assertEqual(self.count("customers"), 0)  # 실패한 개설은 고객도 남기지 않는다(롤백)

    def test_get_account_not_found_and_system_hidden(self):
        """없는 계좌와 시스템 계좌는 고객 조회에서 AccountNotFoundError."""
        with self.assertRaises(AccountNotFoundError):
            account_service.get_account(self.conn, "999")
        with self.assertRaises(AccountNotFoundError):
            account_service.get_customer_account(self.conn, "SYS-CASH")

    def test_set_daily_limit(self):
        """한도 변경이 반영되고 음수는 거부된다."""
        no = self.new_account()
        acc = account_service.set_daily_limit(self.conn, no, 50_000)
        self.assertEqual(acc.daily_transfer_limit, 50_000)
        with self.assertRaises(InvalidAmountError):
            account_service.set_daily_limit(self.conn, no, -1)
