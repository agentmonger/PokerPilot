// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
// rough JQL detector — Enter routes English to Ask AI, JQL runs raw.
// deliberately narrow: field names/operators only, so "tickets in
// progress" still counts as English (worst case a miss -> Ask AI)
const JQL_HINT =
  /[=~()]|\b(and|or|not|order\s+by|was|changed|issuetype|status|project|assignee|reporter|sprint|label|priority|story\s+point)\b/i

export const looksLikeJQL = (t: string) => JQL_HINT.test(t)
