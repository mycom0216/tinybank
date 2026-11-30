"""테스트 공용 도우미.

목적: src/ 를 import 경로에 넣고, 테스트마다 깨끗한 메모리 DB 와 계좌를 만들어 준다.
사용처: tests/test_*.py (python -m unittest discover -s tests 로 실행하면 이 폴더가 경로에 잡힌다)
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tinybank.db import connect  # noqa: E402
from tinybank.service import account_service  # noqa: E402


class BankTestCase(unittest.TestCase):
    """각 테스트 전에 새 메모리 DB 를 만들고 끝나면 닫는 베이스 클래스."""

    def setUp(self) -> None:
        """메모리 DB 연결 생성(스키마 자동 생성 포함)."""
        self.conn = connect(":memory:")

    def tearDown(self) -> None:
        """연결을 닫는다."""
        self.conn.close()

    def new_account(self, name="테스터", kind="CHECKING", limit=1_000_000, rate=None) -> str:
        """계좌를 하나 개설하고 계좌번호를 돌려준다.

        인자: name - 고객 이름, kind - 종류, limit - 1일 한도, rate - 연이율 bp(None=기본).
        반환: 계좌번호 문자열.
        """
        return account_service.open_account(self.conn, name, kind, limit, rate).account_no

    def balance(self, account_no: str) -> int:
        """계좌 잔액을 돌려준다. 인자: account_no. 반환: 원 단위 정수."""
        return account_service.get_account(self.conn, account_no).balance

    def count(self, table: str) -> int:
        """테이블의 행 수를 돌려준다. 인자: table - 테이블 이름(테스트 코드에서만 쓰는 고정 문자열)."""
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
