"""프로젝트 루트 실행 스크립트: `python main.py <명령>`.

목적: 패키지를 설치하지 않고도 src/ 를 import 경로에 추가해 CLI 를 실행한다.
사용처: README 의 실행 예시.
"""

import sys
from pathlib import Path

# src/ 폴더를 import 경로 맨 앞에 추가 (설치 없이 `import tinybank` 가 되게 함)
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from tinybank.cli import main  # noqa: E402  (경로 설정 후에 import 해야 하므로)

if __name__ == "__main__":
    sys.exit(main())
