# Download Stall Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent stalled Telegram downloads from blocking the queue forever, recover stale tasks on startup, and avoid treating zero-byte or incomplete files as already processed.

**Architecture:** Keep the existing queue/worker model and SQLite schema, but make worker execution bounded by timeout and recovery logic. Add small database helpers for stale-task reset, and tighten monitor dedupe checks so only completed, non-empty files count as processed.

**Tech Stack:** Python, Flask, Telethon, SQLite, unittest

---

### Task 1: Add failing tests for stale recovery and processed-file validation

**Files:**
- Modify: `tests/test_database_schema.py`
- Test: `tests/test_database_schema.py`

- [ ] **Step 1: Write the failing tests**
- [ ] **Step 2: Run the targeted tests and verify they fail for the expected reason**
- [ ] **Step 3: Implement the minimal database-side changes to satisfy the tests**
- [ ] **Step 4: Re-run the targeted tests and verify they pass**

### Task 2: Add failing tests for bounded download execution

**Files:**
- Modify: `tests/test_monitor_runtime.py`
- Test: `tests/test_monitor_runtime.py`
- Modify: `main.py`

- [ ] **Step 1: Write the failing test showing a stalled real download is marked failed instead of blocking forever**
- [ ] **Step 2: Run the targeted test and verify it fails for the expected reason**
- [ ] **Step 3: Implement timeout handling around the real download path**
- [ ] **Step 4: Re-run the targeted test and verify it passes**

### Task 3: Restore queue health on startup

**Files:**
- Modify: `database.py`
- Modify: `main.py`
- Test: `tests/test_database_schema.py`

- [ ] **Step 1: Write the failing test for resetting stale `pending` and `downloading` tasks**
- [ ] **Step 2: Run the targeted test and verify it fails for the expected reason**
- [ ] **Step 3: Implement startup recovery for stale tasks**
- [ ] **Step 4: Re-run the targeted test and verify it passes**

### Task 4: Final verification

**Files:**
- Test: `tests/test_database_schema.py`
- Test: `tests/test_monitor_runtime.py`

- [ ] **Step 1: Run the focused regression test files**
- [ ] **Step 2: Run the full test suite if the focused tests pass**
- [ ] **Step 3: Review the diff for scope control**
