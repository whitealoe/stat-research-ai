"""StatResearch AI Streamlit 대시보드 시작 스크립트."""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from stat_research_ai.dashboard.app import main  # noqa: E402


if __name__ == "__main__":
    main()
