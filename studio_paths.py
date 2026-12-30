"""설정: 환경변수 → %LOCALAPPDATA%\\flow-runner\\config.json → 기본값. 다른 프로그램에 붙여 쓸 때는 그 프로그램이 같은 이름의 모듈로 바꿔 끼울 수 있다."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("FLOW_RUNNER_HOME") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "flow-runner")
KEYS = {
    "flow_account": "Flow를 쓸 구글 계정 메일(비우면 브라우저에 로그인된 계정)",
    "site_tab": "flow라고 적으면 새 크롬을 띄우지 않고 FLOW_RUNNER_APP_TAB의 브라우저에 붙는다",
}


def state(*parts):
    return os.path.join(HOME, *parts)


def jobs_dir():
    return os.environ.get("FLOW_RUNNER_JOBS") or state("jobs")


def value(key, default=None):
    v = os.environ.get("FLOW_RUNNER_" + key.upper())
    if not v and os.path.isfile(state("config.json")):
        with open(state("config.json"), encoding="utf-8-sig") as f:
            d = json.load(f)
        bad = sorted(set(d) - set(KEYS))
        if bad:
            raise ValueError("config.json에 모르는 이름이 있습니다: %s(쓸 수 있는 이름: %s)" % (", ".join(bad), ", ".join(KEYS)))
        v = d.get(key)
    return default if v in (None, "") else v


def private(key, default=None):
    return default


def sets():
    return [("flow_set", HERE)]


def site():
    return True


def site_tools():
    return False
