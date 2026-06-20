# kurigram_for_n8n Development Guidelines

Auto-generated from all feature plans. Last updated: 2026-04-08

## Active Technologies

- Python 3.11+ (asyncio throughout) (001-fleet-orchestrator)

## Project Structure

```text
backend/
frontend/
tests/
```

## Commands

cd src [ONLY COMMANDS FOR ACTIVE TECHNOLOGIES][ONLY COMMANDS FOR ACTIVE TECHNOLOGIES] pytest [ONLY COMMANDS FOR ACTIVE TECHNOLOGIES][ONLY COMMANDS FOR ACTIVE TECHNOLOGIES] ruff check .

## Code Style

Python 3.11+ (asyncio throughout): Follow standard conventions

## Recent Changes

- 003-safety-humanization-modernization: time-scale Clock (virtual 24h = real 30min at
  TIME_SCALE=48), ported micro-humanizer + typo injection, weekly schedule/presence,
  mature/Premium cap profiles + api_id/subnet aggregate budgets, enforced datacenter-ASN
  & anti-ring gates, atomic Lua rate-limit, FloodWait 300s+escalation, unified RetryPolicy.
- 001-fleet-orchestrator: Added Python 3.11+ (asyncio throughout)

<!-- MANUAL ADDITIONS START -->
<!-- MANUAL ADDITIONS END -->
