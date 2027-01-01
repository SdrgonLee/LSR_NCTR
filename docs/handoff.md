# LSR_NCTR 인수인계 — 다른 대화에서 이어서 작업하기

- 최종 갱신: 2027-01-01 (KST)
- 대상 버전: **0.5.3** (커밋 `8d0e1e4`, 릴리스 `v0.5.3`)
- 저장소: <https://github.com/SdrgonLee/LSR_NCTR> (branch `main`)
- 문의·작업 언어: 한국어. 코드·식별자는 영어 유지.

> 이 문서는 새 대화에서 프로젝트 맥락 없이 시작해도 이어서 작업할 수 있게 현재 상태를 요약한다.
> 프로토콜 근거는 `docs/protocol.md`, 실기 기록은 `docs/field-log.md`, 검증 절차·승인 게이트는
> `docs/verification-plan.md`를 우선 확인하고, 문서와 코드가 다르면 최신 코드·`git log`·테스트를
> 기준으로 이 문서를 갱신한다.

## 1. 프로젝트 목표와 현재 상태

귀뚜라미 **NCTR-60WIFI** 실내온도조절기를 제조사 클라우드 없이 Home Assistant(HA)에서 로컬 제어하는
커스텀 통합 + PC용 프로비저닝·관찰 CLI 프로젝트다. 대상 보일러는 Twin Alpha N-16H + NCTR-60WIFI다.

- 아키텍처: HA 커스텀 통합(`custom_components/nctr60wifi`) + PC 독립 CLI(`tools/`). 애드온 없음.
- 통합은 HA가 TCP **20000** 서버가 되고 조절기가 클라이언트로 접속하는 구조다.
- 조절기는 HA와 같은 2.4GHz LAN(`192.168.0.0/24`)에 있다. 별도 IoT 대역·라우팅 없음.
- HA와 조절기는 현재 정상 연결 상태이며, 2027-01-01 14:35 KST경 **0.5.3** Marketplace 업데이트·HA 재시작 후 재연결을 확인했다. 이번 업데이트에서는 실기기 제어 명령을 보내지 않았다.

### 최신 확인 상태 (2027-01-01 14:36 KST 무렵, 0.5.3 배포 직후)

- `climate.nctr_60wifi`: `heat`, preset `room`, 현재 25 / 설정 24
- `number.nctr_60wifi_heating_water_target_temperature`: 50 (`01FF[48]`로 확인된 값)
- `number.nctr_60wifi_hot_water_target_temperature`: 40
- `sensor.nctr_60wifi_heating_water_temperature`: 36(배포 직후 관측, 변동 값)
- 전원 ON, 실내난방(`room`), 연결 `on`, `state_flags=81`, `unknown_events={}`
- 기기의 24시간 예약 데이터는 0.5.1에서 `off`로 삭제했고 실내난방으로 복귀했다.
  - HA `climate`의 `schedule` 속성은 재시작 직후 `null`이다. `0107` 보고가 없으면 값이 없고,
    현재 별도 영속화하지 않는다(아래 6절 참고).

## 2. 구현·검증 현황

### 제공 엔티티·서비스

- `climate.nctr_60wifi`: 전원, preset(`room`/`ondol`/`reservation`/`away`/`bath`/`hot_water_only`),
  실내 목표온도, 반복 예약 정지 시간·가동 분(select로도 노출), `schedule` 속성
- `number.nctr_60wifi_hot_water_target_temperature` (온수 35~60)
- `number.nctr_60wifi_heating_water_target_temperature` (난방수 설정 45~85)
- `select.nctr_60wifi_operating_mode`, `select.nctr_60wifi_reservation_stop_time`,
  `select.nctr_60wifi_reservation_run_time` (대시보드용, 기본 숨김)
- `switch.nctr_60wifi_power` (기본 숨김)
- `sensor.nctr_60wifi_*`: 실내/설정/온돌/온수/난방수 온도, 모드, 마지막 상태 보고 등
- `binary_sensor.nctr_60wifi_connection`: 연결 상태 + 진단 속성 `state_flags`, `unknown_events`,
  `last_unknown` 등
- `nctr60wifi.set_reservation` (반복 예약 `0108`, 엔티티 서비스)
- `nctr60wifi.set_schedule` (24시간 예약 `0107`, 엔티티 서비스, `schedule: "off"` 지원)

### 0.5.3 변경 사항

- 세션 교체·종료·`async_stop()` 시 진행 중 명령 future 즉시 `NotReadyError` 처리(세션 귀속 pending).
- 목욕 `0105` 이벤트 경로에서도 `hot_water_target` 반영.
- 기기 `0108` 보고 수신 시 예약 draft 정리.
- `0107 off` 후속 `0102` 실패 시 `ScheduleClearIncompleteError`와 전용 번역 안내.
- 설정 화면의 "읽기 전용" 안내 제거, `set_schedule` 예시 수정, architecture/README/handoff 정리.
- 회귀 테스트 7개 추가(총 unittest 56개), `ruff` clean.

### 실기 검증을 마친 명령 (모두 2026-12-31 ~ 2027-01-01)

`0101`, `0102`, `0103`, `0104`, `0105`, `0106`, `0107`, `0108`, `0114`, `0115`.

- `0103` 난방수 설정: 50→51 ACK, 다음 `01FF[48]=51` 확인, 50 복구 후 `01FF[48]=50` 확인.
  - **LCD 기본 화면에는 표시되지 않는다.**
- `0107` 24시간 예약: `00:00-00:30` 전송 → ACK, LCD 하단 `24시예약`, 다음 `01FF` flags `0x82`·예약 모드 확인.
  - 슬롯은 48개 30분 칸의 **0/1(중지/가동)** 만 있다. **시간대별 온도 필드는 없다.**
  - 24시간 예약은 매일 반복되며 요일 구분은 확인되지 않았다.
- `0107`의 `off`(전체 0)는 예약을 지우지만 **조절기를 24시간 예약 모드로 전환**한다.
  - 0.5.2에서 `off`는 `0107`(방 마스크 `01` + 48개 0) ACK 뒤 자동으로 `0102`(현재 실내 설정온도)를
    보내 실내난방으로 복귀한다. `off` 본문은 `01` + 48개 0 = 49바이트이므로 **49개 0이 아니다.**
  - 실기에서 수동 `0107 off` → LCD `24시예약` 잔류 → `0102` 24 복귀 → LCD 표시 사라짐을 확인했다.
    0.5.2의 자동 2프레임 시퀀스 자체는 배포 후 실기 재시험을 하지 않았고 단위·HA 테스트로만 검증했다.
- `0105` 목욕: LCD에 80이 표시되지만 실제로는 기기 온수 설정을 **60**으로 바꾼다. 통합은 0.4.0부터
  낙관적 상태를 60으로 반영한다.
- `0102` 원격 목표온도 변경은 LCD 값이 잠깐 깜빡인 뒤 휠 클릭 없이 자동 확정된다.
- `0106` 외출은 명령 본문 `01 02 00 00 00 00`, 장치 보고는 `01 01 00 00 00 00`으로 다르다.

### 미구현·제한

- **절약 모드**: APK 분석에 `0113`(MessageSaving) 단서만 있고 NCTR-60WIFI 실기 근거 없음.
  패널에서 `난방` 버튼을 두 번 눌러 시도했을 때 LCD `절약` 표시가 없고 난방 설정만 꺼지는 동작이었다.
  `0113` 이벤트 없음, `unknown_events = {}`, `01FF` flags `0x81` 유지. 근거 없이 `0113` 명령을 보내지 않는다.
- **0107 주간/요일 스케줄**: APK의 `010C`는 미검증이며 구현하지 않음. `0107`은 매일 반복.
- **시간대별 온도**: 기기 프로토콜에 없음. 필요하면 HA 자동화로 시간마다 `climate.set_temperature` 호출.
- **0107 읽기**: 장치가 저장된 24시간 예약을 되돌려 보고하는 프레임은 관찰되지 않았다.
  `schedule` 속성은 0107 이벤트/명령 시에만 갱신되고 HA 재시작 후에는 `null`로 시작한다.
- 클라우드 전용 기능(원격 접속, 계정/공유, 통계, OTA 등)은 로컬 프로토콜 범위 밖이다.

## 3. 프로토콜 요약 (NCTR-60WIFI 실측 기준)

전체 상세는 `docs/protocol.md`. 프레임·토큰·디코더는 `custom_components/nctr60wifi/protocol.py`.

- `0001` identity(길이 10, Body 8B)에는 **빈 ACK**로 응답해야 진행한다(NCTR-200식 시간 응답 금지).
- `0003` keepalive에는 시간 응답(Length 11)을 보낸다.
- `01FF` 상태 보고: Body 103B, 전원 ON 시 약 **300초 주기**.
- `01FF` 오프셋(확인된 것):
  - `0`: flags. 하위 니블 0=온돌, 1=실내난방, 2=예약, 4=외출. `0x80` = ON.
    예: `0x81` 실내난방 ON, `0x82` 예약 ON, `0xD0` 온돌 ON, `0x01` 전원 OFF·실내난방 설정.
    `0x40`은 상전이/예약 순서 관련 후보로 미확정.
  - `10`: 난방수 현재온도 후보(확인)
  - `14`: 온돌 목표
  - `16`: 현재 실내온도
  - `32`: 실내 목표온도
  - `48`: 난방수 설정온도 (`0103`으로 50→51→50 확인)
  - `49`: 온수 설정온도
  - `62`: 연소 단계 후보
- 이벤트(장치→서버): `0101`, `0102`, `0104`, `0106`, `010A` 등. 모든 이벤트 범위 프레임은 ACK 후 처리.
  알 수 없는 프레임은 ACK 후 `stats.unknown_events`와 `last_unknown`에 기록된다.
- 주요 명령 본문(모두 `_command`가 1회 전송·ACK 대기, 자동 재시도 없음):

| ID | 기능 | 본문 | 비고 |
|---|---|---|---|
| `0101` | 전원 | `01 00 00 00 00 01`(ON)/`02`(OFF) | ON은 ACK 대신 복귀 모드 보고 |
| `0102` | 실내난방 | `01 00 00 00 NN 00` | 10~45, ACK |
| `0103` | 난방수 설정 | `00 00 00 00 NN 00` | 45~85, ACK, `01FF[48]` 반영 |
| `0104` | 온돌 | `00 00 00 00 NN 00` | 45~85, ACK |
| `0105` | 목욕 | `00 00 00 00 3C 00` | 온수 설정 60으로 변경 |
| `0106` | 외출 | `01 02 00 00 00 00` | ACK |
| `0107` | 24시간 예약 | `01` + 48슬롯(0/1) | 49B, ACK, 예약 모드 전환 |
| `0108` | 반복 예약 | `01 00 00 00 HH MM` | 정지 1~24시간, 가동 10~90분 |
| `0114` | 온수전용 | `00 00 00 00 NN 00` | 온수 설정 35~60 |
| `0115` | 온수 설정 | `00 00 00 00 NN 00` | 35~60 |

- 프로파일은 `profiles.py`의 `NCTR60WIFI_CANDIDATE`: `identity_reply="ack"`,
  `state=StateLayout(hot_water_target=49, heating_water_target=48)`.
- `0103`·`0107` 등 미검증 항목을 새로 시험할 때는 `docs/verification-plan.md`와
  `docs/field-log.md`에 결과를 기록한다.

## 4. 저장소 구조와 시험

```text
LSR_NCTR/
├─ AGENTS.md                    # 프로젝트 진입 지침 (이 handoff를 먼저 읽도록 안내)
├─ README.md
├─ docs/
│  ├─ handoff.md                # 이 문서
│  ├─ protocol.md               # 프로토콜 기준값·확인/미확인 구분
│  ├─ field-log.md              # 실기 관찰·시험 기록
│  ├─ verification-plan.md      # V0~V6 절차, 승인 게이트, 복구
│  ├─ architecture.md
│  └─ device-checklist.md
├─ custom_components/nctr60wifi/
│  ├─ hub.py                    # TCP 서버, 상태 추적, 0101~0115 명령, 이벤트 처리
│  ├─ profiles.py               # NCTR-200 참고 / NCTR-60WIFI 후보 프로파일
│  ├─ messages.py               # 파서, 명령 빌더, schedule 파싱
│  ├─ protocol.py               # 프레임 인코딩·스트림 디코더
│  ├─ climate.py, number.py, select.py, switch.py, sensor.py, binary_sensor.py
│  ├─ entity.py, __init__.py, config_flow.py, diagnostics.py, const.py, addressing.py
│  ├─ services.yaml, strings.json, translations/{ko,en}.json
│  └─ manifest.json             # 현재 0.5.3
├─ tools/                       # observe.py, respond.py, provision.py
├─ tests/                       # 표준 라이브러리 unittest 56개
└─ tests_ha/                    # HA Core pytest 6개
```

### 시험 명령 (PowerShell, 프로젝트 루트)

```powershell
python -W error::ResourceWarning -m unittest discover -s tests -t .
.\.local\venv\Scripts\python.exe -m pytest -q tests_ha --basetemp=.local\pytest-tmp
.\.local\venv\Scripts\ruff.exe check custom_components tests_ha --output-format concise
```

- 0.5.3 기준 **unittest 56개 통과, HA 통합 테스트 6개 통과**, `ruff check custom_components tests_ha` clean.
- 리뷰 회귀 테스트 7개 추가: 세션 교체·종료 중 pending 명령 즉시 실패(2), 목욕 이벤트 온수 목표(1), 예약 이벤트 draft 정리(1), `0107 off` 후속 실패(1), 번역 자산 키·읽기 전용 문구 검증(2). `pack_frame` 타입 오류는 기존 테스트에 `TypeError` 검증을 추가했다.
- 로컬 HA 시험 venv는 HA Core 2026.12.3, 라이브 HA는 2026.12.4.
- 기존 `custom_components/nctr60wifi/protocol.py:70 TRY004`는 `TypeError`로 수정해 `ruff` clean 상태다.
- JSON 수정 후 `json.loads` 검증을 하고, `__pycache__`는 Git에 넣지 않는다(`.local/`, `captures/`는 gitignore).
- HA가 없는 PC에서도 코어(`protocol.py`, `messages.py`, `profiles.py`, `hub.py`)와 `tools/`는 표준 라이브러리만으로 동작한다.

## 5. 라이브 HA·배포·프로비저닝 작업 절차

### 환경

- 라이브 HA: `http://192.168.0.244:8123` (HA 2026.12.4)
- 라이브 설정 공유: `\\192.168.0.244\config` (읽기·승인된 편집은 Samba 경유, `.storage` 직접 편집 금지)
- API 토큰: `\\192.168.0.244\config\.cursor\ha_token` — **값을 출력·복사·기록하지 않는다.**
  기존 헬퍼 `\\.cursor\skills\ha-dashboard-api\scripts\ha_lovelace.py`의 `read_token(root)`,
  `ha_rpc(base, token, messages)`로 읽어서만 사용한다.
- 런타임 상태 조회는 ha-mcp 읽기 전용 도구를 우선 사용한다.
- 조절기: HA와 같은 LAN의 `192.168.0.75`, HA TCP 20000으로 접속. HA 설정 항목 제목 `NCTR-60WIFI`.
- Marketplace(구 HACS) 사용자 저장소 ID: `1518807708` (`https://github.com/SdrgonLee/LSR_NCTR`).

### 배포·업데이트 순서 (이전 릴리스에서 사용한 절차)

1. 코드·문서·테스트 수정, `custom_components/nctr60wifi/manifest.json` 버전 상승.
2. 시험 통과 후 커밋·푸시, GitHub 릴리스 생성(예: `gh release create vX.Y.Z --target main ...`).
   **커밋·푸시·릴리스·배포는 사용자 명시 승인 범위에서만 한다.**
3. Marketplace WebSocket 명령:
   - `{"type": "marketplace/repository/refresh", "repository": "1518807708"}`
   - `{"type": "marketplace/repository/install", "repository": "1518807708"}`
   - 설치 후 `status: pending-restart` 확인.
4. HA 재시작 승인 후 `POST /api/services/homeassistant/restart`.
   호출은 클라이언트 타임아웃이 날 수 있지만 실제 재시작은 진행된다.
   `/api/`가 다시 200이 될 때까지 폴링한 뒤, `/api/config/config_entries/entry`에서
   `nctr60wifi`가 `loaded`이고 `binary_sensor.nctr_60wifi_connection`이 `on`이 될 때까지 폴링한다.
5. 엔티티 상태 확인 후, 승인된 실기 명령만 시험한다.

### 안전 규칙 (반드시 유지)

- **실기기 제어 명령, 프로비저닝 UDP 전송, 라이브 HA 설정 변경·재시작은 명령/작업별 명시적 승인 후에만** 한다.
- 실기 명령은 한 번만 보내고 자동 재시도하지 않는다. ACK(또는 ON의 모드 보고), LCD/다음 `01FF`로 확인하고
  시험값은 원래 값으로 복구한다. 결과는 `docs/field-log.md`에 시각·명령·ACK·상태 변화·복구와 함께 기록한다.
- 비밀값(Wi-Fi 비밀번호, 앱 계정/토큰, 조절기 노드 ID·MAC, 등록 코드, HA 토큰)은 파일·로그·채팅·문서에 남기지 않는다.
  `captures/` 원본 로그와 PCAP도 비공개 자료로 취급한다.
- 프로비저닝이 필요하면 `docs/verification-plan.md` 10절과 `tools/provision.py` 절차를 따른다.
  조절기 AP 모드(`krb_set`)와 PC 2.4GHz 연결이 필요하며, Wi-Fi 비밀번호는 콘솔 입력만 사용한다.
  현재는 재프로비저닝이 필요 없는 정상 연결 상태다.

### 0.5.3 배포 기록 (2027-01-01)

- 커밋 `8d0e1e4`, 릴리스 `v0.5.3`: <https://github.com/SdrgonLee/LSR_NCTR/releases/tag/v0.5.3>
- Marketplace 저장소 새로고침·설치 후 `pending-restart` 확인 → HA 재시작 → API 복구, `nctr60wifi` 엔트리 `loaded`, `binary_sensor.nctr_60wifi_connection=on` 확인.
- HA에 설치된 `manifest.json` 버전 0.5.3 확인. 실기기 제어 명령은 보내지 않았고 연결 상태·엔티티 상태만 읽었다.
- 롤백 기준: 직전 릴리스 `v0.5.2`(`89ca591`). Marketplace에서 이전 버전을 선택할 수 없으면 해당 커밋의 `custom_components/nctr60wifi`로 복원 후 HA를 재시작한다.

## 6. 남은 작업·주의할 함정

### 남은 작업 후보 (현재 진행 중인 요청은 없음)

- **0.5.2 `off` 자동 2프레임 실기 재시험**: 이전에 수동으로 `0107 off` → `0102` 복귀는 실기 확인했지만,
  0.5.2 배포 후 서비스로 다시 시험하지는 않았다. 필요하면 사용자 승인 후 시험하고 LCD `24시예약` 소멸을 확인한다.
- **`schedule` 속성 영속화**: HA 재시작 후 `schedule`이 `null`로 보이는 점이 불편하면 RestoreEntity 등으로
  마지막 표시값을 복원할 수 있다(기기에서 다시 읽어오는 것은 불가능). 요청받은 적은 없음.
- **절약 모드**: 실기 근거가 생기기 전에는 `0113` 명령을 추측 전송하지 않는다. `binary_sensor`의
  `unknown_events`/`last_unknown`로 관찰 가능.
- **시간대별 온도**: 사용자는 HA 자동화로 제어하겠다고 함. 필요하면 HA 자동화 예시를 제공.
- **절약 관련 문서 정리**: README·protocol에 “미구현/기기 미지원 관찰”로 기록되어 있다.

### 리뷰에서 남긴 결정 필요 항목 (2027-01-01)

- **장시간 전원 OFF 실기 확인**: `01FF` 주기와 `ready` 900초 만료 동작 확인(승인 필요). OFF에서 주기 보고가 멈추면 15분 뒤 전원 ON까지 차단될 수 있어, 상태 신선도와 명령 가능 조건 분리 여부를 결정해야 한다.
- **예약 모드 값 쌍 미상 시 UX**: 한쪽 값만 선택했을 때 draft로 보관하고 나중에 전송하는 현 동작을 오류/대기 표시/현행 유지 중 어떻게 안내할지 결정.
- **허용 클라이언트 정책**: 빈 값이면 모두 허용하는 현 정책을 필수화·경고·현행 유지 중 선택(프로토콜 자체 인증 없음).
- **알 수 없는 프레임 진단 노출**: `last_unknown` 본문 전체와 `unknown_events` 상태 속성 노출을 어느 수준까지 제한할지 결정(진단 상세도 vs 프라이버시·상태 크기).
- **재시작 복원 범위**: `schedule`·`bath`/`hot_water_only` overlay의 RestoreEntity 복원 여부(복원값이 실제 기기 상태와 다를 수 있음).
- **저장소 운영**: CI 도입 범위(HA 통합 테스트 포함 여부), `requirements_test`를 라이브 HA 2026.12.4와 동기화할지, 프로젝트 LICENSE, 공개 문서 내부 LAN IP 마스킹 여부.

### 함정·주의점

- `schedule_body`는 항상 앞에 방 마스크 `01`을 붙인다. `off` 본문은 `01` + 48개 0 = 49바이트다.
- `off`도 `0107`이므로 조절기가 예약 모드로 전환하며, 0.5.2가 `0102`로 복귀한다. `0102` ACK가 실패하면
  첫 `0107`은 이미 적용됐을 수 있으므로 오류를 사용자에게 알리고 상태를 확인한다.
- `0103` 난방수 설정은 LCD 기본 화면에 안 보인다. 확인은 다음 `01FF[48]`로 한다.
- `0105` 목욕은 온수 설정을 60으로 바꾼다. 시험 후 필요하면 `0115`로 원복한다.
- `01FF` 주기는 정확한 300초가 아니며 `0003` 수신 타이밍에 따라 달라질 수 있다.
- 장치가 보낸 이벤트와 명령 후 낙관적 상태가 다를 수 있다. 다음 `01FF`·이벤트로 교정된다.
- HA 재시작이 필요하면 진행 중인 백그라운드 폴링은 일시적으로 `unavailable`을 볼 수 있다. 재시작 완료 후
  `loaded` + `connection=on`을 기준으로 판단한다.

## 7. 프로젝트 관례

- 사용자 응답은 한국어, 결론 우선·근거 중심·간결하게. 기술 식별자·명령 ID·파일 경로는 원문 유지.
- 라이브 실기 변경 전에는 승인 필요 여부를 먼저 판단하고, 승인 없는 명령 전송·재시작·배포를 하지 않는다.
- 변경 후에는 관련 시험을 실행하고, 실기 검증 결과를 문서에 반영한다.
- 프로토콜 추정과 실측을 섞지 않는다. 확인되지 않은 것은 후보/미확인으로 명시한다.
