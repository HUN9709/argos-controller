"""사용자의 거래 모드만 관리한다. 저장소나 증권사 연결을 사용하지 않는다."""


class ModeController:
    """한 실행에서 한 계좌가 사용하는 모드. 변경 요청은 상위 앱에서 직렬화한다."""

    LIVE_REASON = "이 빌드에는 실전 송신, 실계좌 인증 및 잔고 대조 기능이 없습니다."

    def __init__(self):
        self._mode = "off"
        self._generation = 0

    @property
    def mode(self):
        return self._mode

    @property
    def generation(self):
        return self._generation

    def set_mode(self, mode, confirmed=False):
        """성공 시 새 상태를 반환한다. 거부된 전환은 기존 상태를 변경하지 않는다."""
        if type(mode) is not str or mode not in ("off", "paper", "live"):
            raise ValueError("지원하지 않는 거래 모드입니다.")
        if type(confirmed) is not bool:
            raise ValueError("확인 여부는 불리언이어야 합니다.")
        if mode == "live":
            if self._mode == "paper":
                raise ValueError("모의 거래에서 실전으로 직접 전환할 수 없습니다. " + self.LIVE_REASON)
            # 사용자 확인만으로 실전을 허용하지 않는다. 향후 별도 승인 절차가 필요하다.
            raise ValueError(self.LIVE_REASON)
        if mode != self._mode:
            self._mode = mode
            self._generation += 1
        return self.snapshot()

    def can_trade(self, mode):
        """현재 모드만 확인한다. 감시 허가와 위험 한도는 별도로 검사한다."""
        return type(mode) is str and mode == self._mode == "paper"

    def snapshot(self):
        return {
            "mode": self.mode,
            "generation": self.generation,
            "paper_enabled": self.can_trade("paper"),
            "live_enabled": False,
            "live_available": False,
            "live_reason": self.LIVE_REASON,
        }
