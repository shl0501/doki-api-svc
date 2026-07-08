---
schema_version: "llmwiki-1.0"
type: "index"
title: "LLM Entry"
description: "Entry pointer that routes to the LLMWiki index router"
status: "current"
related_docs:
  - "index.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-07-09"
---
# LLM Entry

작업을 시작하는 LLM은 [Index](index.md)의 Task Routing 표를 따라 필요한 문서만 읽는다. 전체 wiki를 읽지 않는다. wiki 문서를 **작성**할 때만 [Policy](policy.md)를 먼저 읽는다.
