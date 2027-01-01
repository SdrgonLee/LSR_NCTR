# LSR_NCTR — 귀뚜라미 NCTR-60WIFI 로컬 제어

귀뚜라미 NCTR-60WIFI 실내온도조절기를 제조사 클라우드 없이 Home Assistant에서 로컬 제어하기 위한 프로젝트다. 개발 환경은 Twin Alpha N-16H 보일러 + NCTR-60WIFI(기존 NCTR-50N)다.

## 현재 상태 (2027-01-01)

- NCTR-60WIFI는 설치·공식 앱 설정·등록을 마쳤다.
- **V2 완료(2026-12-31)**: 로컬 프로비저닝으로 조절기가 PC의 TCP 20000에 접속했고, 첫 프레임 `0001`(Length 10, Body 8B)을 확인했다. 자세한 내용은 [docs/field-log.md](docs/field-log.md).
- **V3 1차 관찰(2026-12-31)**: NCTR-60WIFI는 `0001`에 NCTR-200식 시간 응답이 아니라 **빈 ACK**를 보내야 진행한다. 이후 `0003`(시간 응답)와 `01FF` 103B(전원 ON 약 300초 주기)를 수신했고, `01FF` 오프셋 16(현재 23)·32(설정 22)·49(온수 40)·14(온돌 50) 및 이벤트 `0101`/`0102`/`0104`/`0106`을 LCD와 대조했다. 자세한 내용은 [docs/field-log.md](docs/field-log.md).
- **V4 실기 배포 완료(2026-12-31)**: Marketplace 사용자 저장소로 설치(0.1.0, `1cf4bc1`) → HA 통합 설정 항목 loaded → 조절기를 HA(`192.168.0.244`)로 재프로비저닝 → 실시간 센서가 LCD와 일치(실내난방, 현재 22·설정 24)함을 확인했다. HA 재시작 없이 적용됐다.
- **V5 제어 명령 구현·실기 검증(2026-12-31 ~ 2027-01-01)**: climate(전원·모드·온도·예약), number(온수·난방수), select/switch(대시보드용), `nctr60wifi.set_reservation`·`set_schedule` 서비스 추가. 독립 unittest 56개 + HA Core 2026.12.3 통합 시험 6개 통과. `0115`·`0101`·`0102`·`0104`·`0105`·`0114`·`0106`·`0108`은 실기에서 ACK·LCD·상태 보고로 확인했다. `0105` 목욕은 기기 온수 설정을 60으로 바꾸는 동작이 확인되어 0.4.0에서 HA 상태에도 반영한다. 0.5.0에서 `0103`(난방수 설정)·`0107`(24시간 예약)을 추가했고 실기에서 확인했다(`0103`: `01FF[48]` 50→51→50, `0107`: LCD `24시예약`·예약 모드). 0.5.1에서 `off`로 24시간 예약 삭제를 지원하고, 0.5.2에서 `off` 시 `0107` 뒤 자동으로 `0102` 실내난방 복귀까지 보낸다. 절약 모드는 패널 조작에서 LCD·`0113` 이벤트·01FF 플래그 변화가 관찰되지 않아 노출하지 않는다. 0.5.3에서 세션 교체·종료 중 명령 대기 즉시 해제, 목욕 이벤트 온수 목표 반영, 예약 draft 정리, `0107 off` 후속 실패 안내, 번역·문서 정리를 반영했다.
- NCTR-60WIFI 프로토콜은 참고 프로젝트 `Local_nctr200`(NCTR-200 실측)과 공유 앱 분석에 근거한 가설에서 출발했고, V2·V3 관찰로 일부를 확인·수정했다. 나머지는 V3 장시간 관찰과 V5 시험 전까지 확정하지 않는다.
- **배치 결정**: 조절기는 별도 IoT 대역이 아니라 HA·관찰서버와 같은 2.4GHz LAN에 연결한다. 서브넷 간 라우팅·방화벽 규칙 없이 조절기→HA/관찰서버 TCP 20000 경로가 성립한다.

## 핵심 판단

| 항목 | 결론 | 근거 |
|---|---|---|
| 프로토콜 계보 | 같은 계열일 가능성은 있으나 미확인 | 같은 Standalone 앱이 NCTR 60-WiFi를 지원, 설정 AP `krb_set` 공유. 그러나 TCP 프레이밍·`0001` 길이·`01FF` 103B·keepalive·명령 본문은 NCTR-200에서만 실측됨 |
| 아키텍처 | **HA 커스텀 통합 + PC 독립 프로비저닝·관찰 도구** (애드온 없음) | HAOS 호스트는 유선 LAN, 조절기는 TCP 클라이언트, 프로비저닝은 2.4GHz `krb_set` AP 접속이 필요. 조절기는 HA와 같은 2.4GHz LAN에 배치. `docs/architecture.md` |
| 검증 순서 | 수신 관찰 → 최소 응답(ACK) → 상태 읽기 → 명령별 승인 시험 → HA 적용 | 제어 명령은 프로토콜과 상태 해석이 검증된 뒤 명령별로 승인받아 시험 |
| 복구 수단 | 공식 앱으로 Wi-Fi 재설정 시 제조사 서버 주소로 원복 | NCTR-200에서 확인된 동작. NCTR-60WIFI에서도 V2에서 확인 |

## HA 설치·업데이트

> 라이브 HA에 처음 적용하거나 업데이트할 때는 `docs/verification-plan.md`의 승인 절차를 따른다.

1. Marketplace(구 HACS)의 사용자 저장소에 `https://github.com/SdrgonLee/LSR_NCTR`를 Integration 유형으로 추가하고 **NCTR-60WIFI Local**을 설치한다. 새 통합(config flow 있음)은 재시작 없이 로드되지만, **이미 설치된 통합의 업데이트는 Home Assistant 재시작이 필요하다.**
2. 설정 → 기기 및 서비스 → 통합 추가 → **NCTR-60WIFI Local**. 허용 클라이언트 대역(HA와 같은 LAN), 수신 주소(기본 `0.0.0.0`), 포트(기본 20000)를 확인한다. 화면에 조절기에 넣을 서버 주소 `http://nas.<HA_IP>.nip.io`가 표시된다.
3. PC에서 관찰/응답기(`respond.py` 등)를 중지하고, 설정 AP(`krb_set`) 모드의 조절기에 PC 도구로 HA를 가리킨다.
   ```powershell
   python tools\provision.py --ssid <2.4GHz SSID> --server-ip <HA_IP>
   ```
4. 조절기가 HA의 TCP 20000에 접속하면 연결 binary_sensor가 켜지고 센서가 채워진다.

제공 엔티티·서비스:
- 읽기 전용: 현재 실내온도, 설정 실내온도, 온돌 설정온도, 온수 설정온도, 난방수 온도, 운전 모드, 연결, 상태 플래그(진단·기본 비활성), 마지막 상태 보고
- 제어: `climate`(전원, 모드 프리셋, 목표온도, 예약 정지/가동), `number` 온수 설정온도·난방수 설정온도(45~85, `01FF[48]` 확인), `select` 운전 모드·예약 값(대시보드용, 기본 숨김), `switch` 전원(기본 숨김), `nctr60wifi.set_reservation`·`set_schedule` 서비스
- 명령은 한 번만 전송하고 10초 내 ACK(전원 ON은 복귀 모드 보고)가 없으면 오류로 처리하며 자동 재전송하지 않는다.
- 절약 모드: 이 조절기에서 패널 `난방` 버튼 두 번으로 진입되지 않고 LCD·`0113` 이벤트·01FF 플래그 변화가 관찰되지 않아 노출하지 않는다.
- 24시간 예약은 시간대별 가동/중지(30분 단위)만 지정하며 시간대별 온도는 지원하지 않는다. 예약 삭제는 `nctr60wifi.set_schedule`에 `schedule: "off"`를 전달한다. `off`는 `0107`(전체 0) 뒤 자동으로 `0102` 실내난방(현재 실내 설정온도) 복귀까지 보낸다. 시간대별 온도는 HA 자동화로 설정한다.

## 저장소 구조

```text
LSR_NCTR/
├─ README.md, NOTICE, hacs.json, pyproject.toml, requirements_test.txt
├─ docs/
│  ├─ protocol.md           # 프로토콜 기준값(NCTR-200)과 NCTR-60WIFI 확인/미확인 항목
│  ├─ verification-plan.md  # V0~V6 실기 검증 절차, 승인 게이트, 통과·중단 기준, 복구
│  ├─ architecture.md       # 아키텍처 후보 비교와 권장안, 모듈 경계
│  ├─ device-checklist.md   # 사용자가 준비할 것과 당일 절차
│  └─ field-log.md          # 비식별화한 실기 관찰 기록
├─ custom_components/nctr60wifi/
│  ├─ protocol.py           # 프레임 인코딩·스트림 디코더, 시간 응답 본문 (HA 비의존)
│  ├─ profiles.py           # NCTR-200 기준 프로필 / NCTR-60WIFI 후보 프로필 (HA 비의존)
│  ├─ messages.py           # 메시지 ID, 상태 보고 해석, 명령 본문 생성 (HA 비의존)
│  ├─ provision.py          # krb_set AT 명령 계획·단발 UDP 전송 (HA 비의존)
│  ├─ observer.py           # 수신 전용 TCP 관찰자 (HA 비의존)
│  ├─ responder.py          # V3 최소 응답기 (HA 비의존)
│  ├─ hub.py                # TCP 서버·상태 추적·단발 제어 명령 (HA 비의존)
│  └─ manifest.json, config_flow.py, __init__.py, const.py, addressing.py,
│     entity.py, sensor.py, binary_sensor.py, climate.py, number.py, select.py,
│     switch.py, diagnostics.py, services.yaml, strings.json, translations/
├─ tools/
│  ├─ observe.py            # 관찰자 CLI
│  ├─ respond.py            # V3 최소 응답기 CLI
│  └─ provision.py          # 프로비저닝 CLI (SEND 확인 + 192.168.200.0/24 확인 필수)
├─ tests/                   # 표준 라이브러리 unittest 56개 (모의·루프백만)
└─ tests_ha/                # 실제 Home Assistant Core 2026.12.3 pytest 6개
```

`__init__.py`는 Home Assistant import를 함수 안에서 지연하므로, HA가 없는 PC에서도 `tools/`와 프로토콜 코어를 그대로 쓸 수 있다. HA 통합 구조 일부는 `Local_nctr200`(MIT)을 참고·각색했으며 [NOTICE](NOTICE)에 라이선스를 포함했다.

## 개발·시험

독립 도구와 프로토콜 코어는 Python 3.11 이상, 표준 라이브러리만 사용한다.

```powershell
python -m unittest discover -s tests -t . -v
python tools/observe.py --help
python tools/respond.py --help
python tools/provision.py --help
```

HA 통합 시험은 Home Assistant Core 2026.12.3을 설치한 별도 venv에서 실행한다.

```powershell
python -m venv .local\venv
.\.local\venv\Scripts\python.exe -m pip install -r requirements_test.txt
.\.local\venv\Scripts\python.exe -m pytest -q tests_ha --basetemp=.local\pytest-tmp
```

- `tools/observe.py`는 기본적으로 모든 응답(ACK 포함)을 보내지 않는 수신 전용이다. 로그는 `captures/`에 남으며 Git에서 제외된다.
- `tools/respond.py`는 장치 이벤트 ACK, `0003` 시간 응답, `0001` 프로파일별 응답(NCTR-60WIFI 후보=빈 ACK)만 보낸다. `0101`~`0115` 제어 명령은 보내지 않는다.
- `tools/provision.py`는 실제 전송 시 `192.168.200.0/24` 대역의 PC 주소를 확인하고, 마스킹된 계획을 보여 준 뒤 `SEND`를 입력해야만 UDP 데이터그램을 한 번 보낸다. Wi-Fi 암호는 콘솔 입력만 받고 저장하지 않는다. V2에서 실기 대상으로 1회 실행해 성공했다.
- `hub.py`(V5)는 `0101`·`0102`·`0103`·`0104`·`0105`·`0106`·`0107`·`0108`·`0114`·`0115` 명령을 한 번만 전송하고 ACK(전원 ON은 모드 보고)를 기다린다. 10개 명령 모두 실기 검증을 마쳤다.

## 안전·보안 규칙

- 실기기 제어, 프로비저닝 전송, HA 라이브 설정 변경, HA 재시작은 **명시적 승인 후에만** 한다.
- Wi-Fi 비밀번호, 앱 계정, 클라우드 토큰, 조절기 노드 ID·MAC, 4자리 등록 코드를 파일·로그·채팅·스크린샷에 남기지 않는다. Wi-Fi 암호는 명령줄 인자로 받지 않는다.
- 수신 관찰 로그는 토큰을 연결별 가명(`t1`, `t2`…)으로 바꾸고, `0000`/`0001` 본문은 길이만 기록한다. 그래도 `captures/`와 PCAP은 사설 자료로 취급하고 원본을 공유하지 않는다.
- 검증 중 문제가 생기면 공식 앱으로 Wi-Fi를 다시 설정해 제조사 서버 주소로 되돌린다. 세부 절차는 `docs/verification-plan.md` 10절.

## 문서

- [docs/handoff.md](docs/handoff.md) — 다른 대화에서 이어서 작업하기 위한 현재 상태·절차 요약
- [docs/protocol.md](docs/protocol.md) — 무엇이 확인됐고 무엇이 아직 가설인지
- [docs/verification-plan.md](docs/verification-plan.md) — 실기 검증 절차와 승인 게이트
- [docs/architecture.md](docs/architecture.md) — 아키텍처 비교, 권장안, 모듈 경계
- [docs/device-checklist.md](docs/device-checklist.md) — 사용자 준비물과 체크리스트
- [docs/field-log.md](docs/field-log.md) — 비식별화한 실기 관찰 기록

## 참고 자료

- [blazepsyki/Local_nctr200](https://github.com/blazepsyki/Local_nctr200) (MIT) — NCTR-200 비공식 HA 통합 0.5.1과 연구 자료. NCTR-200 한 대·L20-15HFN 실측이며, README에 실제 조절기로 통합 자체는 시험 전이라고 명시. 이 프로젝트의 HA 통합 구조 일부는 이 저장소를 참고·각색했다([NOTICE](NOTICE))
  - `research/docs/NCTR200_Message_Reference.md`, `NCTR200_Self_Provisioning.md`, `NCTR200_Test_Log.md`
- 선행 조사 메모: NCTR-60WIFI/NCTR-200 비교 정리(비공개)
- [NCTR-60 WiFi 공식 사용설명서](https://krb.co.kr/?module=file&act=procFileDownload&file_srl=18004&sid=1ac16165ca1bdce1ca264d85a78506f2&module_srl=7160)
- [귀뚜라미보일러 IoT 매니저 — Google Play](https://play.google.com/store/apps/details?id=kr.openfloor.kituramiplatform.standalone&hl=ko)
