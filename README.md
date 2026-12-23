# ARGOS · argos-controller · 운영 제어 모듈

## Python 환경

[기준 버전](.python-version)은 Windows x64 CPython 3.13.9이며 [지원 범위](pyproject.toml)는 3.11~3.13이다. 저장소 루트에서 PowerShell 7으로 `.\setup.ps1`을 실행하면 [기본 의존성](requirements.txt)을 새 `.venv`에 설치하고 검사한다. 다른 인터프리터는 `-PythonExe D:\Python313\python.exe`로 지정한다. 기존 경로는 변경하지 않는다. 별도 경로는 `-Environment D:\venvs\argos-controller`, 오프라인 휠 폴더는 `-Wheelhouse D:\wheels`로 선택한다.

스크립트를 실행할 수 없다면 `py -3.13 -m venv .venv` 후 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`를 실행한다. 아래 예시의 `python` 자리에 가상환경의 `.\.venv\Scripts\python.exe`를 사용한다.

## 모듈 개요

거래 모드, 주문 허가, 장애별 잠금과 복구 승인을 한 계좌에서 모의 재생한다. Python 표준 라이브러리만 사용한다. 단독 사용에는 다른 저장소나 인증 정보가 필요 없다.

## 단독 실행

이 저장소 루트에서 실행한다. 상위 앱과 함께 받았다면 `modules/argos-controller`가 이 저장소 루트다.

```powershell
python -B run.py
python -B -m unittest discover -v
```

`run.py`는 입력을 기다리지 않는다. 모의 시작 → 복합 장애 → 순차 대조 → 운영자 재개 승인 → 종료까지 JSON 하나를 출력한다. `result.steps`의 `paper_allowed`는 새로 검토하는 명령의 모드·감시 검사 결과다. 상위 앱은 `from argos_modules import load; load('controller.run').demo()`로 같은 결과를 얻는다. 매번 지역 객체로 재생하며 실행 중인 앱의 허가를 바꾸지 않는다.

## 모드

`ModeController`는 항상 `off`로 시작한다. `set_mode("paper")`로 모의를 켜고 `set_mode("off")`로 끈다. `live` 요청은 확인 여부와 무관하게 거부하며 기존 상태를 유지한다. 실주문, 자동 재접속, 파일 감시, 백그라운드 서비스는 구현하지 않았다. 자세한 규칙은 [개발 지침](DEVELOPMENT.md)과 [검증 시나리오](SCENARIOS.md)에 있다.

## 프로필과 계좌

상위 앱의 기본 프로필은 사용자 `local`, 계좌 `default`다. 앱을 시작할 때 `Argos.exe --owner alice --account A`처럼 별칭을 주면 해당 로컬 모의 계좌와 실험 이력만 열린다. 같은 별칭과 원장 경로로 재시작하면 예약과 잔고가 유지된다. `--db :memory:`에서는 같은 별칭이어도 매번 새로 시작한다.

별칭은 영문자로 시작하는 1~32자의 영문·숫자·하이픈·밑줄 조합이며 대소문자를 구분한다. Windows 장치명, 연속 8자리 이상의 숫자와 일부 인증 키 형태는 허용하지 않는다. 별칭은 로컬 데이터를 구분할 뿐 로그인이나 파일 접근 권한을 제공하지 않는다. 실제 계좌번호나 인증 정보를 사용하지 않는다.

## 한 줄씩 사건 재생

사용자 지정 사건을 시험하려면 같은 폴더의 PowerShell에서 실행한다.

```powershell
@'
{"type":"order_unknown","incident_id":"o1","seq":1}
{"type":"feed_disconnected","incident_id":"f1","seq":1,"symbol":"005930"}
{"type":"ledger_error","incident_id":"l1","seq":1}
{"type":"feed_reconciled","incident_id":"f1","seq":2,"symbol":"005930"}
'@ | python -B monitor.py --diagnostics
```

마지막 줄에서 시세 사건만 `awaiting_approval=true`가 된다. 미확인 주문과 원장 장애는 미해결 상태다. 입력 스트림은 조회 전용으로 시작한다. 외부 입력으로 운영 허가를 갱신하거나 재개할 수 없다.

| 발생 → 복구 확인 | 적용 범위 |
|---|---|
| `order_unknown` → `order_reconciled` | 미확인 주문별로 기록한다. 하나라도 미해결이면 계좌 신규 송신을 막고 재전송하지 않는다. |
| `ledger_error` → `ledger_reconciled` | 원장 장애나 계좌 불일치 시 계좌 전체를 막는다. |
| `risk_error` → `risk_recovered` | 위험 관리 모델 실패 시 계좌 전체를 막는다. |
| `feed_disconnected` → `feed_reconciled` | 해당 종목을 막는다. 실패 통지마다 1초, 2초, 4초 뒤 재시도를 제안하고 이후 운영자에게 알린다. |
| `trading_error` → `trading_recovered` | 해당 종목의 매매 판단이 유효해질 때까지 해당 종목을 막는다. |
| `selection_error` → `selection_recovered` | 새 후보 등록을 막는다. 기존 후보는 자격과 필수 신호가 유효할 때만 별도 심사한다. |
| `diagnosis_error` | 운영자에게 알린다. 추가 진단을 요청하지 않는다. |

- `incident_id`는 한 사건의 발생·재시도·복구에 같은 값을 쓰고, 종료 후 재사용하지 않는다. 영문자·숫자·밑줄·하이픈 1~48자다. 실제 계좌·주문번호를 넣지 않는다.
- `seq`는 사건 안에서 증가하는 양의 정수다. 종목 범위 사건에만 숫자 6자리 문자열 `symbol`을 붙인다. 모듈과 범위는 코드로 결정한다. 같은 ID의 유형·종목 변경, 중복 JSON 키, 추가 필드, 과거의 모호한 `model_error`는 거부하고 계좌를 잠근다.
- 중복·과거 순번, 발생 기록 없는 복구, 종료된 사건은 무시한다. 복구 입력은 해당 원본 데이터 대조가 끝났다는 가정이다. 대조 자체를 수행하지 않는다. `--diagnostics`는 사건당 한 번 고정된 모듈·오류 코드·예시 레시피 버전·재시도 횟수만 로컬에 보여 준다.

## 모의 운영자와 최종 허가 확인

```python
from monitor import Monitor

m = Monitor()
m.heartbeat()                       # 모의 감시기 허가를 15초간 유지
assert m.resume()                   # 최초 명시적 시작
old = m.generation
m.pause()                           # 사용자 중지
assert m.resume()
assert not m.can_send("005930", old)  # 이전 대기 명령은 다시 살리지 않는다

m.propose('{"type":"order_unknown","incident_id":"o1","seq":1}')
assert not m.can_send("005930", m.generation)
m.propose('{"type":"order_reconciled","incident_id":"o1","seq":2}')
assert not m.can_send("005930", m.generation)
assert m.resume()
assert m.can_send("005930", m.generation)
```

`resume()`은 허가가 유효하고 미해결 계좌 장애가 없을 때 대조 완료된 잠금만 해제한다. 미해결 종목과 신규 후보 등록 제한은 남을 수 있다. 최종 송신 검사에는 승인 시점에 저장한 세대를 사용한다. 허가 만료 후에는 다시 `heartbeat()`와 `resume()`이 필요하다. 잘못된 입력은 누락 구간 대조를 가정한 `confirm_input_review()`까지 필요하다.

위 감시 예제의 상태는 단일 프로세스 메모리에만 남는다. 실제 연동에는 영속 원장, 재시작 시 이전 명령 폐기 및 대조, 독립 감시기, 입력 출처·운영자 권한 검증, 전송 직전 원자적 검사와 증권사 호출 한도 처리가 필요하다.

## 연구 인계와 비용 대조

[연구 작업](research_work.py)은 비주문 모의 분석의 입력 순서, 버전, 기한, 대상별 채택 결과와 시도별 비용을 SQLite에 남긴다. 유실된 응답은 비용 대조까지 예약을 유지한다. `python -B -m unittest test_research_work`로 합성 응답과 예산 경합을 재현한다. 관찰과 연구는 계좌 명령을 허용하지 않는다.
