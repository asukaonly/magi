#!/usr/bin/env bash
# The workflow list exposes new runs before GitHub's branch/SHA search index.
set -euo pipefail
export RELEASE_CI_SHA="${1:?Missing release SHA}"
export RELEASE_CI_EVENT="${2:-}"
export RELEASE_CI_CONCLUSION="${3:-}"
gh api 'repos/{owner}/{repo}/actions/workflows/ci.yml/runs?per_page=100' --paginate --jq '
  .workflow_runs[] |
  select(.head_sha == env.RELEASE_CI_SHA and .head_branch == "main") |
  select(.event == "push" or .event == "workflow_dispatch" or .event == "schedule") |
  select(env.RELEASE_CI_EVENT == "" or .event == env.RELEASE_CI_EVENT) |
  select(env.RELEASE_CI_CONCLUSION == "" or .conclusion == env.RELEASE_CI_CONCLUSION) |
  .id'
