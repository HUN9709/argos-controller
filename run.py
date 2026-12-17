"""복합 장애 재생. 모듈 자체 실행과 상위 앱의 호출에 같은 예제를 쓴다."""

import json
import sys

if __package__:
    from .modes import ModeController
    from .monitor import Monitor
else:
    from modes import ModeController
    from monitor import Monitor


def demo():
    modes = ModeController()
    monitor = Monitor(clock=lambda: 0)
    symbol = "005930"
    modes.set_mode("paper")
    monitor.heartbeat()
    monitor.resume()
    old_generation = monitor.generation
    steps = []

    def record(label):
        steps.append({
            "step": label,
            "mode": modes.mode,
            "state": monitor.snapshot(),
            "paper_allowed": modes.can_trade("paper") and monitor.can_send(symbol, monitor.generation),
        })

    record("모의 시작")
    for label, code, key, seq in [
        ("주문 응답 유실", "order_unknown", "o1", 1),
        ("시세 단절", "feed_disconnected", "f1", 1),
        ("원장 저장 실패", "ledger_error", "l1", 1),
        ("시세만 복구", "feed_reconciled", "f1", 2),
        ("주문 대조 완료", "order_reconciled", "o1", 2),
        ("원장 대조 완료", "ledger_reconciled", "l1", 2),
    ]:
        event = {"type": code, "incident_id": key, "seq": seq}
        if key == "f1":
            event["symbol"] = symbol
        monitor.propose(json.dumps(event))
        record(label)

    monitor.resume()
    record("운영자 재개 승인")
    old_allowed = monitor.can_send(symbol, old_generation)
    modes.set_mode("off")
    monitor.pause()
    record("모의 종료")
    return {
        "summary": "복합 장애 중 신규 송신을 막고 대조와 재개 승인 후 모의 허가를 확인했습니다.",
        "result": {
            "steps": steps,
            "old_generation_allowed": old_allowed,
            "final_mode": modes.snapshot(),
        },
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(demo(), ensure_ascii=False, indent=2))
