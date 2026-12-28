# Screenagent

Screenagent는 Windows 10·11용 화면 에이전트와 음성 받아쓰기 앱입니다. 현재 0·1단계에서 독립적으로 실행되는 조작 막대, 단축키 설정, 가상 공급자를 제공합니다. 대상은 Windows 10 22H2와 Windows 11 x64입니다.

## 패키지 없이 사용

프로젝트 폴더에서 Python 3.12로 실행합니다. 텍스트와 가상 화면 샘플로 실행 흐름을 보여줍니다.

    python -m screenagent --demo
    python -m unittest discover -s tests -v

## Windows 조작 막대 사용

Python 3.12 x64가 설치된 Windows의 프로젝트 폴더에서 다음을 실행합니다. 설치가 필요한 경우 승인받은 [Python](https://www.python.org/downloads/windows/)과 [PySide6](https://pypi.org/project/PySide6/)를 사용합니다.

    py -3.12 -m venv .venv
    .venv\Scripts\python.exe -m pip install PySide6==6.8.3
    .venv\Scripts\python.exe -m screenagent

- **받아쓰기:** 시작과 종료를 누르거나 기본 키인 **Caps Lock을 빠르게 두 번** 눌러 예시 원문과 정리 결과를 봅니다. 이 단계에서 실제 마이크는 켜지지 않습니다.
- **에이전트:** 에이전트 탭에 예시 목표를 입력하고 실행합니다. 결과를 기다리는 동안 일시정지, 재개, 즉시 중단을 확인할 수 있습니다. 기본 중단 키는 **Ctrl+F10**입니다.
- **단축키 설정:** 받아쓰기와 즉시 중단의 키를 따로 변경할 수 있습니다. Space, Caps Lock, Shift, Ctrl은 단독으로 한 번 또는 두 번 누를 수 있습니다. Space와 문자·기능 키는 Ctrl·Shift·Alt와 조합할 수 있습니다. Shift·Ctrl을 다른 키와 함께 사용하면 단독 단축키로 처리하지 않습니다.
- 단독 키는 OS에도 그대로 전달됩니다. Space는 공백을 입력하고 Caps Lock은 원래 대소문자 기능을 유지합니다. 타이핑 중 단축키가 실행되는 것을 줄이려면 두 번 누르기나 조합키를 선택하세요. 조합키 등록에 실패하면 막대에 알림이 뜨고 화면 버튼을 계속 사용할 수 있습니다.

## 구성과 현재 검증 범위

화면 캡처, 음성 인식, 모델, 데스크톱 조작, 음성 출력은 독립 인터페이스로 분리했습니다. 이 버전에서 연결되는 공급자는 모두 가상 구현입니다. 실제 마이크, 화면 캡처, 외부 모델, 텍스트 삽입, 마우스 조작은 이후 단계에서 연결합니다. 단축키 설정만 Windows의 앱 설정에 보관합니다.

Linux의 오프라인 테스트는 명령 데모, 모드 전환, 일시정지와 재개, 중단 뒤 늦은 응답 차단, 단독 키와 조합 구분을 확인합니다. Windows 10에서는 조작 막대, 전역 단축키가 다른 앱에서 작동하는지, 단독 키가 일반 입력을 방해하지 않는지 확인해야 합니다. Windows GUI와 단축키는 이번 Linux 환경에서 실행 검증하지 않았습니다.
