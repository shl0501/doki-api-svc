---
schema_version: "llmwiki-1.0"
id: "RAW-GYM-TRAINER-20261007-001"
type: "raw"
title: "Gym Trainer Character Registration"
description: "Register a separate gym trainer with inactive flags and authored stage content"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "character"
related_docs:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-07"
ingested_into: []
---
# Gym Trainer Character Registration

## Raw Input

사용자는 백엔드에 헬스장 트레이너 캐릭터 하나를 만들라고 했다. 기존 헬스장 인포 직원 최유나와는 직업이 다르다. 직업이 실제 만남 장소와 사용자 역할에 드러나는 로맨스, 실제 같은 장소에서 만나는 컨셉, 사진은 필요한 시점을 먼저 기록한다는 기존 요청을 이어받았다.

## Agent Notes

한지우(26세, 170cm, ENFJ)를 첫 PT를 받는 성인 회원의 담당 트레이너로 설정했다. 첫 상담, 몇 주 뒤 수업 종료 후 대화, PT 과정 종료 뒤 개인적인 약속의 3단계다. 프로필·TMI 4개·도입·선택·도착을 한국어로 저작하고 사진 9컷은 제작 시점만 기록했다. 자산과 chat-svc 발행이 없어 세 활성 플래그는 false다.

온보딩 문서의 backoffice 슬롯 발급 절차와 ADR-0029/등록 마이그레이션 109·116의 api-svc 발급 방식에는 이미 알려진 차이가 있다. 기존 등록 마이그레이션을 따른다. 새로운 chat-svc 발행 또는 운영 배포를 완료했다고 주장하지 않는다.

## Required Follow-up

빈 DB는 기존 시드 숫자 ID 충돌 방지 계약에 따라 건너뛴다. 정식 배포 후 seed snapshot을 갱신한다. 사진·영상·음성 묶음과 backoffice 저작/검수/발행이 준비되면 UID를 대조하고 활성화한다.

## User Correction

사용자가 “헬스 트레이너가 아니라 헬스장 인포직원(알바)”로 정정했다. 위의 최초 트레이너 설정은 이 요청으로 대체한다. 이름·기본 신상·UID는 유지하고 직업, 첫 회원 등록 상담, 운동 중 눈맞춤, 퇴근길 우연한 만남으로 단계와 프로필·TMI·사진 브리프를 수정했다. 이전 PT 담당 설정을 현재 설정으로 재사용하지 않는다.

## Stage Scene Correction

사용자가 2단계는 “스트레칭 알려드릴까요?”라고 먼저 다가오는 이야기, 3단계는 불이 꺼지고 퇴근하는 그녀에게 내가 먼저 말을 거는 느낌으로 정정했다. 이전 인포 데스크 대화·편의점 우연한 만남을 대체한다. 1단계와 식별자는 유지하며, 2·3단계의 도입·선택 응답·도착·목표·소개·TMI·사진 제작 시점을 함께 맞췄다. 인포 알바가 평소 본인이 하던 간단한 스트레칭을 보여 주는 설정으로 직업을 유지한다.

## Photo Assignment

사용자가 한지우의 인포 데스크 사진을 1단계 사진, 별도의 인포 데스크 사진을 대표 사진, 보라색 긴팔 운동복을 입고 매트에 앉은 사진을 2단계 사진으로 지정했다. 원본을 변경하지 않고 저장하고, 배포 잡의 `profile_photo`·`stage_photo` 슬롯에 연결했다. 사진의 복장과 자세에 맞춰 1·2단계 도착 장면과 제작 메모를 수정했다. 환경별 숫자 id를 추측하지 않고 handle로 실제 id를 조회한 뒤 S3 키를 만든다. 이야기 속 추가 PHOTO 패널 3컷과 단계 대표 사진은 별개다. 운영 업로드나 배포 완료를 의미하지 않는다.

## Stage 3 Opening Correction

사용자가 퇴근하는 지우를 내가 잠깐 앉히고, 그녀의 첫 대사가 왜 불렀는지 묻는 느낌이길 원했다. 출입구 옆 벤치에 잠깐 앉아 달라고 제안하고, 지우가 앉은 뒤 “왜 불렀어요? 할 말 있어요?”로 시작하도록 도입·선택·도착·목표·TMI·사진 브리프를 수정했다. 제작 오프닝은 presentation.ending_line과 ARRIVAL에 기록하며, 아직 실제 chat-svc 첫 음성 대사를 발행한 상태는 아니다.

## Stage 3 Photo Assignment

사용자가 흰 집업 차림으로 실내 운동 벤치에 앉아 턱을 괸 사진을 3단계 대표 사진으로 지정했다. 원본을 보존하고 stage_photo/3 자리에 연결했다. 사진에 맞춰 장소를 마감 조명이 남은 실내 운동 벤치로 맞추고, 내가 먼저 불러 잠깐 앉힌 뒤 “왜 불렀어요? 할 말 있어요?”로 시작하는 흐름은 유지했다. 이전 출입구 밖 벤치·가디건 제작 메모는 이 설정으로 대체한다.


## Stage 1 Videos and Deployment Request

사용자가 지정한 실패·오프닝·성공 영상 원본을 바이트 변경 없이 저장했다. 상세 해시와 역할은 `data/character_media_uploads/han-jiwoo-videos.json`에 기록한다. 성공·실패 영상은 `stage_success`·`stage_fail`로 1단계에 연결한다. 고정 오프닝 재생은 기존 단계 미리보기와 다른 기능이다. 오프닝 원본은 보관하며 전용 슬롯·클라이언트 재생 연결은 후속 작업으로 남긴다.

사용자가 영상통화 영상 생성 준비를 위한 서버 배포를 요청했다. 최신 main의 힌디어 migration 125 뒤에 등록 migration을 126으로 배치한다. dev 배포에서 캐릭터와 3단계 ID를 발급하고 사진·결과 영상·프로필·이야기를 적재한다. 음성·통화 클립·chat-svc 발행 전까지 공개·통화·채팅 활성 플래그는 false다. 배포 완료 여부는 실제 CI와 배포 잡 결과로 확인한다.

## Stage 2 Outcome Video Assignment

사용자는 `grok-video-90f49480-d5fd-43af-91ab-dfcc11065854.mp4`를 스테이지 2 성공 영상으로, 같은 이름의 ` (1).mp4`를 스테이지 2 실패 영상으로 지정했다. 두 원본을 보존하고 해당 단계 결과 슬롯에 연결한다. 1단계 결과 영상과 고정 오프닝 보관 정책은 유지한다.

사용자는 같은 파일 이름의 ` (2).mp4`를 스테이지 2 소개 영상으로 추가 지정했다. 소개 원본은 1단계 오프닝과 같은 `stage_opening` 제작 자료로 보관한다. 자동 재생 연결 여부는 성공·실패 결과 슬롯과 구분한다.
