"""프로젝트 가상환경에서 Ollama 초록 분석을 실행하는 편의 스크립트."""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from stat_research_ai.analysis.summarizer import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
