"""`python -m tinybank` 진입점. 목적: cli.main() 을 호출하고 종료 코드를 그대로 전달한다."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
