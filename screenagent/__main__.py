"""Screenagent entry point."""

import argparse
import sys

from .providers import AudioClip
from .session import Mode, Session


def run_demo() -> None:
    session = Session()
    clip = AudioClip(b"", "audio/wav")
    providers = session.providers
    transcript = providers.recognizer.transcribe(clip)
    session.select(Mode.AGENT)
    request = session.start_agent(transcript.cleaned)
    if request is None:
        raise RuntimeError("데모 요청을 시작할 수 없습니다.")
    action = providers.model.propose(request.goal, providers.screen.capture())
    session.accept_plan(request, action)
    print(f"원문 예시: {transcript.raw}")
    print(f"정리 결과: {transcript.cleaned}")
    print(session.feedback)


def main() -> int:
    parser = argparse.ArgumentParser(description="Screenagent")
    parser.add_argument("--demo", action="store_true", help="GUI 없이 오프라인 데모를 실행합니다.")
    if parser.parse_args().demo:
        run_demo()
        return 0
    try:
        from .ui import run
    except ModuleNotFoundError as error:
        if error.name != "PySide6":
            raise
        print("조작 막대를 실행하려면 PySide6가 필요합니다. 먼저 --demo를 실행하거나 README 설치 방법을 확인하세요.",
              file=sys.stderr)
        return 2
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
