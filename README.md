# flow-runner

본인 구글 계정으로 로그인한 [Google Flow](https://flow.google.com) 화면에서 그림과 영상을 만들고, 원본 파일을 내 컴퓨터에 저장하는 윈도우용 프로그램입니다. 명령을 여러 개 걸어 두면 들어온 차례로 하나씩 만듭니다.

## 하는 일과 하지 않는 일
- 그림: 프롬프트와 참조 그림으로 한 장씩 만들고 원본을 받습니다. 설정 창에 적힌 크레딧이 0이 아니면 보내지 않습니다.
- 영상: Veo 3.1 Lite로 8초 한 편을 만듭니다(한 편 10크레딧). 첫 장면과 끝 장면 그림을 지정할 수 있습니다. 설정 창에 적힌 크레딧이 10이 아니면 보내지 않습니다.
- 영상을 보낸 뒤에 문제가 생기면 받기만 다시 하고, 새로 만들지 않습니다. 크레딧이 두 번 나가지 않게 하기 위해서입니다.
- 사용량 한도에 닿으면 몇 시간 쉬었다가 이어 갑니다. Flow가 «비정상적인 활동»이라며 만들기를 거절하면 3분 쉬고, 세 번 잇따르면 3시간 쉽니다. 한도나 거절을 피하는 기능은 없습니다.
- 비밀번호를 묻거나 저장하지 않습니다. 로그인은 사용자가 브라우저에서 직접 합니다.
- 그림을 처음 올릴 때 Flow가 묻는 «이 이미지를 사용할 권리» 창에서 «동의»를 대신 누릅니다. 사용할 권리가 있는 그림만 넣으세요.

Google이 만들거나 보증한 프로그램이 아닙니다. 본인 계정에서 Google의 약관을 확인하고 사용하세요. Flow 화면이 바뀌면 고칠 때까지 작동하지 않을 수 있습니다.

## 설치
윈도우 10 이상, 크롬, 파이썬 3.12가 필요합니다. Flow의 화면 언어는 변경하지 않아도 됩니다. 이 도구가 여는 탭만 한국어로 표시되고, 구글 계정의 언어 설정은 그대로입니다.

```
pip install -r requirements.txt
python flow_set.py login
```

`login`이 연 창에서 구글에 로그인한 뒤 창을 모두 닫으세요. 로그인 정보는 `%LOCALAPPDATA%\flow-runner\flow-chrome`에 크롬이 저장합니다. 이 방법은 실제 구글 계정으로 끝까지 확인하지 않았습니다. 확인한 방법은 이미 로그인된 브라우저에 붙어 쓰는 것입니다(아래 «다른 프로그램에서 쓰기»).

## 사용
```
python flow_set.py image out.png "a red house on a hill" --aspect 9:16 --ref style.png
python flow_set.py video out.mp4 "the camera slowly moves in" --first out.png
```

| 그림 모델(`--model`) | Flow에서의 이름 |
|---|---|
| `pro` | Nano Banana 3 |
| `flash`(기본) | Nano Banana 2.1 |
| `lite` | Nano Banana 2 Lite |

## 다른 프로그램에서 쓰기
`%LOCALAPPDATA%\flow-runner\jobs`에 `{시각(밀리초)}_image.json` 또는 `{시각}_video.json`을 넣고 `python local_queue.py serve`를 실행합니다. 결과는 같은 이름의 `.result.json`에 적힙니다.

```json
{"cmd": "image", "engine": "flow", "prompt": "a red house", "out": "C:\\work\\s01.png", "aspect": "9:16", "refs": []}
```

이미 떠 있는 브라우저에 붙여 쓰려면 `site_tab`을 `flow`로 정하고, 환경변수 `FLOW_RUNNER_APP_TAB`에 접속 파일(`{"url": "http://127.0.0.1:포트", "tokens": {"make": "토큰"}, "upload": "올릴 파일을 둘 폴더"}`)의 경로를 적습니다.

설정은 `%LOCALAPPDATA%\flow-runner\config.json`에 적습니다. 쓸 수 있는 이름은 `studio_paths.py`에 있습니다.
