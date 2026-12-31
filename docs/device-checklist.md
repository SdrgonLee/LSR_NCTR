# 사용자 준비 체크리스트 — NCTR-60WIFI 로컬 검증

기준일: 2026-12-31. 이 문서는 사용자가 직접 준비·확인할 항목만 모은 것이다. 절차의 배경과 통과 기준은 [verification-plan.md](verification-plan.md)를 본다.

> **아직 하지 말 것**: 실기기 프로비저닝 전송, 제어 명령, 라이브 HA 설정 변경·재시작. 각각 V2(G1), V5(G4), V4/V6(G3/G5) 승인 뒤에 한다.

## A. 지금 준비할 것 (기기 설치 전)

### A1. 공유기·네트워크 확인

- **배치 결정**: 조절기는 별도 IoT 대역이 아니라 **HA·PC와 같은 2.4GHz LAN**에 연결한다. 서브넷 간 라우팅·방화벽 규칙은 필요 없다.
- [ ] 조절기가 붙을 **HA·PC와 같은 LAN의 2.4GHz SSID**가 있는가. 5GHz와 같은 이름(밴드 스티어링/스마트 커넥트)이면 2.4GHz 전용 SSID를 따로 만든다.
- [ ] SSID는 영문만, WPA2-PSK(AES), DHCP 사용, 채널 1~13. WEP·WPA3 전용·개방 Wi-Fi는 안 된다.
- [ ] SSID와 비밀번호에 **쉼표(,)를 넣지 않는다.** (프로비저닝 AT 명령이 쉼표 구분)
- [ ] 공유기의 AP 격리/클라이언트 격리가 꺼져 있고, 2.4GHz Wi-Fi의 조절기가 같은 LAN의 PC·HA로 접속할 수 있는가.
- [ ] 조절기가 인터넷에 접근할 수 있는가. (참고 가설: 부팅 때 `igis` HTTP 조회와 nip.io DNS 조회 필요)
- [ ] (권장) 공유기에서 HA 호스트와 PC의 LAN IP를 DHCP 예약으로 고정한다. V2에서는 **PC의 LAN IP**가 프로비저닝 대상이 된다.
- [ ] 공유기·DNS 설정은 이번 검증에서 바꾸지 않는다.

### A2. PC 준비 (V2 관찰·프로비저닝용)

- [ ] Python 3.11 이상.
- [ ] 이 저장소에서 `python -m unittest discover -s tests -t . -v`가 통과한다.
- [ ] PC(또는 관찰서버로 쓸 상시 LAN 기기)가 조절기와 같은 LAN에 있고 **조절기가 접속할 LAN IPv4 주소**를 안다. 유선 LAN 권장. (Wi-Fi만 있으면 같은 LAN의 2.4GHz Wi-Fi에 연결된 상태로 관찰)
- [ ] PC에 VPN이 켜져 있지 않다.
- [ ] PC에서 TCP 20000을 이미 쓰는 프로그램이 없다.
  ```powershell
  Get-NetTCPConnection -LocalPort 20000 -State Listen -ErrorAction SilentlyContinue
  ```
- [ ] Windows 방화벽에서 개인 네트워크에 한해 TCP 20000 인바운드를 임시 허용할 준비가 됐다. (처음 `observe.py` 실행 때 뜨는 창에서 개인 네트워크만 허용해도 된다)
- [ ] PC의 Wi-Fi 어댑터 이름을 확인한다. `netsh wlan show interfaces` (예: `Wi-Fi`, `Wi-Fi 2`). V2에서 잠시 `krb_set`에 붙일 어댑터다.
- [ ] (선택) Wireshark 설치. V2에서 조절기↔PC 트래픽(DNS·TCP 20000)을 어댑터에서 캡처한다. 캡처 파일은 `captures/`에만 둔다.
- [ ] (선택) Windows 모바일 핫스팟은 쓰지 않는다. Wi-Fi 어댑터 하나로 `krb_set`에 붙는 동안 핫스팟이 꺼지고, 핫스팟 DHCP가 불안정했던 사례가 참고 자료에 있다.

### A3. 휴대폰·공식 앱 준비 (V1 기준선용)

- [ ] `귀뚜라미보일러 IoT 매니저` 설치·로그인. (각방용 `IoT 멀티 매니저` 아님)
- [ ] (선택) PCAPdroid 설치. 공식 앱이 `krb_set`에 보내는 UDP 데이터그램 구조를 확인해 U1 가설을 검증한다. 캡처 원본은 공유하지 않고 요약만 기록한다.
- [ ] 앱 등록용 4자리 제품번호 표시 방법 숙지: 전원 OFF → `온수` 5초. (약 3분 유효)

### A4. HA 쪽 (나중에 V4/V6, 지금은 확인만)

- [ ] HA 호스트 LAN IP를 안다(예약 고정 권장).
- [ ] HAOS 호스트가 유선 LAN에 연결돼 있다. (무선 `krb_set` 접속은 PC가 담당)
- [ ] HA 호스트의 TCP 20000이 비어 있는지는 **V4 직전에** 확인한다. 지금은 아무것도 바꾸지 않는다.

### A5. 설치 준비

- [ ] NCTR-50N 배선 사진을 남기고, NCTR-60WIFI 검증이 끝날 때까지 NCTR-50N을 보관한다.
- [ ] 보일러 전원·배관 작업 절차는 공식 매뉴얼과 설치 환경(전원 차단 등)을 따른다.
- [ ] Twin Alpha N-16H와 NCTR-60WIFI 호환은 대리점 안내 기준 NCTR 계열이나 공식 호환표가 명확하지 않다. 필요하면 1588-9000에 확인한다.
- [ ] 난방·온수가 잠시 중단돼도 되는 시간대를 잡는다.

## B. V1 — 설치·공식 앱 기준선 (첫 실기 세션)

- [ ] 조절기 설치 후 Wi-Fi 설정 전에 단독 동작(전원, 모드 버튼, 다이얼, LCD)을 확인한다.
- [ ] 공식 앱으로 설정: 전원 OFF → `외출` 5초 → `AP` → PC/휴대폰을 `krb_set`에 연결 → 2.4GHz Wi-Fi 선택·비밀번호 입력 → LCD `PASS` + Wi-Fi 아이콘 2개.
- [ ] 앱 등록: 전원 OFF → `온수` 5초 → 4자리 코드 확인 → 앱에 입력(주소는 생략 가능) → 등록 완료.
- [ ] 앱 표시(현재온도·설정온도·모드)와 LCD가 일치하는지 확인한다.
- [ ] (선택, PCAPdroid) 공식 앱의 Wi-Fi 설정 단계에서 `192.168.200.1:20000` UDP 패킷을 캡처하고 다음 요약만 남긴다: 전체 바이트 수, 줄 수, 구분자(CR/LF), 첫 줄 접두부, AT 명령 이름 목록, `SCON`·`ABCD`의 형태. **비밀번호·SSID·IP 원문은 기록하지 않는다.**
- [ ] 공식 앱 설정이 실패하면: 2.4GHz SSID인지, 비밀번호 오타, WPA2인지, SSID가 영문인지 확인한다. 5GHz·WPA3·한글 SSID면 `FAIL`.

## C. V2 — 수신 전용 관찰 세션 (G1 승인 후)

세션 전에 사용자가 결정·보고할 것:

- [ ] V2 실행 시각과 승인 범위: "프로비저닝 UDP 1회 전송 승인" (제어 명령은 없음)
- [ ] 관찰서버 IP(PC 또는 상시 LAN 기기), 같은 LAN 대역(CIDR), 전송에 쓸 기기와 Wi-Fi 어댑터 이름
- [ ] 관찰서버와 `krb_set` 프로비저닝 전송자를 같은 PC로 할지, 다른 기기로 분리할지
- [ ] 복구 수단: 공식 앱이 설치된 휴대폰과 2.4GHz Wi-Fi 비밀번호(채팅에 쓰지 않음)

세션 당일 순서:

1. [ ] 관찰서버에서 `python tools\observe.py --profile nctr60wifi --allow <LAN CIDR> --out captures\v2-observe.jsonl` 실행. "수신 전용 모드" 문구와 `listen` 로그 확인.
2. [ ] (선택) Wireshark를 조절기가 접속할 PC LAN 어댑터에서 캡처 시작. 필터 `tcp.port == 20000 or udp.port == 20000 or dns`.
3. [ ] 조절기: 전원 OFF → `외출` 5초 → LCD `AP`. 시각 기록.
4. [ ] PC Wi-Fi를 `krb_set`에 연결(비밀번호는 공식 기본값). 관리자 PowerShell:
   ```powershell
   netsh interface ipv4 set address name="Wi-Fi" static 192.168.200.2 255.255.255.0
   ping 192.168.200.1
   ```
   어댑터 이름이 `Wi-Fi`가 아니면 바꿔서 실행. `ping` 성공/실패 기록. 실패하면 진행하지 말고 보고.
5. [ ] (선택) Wi-Fi 어댑터에서 Wireshark 캡처 시작.
6. [ ] 승인 확인 후 `python tools\provision.py --ssid <2.4GHz SSID> --server-ip <PC_LAN_IP>`. 암호 두 번 입력(화면 미표시), 마스킹된 계획 확인, `SEND` 입력.
7. [ ] `krb_set`이 사라지는지, PC Wi-Fi가 끊기는지, 조절기 LCD 변화 기록.
8. [ ] PC Wi-Fi IP 원복 후 집 Wi-Fi/유선 LAN 복귀: `netsh interface ipv4 set address name="Wi-Fi" dhcp`
9. [ ] 조절기 LCD `PASS` 확인. PC LAN 어댑터 Wireshark에서 DNS(`igis...`, `nas4.<PC_IP>.nip.io`)와 TCP 20000 접속 확인.
10. [ ] 관찰자 콘솔·`captures\v2-observe.jsonl` 확인. 5~15분 관찰하는 동안 **패널 버튼을 누르지 않는다.**
11. [ ] 종료 후 세션 결과를 비식별 요약으로 공유. V3 진행 여부 결정.

## D. V3 — 최소 응답 세션 (G2 승인 후)

- [ ] V2 결과 검토 후 응답기 구현·검토.
- [ ] 승인 범위: ACK + `0003` 시간 응답, `0001` 프로파일별 응답(60WIFI는 ACK). 제어 명령 없음.
- [ ] 70분 이상(keepalive 1회 관찰) 또는 overnight 세션 가능 여부.
- [ ] 관찰 중 LCD 값(현재온도·희망온도 등)을 알려 줄 수 있는지. (01FF 오프셋 대조용)

## E. V4 — HA 설치·재프로비저닝 (G3 승인 후)

- [ ] HACS/마켓플레이스 사용자 저장소에 `https://github.com/SdrgonLee/LSR_NCTR` (유형 Integration) 추가 → **NCTR-60WIFI Local** 설치 → HA 재시작.
- [ ] 설정 → 기기 및 서비스 → 통합 추가 → **NCTR-60WIFI Local**: 허용 클라이언트(HA LAN 대역), 포트 20000, 수신 주소 확인. 화면의 서버 주소 `http://nas.<HA_IP>.nip.io` 기록.
- [ ] PC에서 실행 중인 `respond.py`/`observe.py` 중지 (응답기 창이 열려 있으면 닫는다).
- [ ] 조절기 **전원 OFF → `외출` 5초** → `AP`, PC Wi-Fi를 `krb_set`에 연결, 관리자 PowerShell에서 `192.168.200.2/24` 고정, `ping 192.168.200.1`.
- [ ] `python tools\provision.py --ssid <2.4GHz SSID> --server-ip <HA_IP>` → `SEND` 입력 → PC Wi-Fi를 원래 설정(`192.168.1.224/24`)으로 원복.
- [ ] HA에서 연결 binary_sensor가 켜지고 현재 실내온도·설정온도·운전 모드 등이 LCD와 일치하는지 확인. 제어 엔티티는 아직 없어야 정상(V4 읽기 전용).
- [ ] HA 재시작 후 재연결 확인, 24시간 안정성 확인.

## F. 비식별·보안 규칙

- [ ] Wi-Fi 비밀번호는 `provision.py` 프롬프트에만 입력한다. 명령줄 인자·파일·채팅·스크린샷 금지.
- [ ] `captures/` 파일과 PCAP은 원본 그대로 공유하지 않는다. 요약은 `verification-plan.md` 11절 형식으로.
- [ ] 노드 ID·MAC·4자리 등록 코드·앱 계정·토큰·집 공인 IP·SSID 원문을 문서·채팅에 남기지 않는다.
- [ ] 관찰 로그의 `0000`/`0001` 본문은 도구가 자동으로 지운다. 그래도 공유 전 파일을 한 번 확인한다.

## G. 복구 카드 (문제가 생기면)

1. 조절기 전원 OFF → `외출` 5초 → `AP` 모드.
2. 공식 앱에서 Wi-Fi 설정을 다시 진행한다. → `SCON`·`ABCD`가 제조사 서버로 돌아간다.
3. 공식 앱 재설정이 안 되면 조절기를 몇 분 두었다가 같은 절차를 반복한다. 실패해도 버튼·LCD·보일러 제어는 유지된다.
4. PC Wi-Fi IP 원복: `netsh interface ipv4 set address name="Wi-Fi" dhcp`
5. 관찰자·프로비저닝 도구는 `Ctrl+C` 또는 창을 닫아 종료한다.
