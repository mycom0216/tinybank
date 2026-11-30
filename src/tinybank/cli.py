"""명령줄 인터페이스(CLI).

목적: argparse 로 서브명령(init/seed/open-account/...)을 받아 서비스 함수를 호출하고 결과를 출력한다.
역할: 입력 파싱과 출력 포맷만 담당한다. 업무 규칙은 service 계층에 있다.
      업무 예외(TinyBankError)는 메시지 한 줄로 출력하고 종료 코드 1을 돌려준다.
종료 코드: 0 정상, 1 업무 오류, 2 verify 검증 실패.
사용처: python main.py <명령> / python -m tinybank <명령> (PYTHONPATH=src)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .db import connect
from .errors import TinyBankError
from .models import Account
from .seed import DEFAULT_SEED_PATH, seed_database
from .service import account_service, interest_service, transaction_service, verify_service

# 기본 DB 위치: 프로젝트 루트/data/tinybank.db  (*.db 는 .gitignore 대상)
DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "tinybank.db"


def won(n: int) -> str:
    """정수를 '1,234원' 형태 문자열로 바꾼다. 인자: n - 금액. 반환: 문자열."""
    return f"{n:,}원"


def build_parser() -> argparse.ArgumentParser:
    """argparse 파서를 만든다. 반환: 모든 서브명령이 등록된 ArgumentParser."""
    p = argparse.ArgumentParser(
        prog="tinybank", description="학습용 모의 은행 (실제 금융 아님, 시뮬레이션)"
    )
    p.add_argument("--db", default=str(DEFAULT_DB), help="DB 파일 경로 (기본: data/tinybank.db)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="DB 스키마 생성(이미 있으면 무시)")

    s = sub.add_parser("seed", help="샘플 데이터 넣기")
    s.add_argument("--file", default=str(DEFAULT_SEED_PATH), help="시드 JSON 경로")

    s = sub.add_parser("open-account", help="계좌 개설")
    s.add_argument("--name", required=True, help="고객 이름")
    s.add_argument("--kind", default="CHECKING", choices=["CHECKING", "SAVINGS"])
    s.add_argument("--limit", type=int, default=account_service.DEFAULT_DAILY_LIMIT, help="1일 이체 한도(원)")
    s.add_argument("--rate-bp", type=int, default=None, help="연이율 bp (100=1%%). 기본: 종류별")

    s = sub.add_parser("accounts", help="계좌 목록")
    s.add_argument("--all", action="store_true", help="시스템 계정 포함")

    for name, help_ in (("deposit", "입금"), ("withdraw", "출금")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("account")
        s.add_argument("amount", type=int)
        s.add_argument("--memo", default="")

    s = sub.add_parser("transfer", help="이체")
    s.add_argument("from_account")
    s.add_argument("to_account")
    s.add_argument("amount", type=int)
    s.add_argument("--memo", default="")

    s = sub.add_parser("balance", help="잔액 조회")
    s.add_argument("account")

    s = sub.add_parser("history", help="거래내역 조회")
    s.add_argument("account")
    s.add_argument("--limit", type=int, default=None, help="최근 N건")

    s = sub.add_parser("set-limit", help="1일 이체 한도 변경")
    s.add_argument("account")
    s.add_argument("limit", type=int)

    s = sub.add_parser("interest", help="월 이자 지급 (예: 2026-01)")
    s.add_argument("year_month")

    sub.add_parser("verify", help="복식부기 원장 불변식 검증")
    return p


def _print_account(acc: Account, name: str = "") -> None:
    """계좌 한 줄 요약을 출력한다. 인자: acc - 계좌, name - 고객 이름(선택)."""
    print(
        f"{acc.account_no}  {acc.kind:<8} {name}  잔액 {won(acc.balance)}  "
        f"1일한도 {won(acc.daily_transfer_limit)}  연이율 {acc.annual_rate_bp / 100:.2f}%"
    )


def run(args: argparse.Namespace) -> int:
    """파싱된 인자에 맞는 명령을 실행한다.

    인자: args - build_parser() 결과. 반환: 종료 코드. 예외: TinyBankError (main 에서 처리).
    """
    conn = connect(args.db)
    try:
        cmd = args.command
        if cmd == "init":
            print(f"DB 준비 완료: {args.db}")
        elif cmd == "seed":
            refs = seed_database(conn, args.file)
            if refs:
                print(f"샘플 데이터 {len(refs)}개 계좌 생성 완료")
            else:
                print("이미 데이터가 있어 시드를 건너뜁니다")
        elif cmd == "open-account":
            acc = account_service.open_account(conn, args.name, args.kind, args.limit, args.rate_bp)
            print("계좌 개설 완료")
            _print_account(acc, args.name)
        elif cmd == "accounts":
            for name, acc in account_service.list_accounts(conn, include_system=args.all):
                _print_account(acc, name)
        elif cmd == "deposit":
            tx = transaction_service.deposit(conn, args.account, args.amount, args.memo)
            print(f"입금 완료 (거래 #{tx}) 잔액 {won(account_service.get_account(conn, args.account).balance)}")
        elif cmd == "withdraw":
            tx = transaction_service.withdraw(conn, args.account, args.amount, args.memo)
            print(f"출금 완료 (거래 #{tx}) 잔액 {won(account_service.get_account(conn, args.account).balance)}")
        elif cmd == "transfer":
            tx = transaction_service.transfer(conn, args.from_account, args.to_account, args.amount, args.memo)
            src = account_service.get_account(conn, args.from_account)
            print(f"이체 완료 (거래 #{tx}) 보낸 계좌 잔액 {won(src.balance)}")
        elif cmd == "balance":
            acc = account_service.get_customer_account(conn, args.account)
            print(f"{acc.account_no} 잔액: {won(acc.balance)}")
        elif cmd == "history":
            items = transaction_service.get_history(conn, args.account, args.limit)
            if not items:
                print("거래내역이 없습니다")
            for it in items:
                print(
                    f"#{it.tx_id:<3} {it.created_at}  {it.tx_type:<8} {it.signed_amount:>+12,}  "
                    f"잔액 {it.balance_after:>12,}  상대 {it.counterparty:<12} {it.memo}"
                )
        elif cmd == "set-limit":
            acc = account_service.set_daily_limit(conn, args.account, args.limit)
            print(f"한도 변경 완료: {acc.account_no} -> {won(acc.daily_transfer_limit)}")
        elif cmd == "interest":
            results = interest_service.run_monthly_interest(conn, args.year_month)
            if not results:
                print("이자 대상 계좌가 없습니다")
            for r in results:
                print(f"{r.account_no}  {r.year_month}  기준잔액 {won(r.base_balance)}  이자 {won(r.interest)}  [{r.status}]")
        elif cmd == "verify":
            report = verify_service.verify_ledger(conn)
            for c in report.checks:
                mark = "OK  " if c.ok else "FAIL"
                print(f"[{mark}] {c.name}" + (f"  - {c.detail}" if c.detail else ""))
            print("결과: " + ("모든 불변식 통과" if report.ok else "불변식 위반 발견"))
            return 0 if report.ok else 2
        return 0
    finally:
        conn.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 진입점. 인자: argv - None 이면 sys.argv. 반환: 종료 코드."""
    # Windows 콘솔의 기본 인코딩(cp949)에서도 한글/기호가 깨지지 않도록 UTF-8 로 맞춘다.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except TinyBankError as e:
        # 업무 규칙 위반은 스택트레이스 대신 한 줄 메시지로 보여준다.
        print(f"오류: {e}", file=sys.stderr)
        return 1
