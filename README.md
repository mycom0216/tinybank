# tinybank

학습용 **모의 은행 계좌·이체 시스템**입니다. 계좌 개설, 입금/출금/이체를 DB 트랜잭션으로 원자적으로 처리하고, 잔액 부족·1일 이체 한도를 검증하며, 월 이자 계산과 복식부기 원장(ledger) 불변식 검증을 제공합니다.

> **중요: 이 프로젝트는 시뮬레이션입니다.** 실제 금융 서비스가 아니며 실제 돈, 실명 확인, 인증, 보안·규제 요건과 무관합니다. 실제 개인정보나 실제 계좌 정보를 입력하지 마세요. 샘플 데이터의 이름과 계좌는 모두 가상입니다.

## 특징
* Python 3.10+ **표준 라이브러리만** 사용 (`sqlite3`, `argparse`, `dataclasses`, `unittest`)
* 모든 돈의 이동이 단일 관문(`ledger.post_transaction`)을 지나는 **복식부기 원장**
* `BEGIN IMMEDIATE` 기반 **원자적 트랜잭션** (중간 실패 시 전체 롤백)
* 잔액 부족, 1일 이체 한도, 금액 형식 검증
* 월 이자 계산(원 미만 버림, 같은 달 중복 지급 방지)
* `verify` 명령: 차변합 = 대변합, 잔액 재계산 등 5가지 불변식 검증
* 원장은 트리거로 수정/삭제 차단 (append-only)
* 테이블 6개: `customers`, `accounts`, `transactions`, `ledger_entries`, `daily_transfer_usage`, `interest_runs`

## 설치 / 실행
외부 패키지 설치가 필요 없습니다. Python 3.10 이상만 있으면 됩니다.

```bash
python main.py init                  # DB 생성 (기본 위치: data/tinybank.db)
python main.py seed                  # 가상 샘플 데이터 입력
python main.py --help
```

패키지 방식으로도 실행할 수 있습니다.
```bash
# Windows PowerShell:  $env:PYTHONPATH="src"; python -m tinybank accounts
PYTHONPATH=src python -m tinybank accounts
```

다른 DB 파일을 쓰려면 `--db 경로` 옵션을 맨 앞에 붙입니다. (예: `python main.py --db my.db init`)

### 테스트
```bash
python -m unittest discover -s tests
```
실행 결과: `Ran 41 tests ... OK`

## 명령어
| 명령 | 설명 | 예시 |
|------|------|------|
| `init` | 스키마 생성(이미 있으면 무시) | `python main.py init` |
| `seed` | 샘플 데이터 입력(이미 있으면 건너뜀) | `python main.py seed` |
| `open-account` | 계좌 개설 | `python main.py open-account --name 최네모 --kind SAVINGS --limit 500000` |
| `accounts` | 계좌 목록 (`--all` 은 시스템 계정 포함) | `python main.py accounts` |
| `deposit` | 입금 | `python main.py deposit 110-000003 50000 --memo 용돈` |
| `withdraw` | 출금 | `python main.py withdraw 110-000003 10000` |
| `transfer` | 이체 | `python main.py transfer 110-000003 110-000005 300000 --memo 생활비` |
| `balance` | 잔액 조회 | `python main.py balance 110-000003` |
| `history` | 거래내역 (`--limit N`) | `python main.py history 110-000003` |
| `set-limit` | 1일 이체 한도 변경 | `python main.py set-limit 110-000003 2000000` |
| `interest` | 월 이자 지급 | `python main.py interest 2026-01` |
| `verify` | 복식부기 불변식 검증 | `python main.py verify` |

종료 코드: `0` 정상 / `1` 업무 오류(잔액 부족 등) / `2` verify 검증 실패

## 실행 예시 (실제 출력)
`seed` 후 아래 순서로 실행한 결과입니다. (시각은 실행 시점에 따라 다릅니다)

```text
$ python main.py seed
샘플 데이터 4개 계좌 생성 완료

$ python main.py accounts
110-000003  CHECKING 김하나  잔액 1,300,000원  1일한도 1,000,000원  연이율 0.00%
110-000004  SAVINGS  김하나  잔액 2,000,000원  1일한도 500,000원  연이율 2.00%
110-000005  CHECKING 이두리  잔액 900,000원  1일한도 2,000,000원  연이율 0.00%
110-000006  SAVINGS  박세모  잔액 1,300,000원  1일한도 300,000원  연이율 3.50%

$ python main.py withdraw 110-000007 1
오류: 잔액 부족: 110-000007 잔액 0원, 요청 1원            (종료코드 1)

$ python main.py transfer 110-000003 110-000005 900000
오류: 1일 이체 한도 초과: 한도 1,000,000원, 오늘 사용 200,000원, 남은 한도 800,000원, 요청 900,000원

$ python main.py set-limit 110-000003 2000000
한도 변경 완료: 110-000003 -> 2,000,000원

$ python main.py transfer 110-000003 110-000005 300000 --memo 생활비
이체 완료 (거래 #8) 보낸 계좌 잔액 1,050,000원

$ python main.py history 110-000003
#1   2026-11-30T13:27:35  DEPOSIT    +1,500,000  잔액    1,500,000  상대 SYS-CASH     급여
#5   2026-11-30T13:27:35  TRANSFER     -200,000  잔액    1,300,000  상대 110-000005   점심값 정산
#7   2026-11-30T13:27:46  DEPOSIT       +50,000  잔액    1,350,000  상대 SYS-CASH     용돈
#8   2026-11-30T13:28:09  TRANSFER     -300,000  잔액    1,050,000  상대 110-000005   생활비

$ python main.py interest 2026-01
110-000004  2026-01  기준잔액 2,000,000원  이자 3,333원  [PAID]
110-000006  2026-01  기준잔액 1,300,000원  이자 3,791원  [PAID]
110-000007  2026-01  기준잔액 0원  이자 0원  [ZERO]

$ python main.py verify
[OK  ] 전표별 차변==대변
[OK  ] 전체 차변합==대변합  - 차변 6,157,124 / 대변 6,157,124
[OK  ] 계좌 잔액==원장 재계산
[OK  ] 고객 잔액 >= 0
[OK  ] 1일 이체 사용액 집계 일치
결과: 모든 불변식 통과
```

## 폴더 구조
```text
tinybank/
├── main.py                      # 실행 진입점 (python main.py <명령>)
├── README.md / LICENSE / .gitignore
├── data/
│   └── seed.json                # 가상 샘플 데이터 (DB 파일은 여기에 생성되며 git 제외)
├── docs/                        # 설계 문서 (아래 목록)
├── src/tinybank/
│   ├── __main__.py              # python -m tinybank
│   ├── cli.py                   # argparse 명령 처리 / 출력
│   ├── models.py                # dataclass 모델, 코드값 상수
│   ├── errors.py                # 업무 예외
│   ├── seed.py                  # 샘플 데이터 시드
│   ├── db/
│   │   ├── schema.sql           # 테이블/인덱스/트리거 정의
│   │   └── connection.py        # connect, init_schema, transaction
│   └── service/
│       ├── ledger.py            # 복식부기 기록 단일 관문
│       ├── account_service.py   # 계좌 개설/조회/한도
│       ├── transaction_service.py  # 입금/출금/이체/내역
│       ├── interest_service.py  # 월 이자
│       └── verify_service.py    # 원장 불변식 검증
└── tests/                       # unittest 41개
```

## 문서
1. [요구사항 분석서](docs/01-요구사항분석서.md)
2. [요구사항 명세서](docs/02-요구사항명세서.md)
3. [데이터 정의서 (ERD 포함)](docs/03-데이터정의서.md)
4. [순서도](docs/04-순서도.md)
5. [포트폴리오](docs/05-포트폴리오.md)

## 알려진 한계
* 단일 사용자 CLI이며 인증/권한이 없습니다.
* 이자는 "실행 시점 잔액" 기준 월 이자로, 실무의 일별 평균잔액 방식이 아닙니다.
* 고객은 이름으로 식별(이름 UNIQUE)하는 학습용 단순화가 적용되어 있습니다.
* 정정 거래(취소/환불) 명령은 아직 없습니다. (원장은 append-only 이므로 향후 반대 거래로 구현 예정)

## 라이선스
MIT
