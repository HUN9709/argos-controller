"""Pure recipe lifecycle. No broker clients, credentials, or execution permissions."""
import re
from uuid import uuid4


def require(ok, message="레시피 설정과 대상을 다시 확인하세요."):
    if not ok:
        raise ValueError(message)


def select(rows, key, *, archived=False):
    match = next((row for row in rows if row["id"] == key), None)
    require(match and (archived or not match.get("archived")), "대상이 삭제되었거나 변경됐습니다.")
    return match


def check_fields(body, required, optional=""):
    fields = {"action", "request_id", "revision", *required.split()}
    require(fields <= body.keys() <= fields.union(optional.split()), "허용되지 않은 요청 항목입니다.")


def make_recipe(rows, themes, body, validate):
    check_fields(body, "name theme_id market interval policy_id overrides", "base_id")
    name, market, custom = body["name"], body["market"], body["overrides"]
    require(type(name) is str and re.fullmatch(r"[가-힣a-zA-Z0-9 ._()·\-]{1,32}", name)
            and name.strip() and not re.search(r"[0-9]{8}|[a-z0-9]{16}|(?:sk-|ghp_)", name, re.I),
            "레시피 이름에 계좌번호나 인증 정보를 넣지 마세요.")
    theme = select(themes, body["theme_id"])
    require(market in ("US", "KR") and type(custom) is dict)
    symbols = [s for s in theme["symbols"] if s.startswith(market + ":")]
    require(symbols and custom.keys() <= set(symbols), "테마에서 선택한 시장과 개별 설정 종목을 확인하세요.")
    for config in [body, *custom.values()]:
        require(type(config) is dict and (config is body or set(config) == {"interval","policy_id"}))
        require(type(config["interval"]) is int and config["interval"] in (1, 5, 15)
                and type(config["policy_id"]) is str and 0 < len(config["policy_id"]) <= 160)
        validate(config["policy_id"], market, config["interval"])
    version = 1
    family = "r-" + uuid4().hex
    if body.get("base_id"):
        base = select(rows, body["base_id"])
        require(base["latest"], "최신 버전을 기준으로 수정하세요. 이전 버전은 복제할 수 있습니다.")
        base["latest"] = False
        family, n = base["id"].split("@")
        version = int(n) + 1
    return dict(id=f"{family}@{version}", name=name.strip(), theme_id=theme["id"], market=market,
                symbols=symbols, interval=body["interval"], policy_id=body["policy_id"],
                overrides=custom, latest=True, archived=False)


def start(recipe, account, body, stamp):
    check_fields(body, "recipe_id account_id symbols capital cost_bps")
    require(account["available"], account["reason"])
    require(account["market"] == recipe["market"], "계좌와 레시피의 시장이 다릅니다.")
    symbols = body["symbols"]
    require(type(symbols) is list and 1 <= len(symbols) <= 20 and all(type(s) is str for s in symbols)
            and len(set(symbols)) == len(symbols) and set(symbols) <= set(recipe["symbols"]),
            "선택한 시장의 테마 내 종목을 중복 없이 선택하세요.")
    require(type(body["capital"]) is int and 100 <= body["capital"] <= 10**9
            and type(body["cost_bps"]) is int and 0 <= body["cost_bps"] <= 1000,
            "초기 연구 자금과 왕복 비용을 확인하세요.")
    return dict(id="obs-" + uuid4().hex, name=recipe["name"], recipe_id=recipe["id"],
                account_id=account["id"], binding=account["binding"], provider=account["provider"],
                symbols=sorted(symbols), status="running", capital=body["capital"], cost_bps=body["cost_bps"],
                generation=1, results=[], reason="", updated_at=stamp, archived=False)


def running(rows):
    reasons = {}
    for row in rows:
        if row["status"] == "running" and not row["archived"]:
            for symbol in row["symbols"]:
                reasons.setdefault(symbol, []).append(row["id"])
    return reasons


def pause_invalid(rows, accounts, restart=False):
    """Disconnect only the affected observer. A new identity never inherits a binding."""
    changed = False
    for row in rows:
        if row["status"] != "running":
            continue
        account = select(accounts, row["account_id"])
        if restart or not account["available"] or account["binding"] != row["binding"]:
            reason = "재시작 후 입력 확인이 필요합니다." if restart else "계좌 확인을 갱신하세요. 변경된 계좌는 새 실행이 필요합니다."
            row.update(status="paused", reason=reason, generation=row["generation"]+1)
            changed = True
    return changed


def lifecycle(row, action, account):
    if action in ("stop", "archive"):
        require(action == "archive" or row["status"] in ("running","paused"))
        row.update(status="stopped", archived=action == "archive", reason="사용자가 종료했습니다.")
    else:
        require((action == "resume" and row["status"] in ("stopped", "paused"))
                or (action == "refresh" and row["status"] == "running"))
        require(account["available"] and account["binding"] == row["binding"],
                "시작할 때와 같은 모의 계좌를 확인하세요. 계좌를 바꾸려면 새 실행을 만드세요.")
        row.update(status="running", reason="")
    row["generation"] += 1
