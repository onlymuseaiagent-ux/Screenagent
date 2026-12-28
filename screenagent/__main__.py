"""Screenagent entry point."""

import argparse

from .providers import AudioClip, demo_providers


def run_demo() -> None:
    providers = demo_providers()
    screen = providers.screen.capture()
    transcript = providers.recognizer.transcribe(AudioClip(b"", "audio/wav"))
    action = providers.model.propose(transcript.cleaned, screen)
    result = providers.desktop.execute(action)
    providers.voice.speak(result)
    print(f"원문 예시: {transcript.raw}")
    print(f"정리 결과: {transcript.cleaned}")
    print(result)


def main() -> int:
    parser = argparse.ArgumentParser(description="Screenagent")
    parser.add_argument("--demo", action="store_true", required=True)
    parser.parse_args()
    run_demo()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
