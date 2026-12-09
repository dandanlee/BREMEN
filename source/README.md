<p align="center"><img src="https://raw.githubusercontent.com/dandanlee/BREMEN/main/assets/bremen.svg" width="100%" alt="BREMEN · 브레멘"></p>

<h1 align="center">한 가지 질문, 서로 다른 관점.</h1>

<p align="center">GPT와 Claude에게 같은 질문을 건네고, 두 답이 갈리는 지점에서 더 좋은 결정을 내리세요.<br>브레멘은 비교부터 토론, 코드 검토까지 한 프로젝트에서 이어가는 데스크톱 앱입니다.</p>

<p align="center"><strong><a href="https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-macOS-Setup.zip">Mac 다운로드</a>　 ·　 <a href="https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-Windows-Setup.zip">Windows 다운로드</a></strong></p>
<p align="center"><a href="#설치와-연결">설치 안내</a>　 ·　 <a href="https://github.com/dandanlee/BREMEN/releases/latest">최신 버전과 변경 사항</a>　 ·　 <a href="LICENSE.md">사용 조건</a></p>

## 왜 브레멘인가

좋은 답인지 판단하기 어려울 때가 있습니다. 같은 모델에 다시 물으면 처음 세운 가정을 그대로 이어가기도 합니다. 다른 모델에 물으려면 프로젝트 배경부터 다시 설명해야 합니다.

브레멘은 **사용자와 나눈 맥락은 이어가고, 서로의 답을 평가하는 과정은 분리합니다.** 각 모델이 먼저 자기 답을 만들고, 의견이 갈리면 근거를 대조합니다. 어떤 답을 채택하고 어디까지 함께 일할지는 사용자가 정합니다.

## 한 프로젝트에서 일하는 네 가지 방법

| 하고 싶은 일 | 브레멘에서는 |
| --- | --- |
| **바로 묻기** | 원하는 모델 하나와 대화합니다. 평소에는 별도의 기획이나 검토 절차를 거치지 않습니다. |
| **답변 비교하기** | 같은 질문에 대한 독립적인 답을 나란히 봅니다. 하나를 채택하거나 두 답을 모두 참고해 다음 질문을 이어갑니다. |
| **의견을 좁히기** | 두 모델이 각자 제안하고 작성자 이름을 가린 채 서로의 근거와 약점을 검토합니다. 분리된 검토 과정을 거쳐 최종안을 만듭니다. |
| **코드 교차 검토하기** | 한 모델이 구현한 변경을 다른 모델이 읽고 확인합니다. 구현과 검토를 구분해 수정할 부분과 검증 결과를 살펴볼 수 있습니다. |

<img src="https://raw.githubusercontent.com/dandanlee/BREMEN/main/assets/compare.png" width="100%" alt="브레멘의 답변 비교 화면. GPT와 Claude의 제안을 나란히 읽고 각각 채택하거나 모두 참고할 수 있습니다.">

*답변 비교 기능을 보여 주는 예시 화면입니다.*

## 예를 들어, 첫 제품을 기획한다면

**“고객 문의를 자동화한다면 어디부터 시작할까?”**

1. **대화**에서 고객이 반복해서 묻는 질문과 팀이 쓸 수 있는 시간을 정리합니다.
2. **기획**에서 두 모델에 각각 제안하게 합니다. 한쪽은 자동 발송을, 다른 쪽은 답변 초안 작성을 제안했다면 오발송 위험과 절약할 시간을 놓고 토론시킵니다.
3. **개발**에서 채택한 방향으로 구현합니다. 상대 모델에게 예외 처리와 누락된 테스트를 확인하게 합니다.
4. **자료 제작**에서 같은 프로젝트의 결정과 결과를 바탕으로 팀이 쓸 운영 안내서를 만듭니다.

필요한 단계만 골라 쓸 수 있습니다. 모델이 서로 검토해도 오류가 남을 수 있으므로 중요한 결정은 근거와 실제 실행 결과를 함께 확인하세요.

## 내 계정과 자료는 어떻게 쓰이나요?

- **기존 구독을 연결합니다.** 브레멘은 별도 API 결제로 자동 전환하지 않습니다. 구독 잔여량이나 추가 사용 차단 여부를 확인할 수 없으면 실행을 보류할 수 있습니다. 각 서비스에서도 추가 과금 설정을 확인하세요.
- **참여하는 모델만 사용합니다.** 비교와 토론은 참여한 각 계정의 구독 사용량을 씁니다. 여러 차례 검토하면 사용량이 늘어납니다.
- **프로젝트 기록은 내 컴퓨터에 저장합니다.** 선택한 모델에 요청과 허용한 자료가 전송되며, 상호 검토에는 상대의 답도 전달됩니다. 민감한 자료를 연결하기 전에 참여 계정과 폴더 권한을 확인하세요.

## 설치와 연결

| 환경 | 설치 방법 |
| --- | --- |
| [macOS 12 이상](https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-macOS-Setup.zip) · Apple Silicon 및 Intel | ZIP을 모두 풀고 `Install.command`를 실행합니다. |
| [Windows 10·11](https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-Windows-Setup.zip) · x64 | ZIP을 모두 풀고 `Install.cmd`를 실행합니다. [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)이 필요합니다. |

설치 파일을 고르기 어렵다면 [기기별 설치 안내](https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-Install.html)를 받아 브라우저에서 여세요. GitHub의 **Code → Download ZIP**과 **Source code**는 소스 열람용입니다. 설치할 때는 위의 운영체제별 파일을 선택하세요.

1. 사용할 서비스의 [Codex CLI](https://developers.openai.com/codex/cli/) 또는 [Claude Code](https://code.claude.com/docs/en/setup)를 설치하고 구독 계정으로 로그인합니다.
2. **BREMEN → 계정 연결**에서 계정을 확인합니다. 한 계정으로 시작할 수 있습니다. 모델 간 비교와 토론에는 사용 가능한 두 계정이 필요합니다.
3. 프로젝트를 만들고 첫 질문을 입력하세요. **단독**으로 시작하거나 **답변 비교** 또는 **토론**을 선택하세요.

**업데이트**　BREMEN을 열면 새 정식 버전을 확인합니다. **업데이트 설치**를 선택해야 내려받습니다. **나중에**를 누르면 현재 버전을 계속 씁니다. 설치 확인 창이 없는 구형 실행기는 최신 설치 파일을 한 번 직접 실행하세요.

<details>
<summary>설치 전 확인할 사항과 지원 범위</summary>

- Mac은 로컬 서명 상태이며 Apple 공증 전입니다. Windows는 배포자 서명 전입니다. 보안 경고가 나타날 수 있습니다. [공식 배포 파일과 검증 정보](https://github.com/dandanlee/BREMEN/releases/latest)를 확인하세요. 조직의 기기 정책도 따라주세요.
- Windows는 초기 지원입니다. Mac의 내장 터미널, 화면 캡처, 일부 PDF 처리와 격리 실행 기능에는 차이가 있습니다. Windows ARM 실기기는 검증하지 않았습니다.
- Gemini는 구독 조건을 확인할 수 있을 때만 선택할 수 있으며 실제 구독 실행은 검증 전입니다. Cursor는 로그인만 지원합니다.

</details>

## 운영 소스와 사용 권리

[최신 운영 소스 살펴보기](https://github.com/dandanlee/BREMEN/blob/main/source/BUILD.md) · 공개 범위는 정식 배포판의 코드와 테스트입니다.

공식 앱을 내려받아 개인 및 조직 업무에 사용할 수 있습니다. 브레멘 자체 코드와 디자인의 재사용·수정·재배포 권리는 제작자가 보유합니다. 다른 사람에게는 이 페이지를 공유해 주세요.

[사용 조건](https://github.com/dandanlee/BREMEN/blob/main/LICENSE.md) · [외부 구성 요소](https://github.com/dandanlee/BREMEN/blob/main/THIRD_PARTY.md) · [취약점 비공개 신고](https://github.com/dandanlee/BREMEN/security/advisories/new)

© 2026 dandanlee · BREMEN
