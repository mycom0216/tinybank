"""CLI 및 시드 통합 테스트 (FR-021, FR-022). 임시 폴더의 DB 파일로 실제 명령을 실행한다."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401

from tinybank.cli import main


def run_cli(db: str, *argv: str):
    """CLI 를 실행하고 (종료코드, stdout, stderr) 를 돌려준다. 인자: db - DB 경로, argv - 명령 인자들."""
    out, err = io.StringIO(), io.StringIO()
    # main() 이 reconfigure 를 시도하므로 StringIO 로 바꿔치기한 상태에서도 안전해야 한다.
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["--db", db, *argv])
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    """CLI 통합 테스트."""

    def setUp(self):
        """임시 폴더와 DB 경로를 만든다."""
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        """임시 폴더를 지운다."""
        self.tmp.cleanup()

    def test_full_flow(self):
        """개설 -> 입금 -> 이체 -> 내역 -> verify 흐름이 종료코드 0 으로 동작한다."""
        run_cli(self.db, "open-account", "--name", "가")
        run_cli(self.db, "open-account", "--name", "나")
        self.assertEqual(run_cli(self.db, "deposit", "110-000003", "50000")[0], 0)
        code, out, _ = run_cli(self.db, "transfer", "110-000003", "110-000004", "20000")
        self.assertEqual(code, 0)
        self.assertIn("30,000원", out)
        self.assertIn("-20,000", run_cli(self.db, "history", "110-000003")[1])
        code, out, _ = run_cli(self.db, "verify")
        self.assertEqual(code, 0)
        self.assertIn("모든 불변식 통과", out)

    def test_business_error_exit_code_1(self):
        """업무 오류는 종료코드 1 과 한국어 메시지(stderr)를 낸다."""
        run_cli(self.db, "open-account", "--name", "가")
        code, _, err = run_cli(self.db, "withdraw", "110-000003", "1")
        self.assertEqual(code, 1)
        self.assertIn("잔액 부족", err)

    def test_seed_is_idempotent(self):
        """seed 를 두 번 실행해도 두 번째는 건너뛰며, 시드 후 verify 가 통과한다."""
        self.assertIn("생성 완료", run_cli(self.db, "seed")[1])
        self.assertIn("건너뜁니다", run_cli(self.db, "seed")[1])
        self.assertEqual(run_cli(self.db, "verify")[0], 0)

    def test_interest_command(self):
        """seed 후 interest 명령이 PAID 를 출력하고 재실행은 SKIPPED 가 된다."""
        run_cli(self.db, "seed")
        self.assertIn("[PAID]", run_cli(self.db, "interest", "2026-01")[1])
        self.assertIn("[SKIPPED]", run_cli(self.db, "interest", "2026-01")[1])


if __name__ == "__main__":
    unittest.main()
