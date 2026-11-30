"""tinybank 전용 예외 정의.

목적: 업무 규칙 위반(잔액 부족, 한도 초과 등)을 일반 오류와 구분해 CLI가 친절한 메시지를 낼 수 있게 한다.
역할: 모든 업무 예외는 TinyBankError 를 상속한다.
사용처: tinybank.service.*, tinybank.cli
"""

from __future__ import annotations


class TinyBankError(Exception):
    """모든 업무 예외의 부모 클래스. CLI 는 이 예외만 잡아 메시지를 출력한다."""


class InvalidAmountError(TinyBankError):
    """금액이 양의 정수가 아니거나 허용 범위를 벗어났을 때."""


class InvalidInputError(TinyBankError):
    """계좌 종류, 연월 형식 등 입력값이 올바르지 않을 때."""


class AccountNotFoundError(TinyBankError):
    """계좌번호에 해당하는 계좌가 없을 때."""


class InsufficientFundsError(TinyBankError):
    """출금/이체하려는 금액이 잔액보다 클 때."""


class DailyLimitExceededError(TinyBankError):
    """오늘 누적 이체액이 1일 이체 한도를 넘을 때."""


class LedgerImbalanceError(TinyBankError):
    """전표의 차변 합계와 대변 합계가 다를 때(복식부기 불변식 위반)."""
