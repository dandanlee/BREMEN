# BREMEN 운영 소스

이 폴더에는 현재 배포에 사용하는 앱, 설치기, 업데이트 확인 코드와 테스트가 있습니다. 설치하려면 [기존 설치 안내](https://github.com/dandanlee/BREMEN#readme)와 [공식 설치 파일](https://github.com/dandanlee/BREMEN/releases/latest)을 이용하세요. 각 릴리스의 태그에서 그 버전의 파일을 확인할 수 있습니다. 소스 공개는 2.42.0부터 시작했습니다.

## 구조

| 위치 | 내용 |
| --- | --- |
| office | 대화 맥락, 모델 연결, 답변 비교, 협업과 검증, 실행 앱 패키징 |
| ui | 공통 화면과 상호작용 |
| mac | macOS 창과 로컬 실행 기능 |
| install.py, release | 설치, 사용자 선택 업데이트, Windows 창, 플랫폼별 패키지 생성과 검사 |
| tests | 회귀 검사와 테스트용 예시 |

공식 설치판은 각 운영체제에서 별도로 만듭니다. release/build.py가 release/runtime.json에 고정한 실행 환경의 지문을 확인하고 macOS에서는 Swift와 WebKit, Windows에서는 .NET과 WebView2로 앱을 구성합니다. release/package_test.py는 설치와 실행 앱 내보내기를 검사합니다. 배포 승인, 서명 관리, 저장소 운영 절차와 개인 작업 기록은 공개 대상에서 제외합니다.

## 소스 열람과 사용

BREMEN 고유 코드와 디자인의 권리자는 dandanlee입니다. 공개된 소스를 열람할 수 있으며 공식 배포본을 개인 및 조직 업무에 사용할 수 있습니다. 코드 재사용, 수정, 재배포와 파생물 제작에는 사전 서면 허가가 필요합니다. 법령, GitHub 약관 및 외부 구성 요소의 별도 허용 범위는 유지됩니다. [사용 조건](LICENSE.md)과 [외부 구성 요소](THIRD_PARTY.md)를 확인하세요.
