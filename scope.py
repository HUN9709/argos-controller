"""Immutable local authorization boundaries. Scope is assigned by the launcher, never by text."""
from dataclasses import dataclass
import hashlib
import json
import re


_ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", re.IGNORECASE)
_OPERATIONS = {
    "paper": ("read", "command"),
    "gateway": ("read", "simulate"),
    "feed": ("read", "collect"),
    "observation": ("read", "observe"),
    "memory": ("read", "research"),
    "research": ("read", "experiment", "draft"),
    "diagnostic": ("read",),
}
_AREAS = ("raw", "search", "summary", "queue", "cache", "external_session", "history")
_TOPICS = ("양자컴퓨터", "반도체", "로봇", "배터리", "인공지능")


def alias(value):
    """An opaque display label, never a path, brokerage identifier or API key."""
    if (type(value) is not str or not _ALIAS.fullmatch(value) or _DEVICE.fullmatch(value)
            or re.search(r"[0-9]{8}", value) or value.lower().startswith(("sk-", "ghp_", "github_pat_"))):
        raise ValueError("사용자·계좌는 영문자로 시작하는 1~32자 별칭을 사용하세요.")
    return value


def fingerprint(*fields):
    data = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class Scope:
    """One fully specified namespace, including a disk or temporary-session identifier."""

    owner: str
    environment: str
    account: str
    workspace: str
    purpose: str
    experiment: str | None = None
    conversation: str | None = None

    def __post_init__(self):
        alias(self.owner)
        alias(self.account)
        if (self.environment not in ("local-paper", "broker-paper", "live")
                or type(self.purpose) is not str or self.purpose not in _OPERATIONS
                or type(self.workspace) is not str or not re.fullmatch("[0-9a-f]{64}", self.workspace)):
            raise ValueError("잘못된 실행 범위입니다.")
        for name in (self.experiment, self.conversation):
            if name is not None and (self.purpose != "research" or type(name) is not str
                                     or not re.fullmatch("[A-Za-z0-9_-]{1,64}", name)):
                raise ValueError("잘못된 연구 범위입니다.")

    def permits(self, operation):
        # The two broker contexts exist for mock separation tests alone.
        return (self.environment == "local-paper" and type(operation) is str
                and operation in _OPERATIONS[self.purpose])

    def namespace(self, area):
        """Use the full key for scoped lookups. Missing data never falls back to another scope."""
        if type(area) is not str or area not in _AREAS:
            raise ValueError("등록되지 않은 자료 영역입니다.")
        return fingerprint("argos.scope.v1", self.owner, self.environment, self.account, self.workspace,
                           self.purpose, self.experiment, self.conversation, area)

    def draft(self, text, *, source="chat"):
        """Mock routing only. Emit one known topic, never persist or return the original input."""
        if (not self.permits("draft") or type(source) is not str or source != "chat"
                or type(text) is not str or not 1 <= len(text) <= 256
                or not re.fullmatch(r"[가-힣 ,.?!]+", text)
                or any(word in text for word in ("실전", "한도", "주문", "비밀", "인증", "비밀번호", "토큰"))):
            raise ValueError("조사 초안으로 처리할 수 없습니다.")
        topics = [topic for topic in _TOPICS if topic in text]
        if len(topics) != 1:
            raise ValueError("조사 주제 한 가지를 지정하세요.")
        return dict(kind="research_draft", topic=topics[0], market="KRX", status="draft")
