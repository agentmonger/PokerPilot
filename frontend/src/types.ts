// Copyright (C) 2026 PokerPilot contributors
// SPDX-License-Identifier: AGPL-3.0-only
export interface LinkedTicket {
  // human direction from this ticket's POV, e.g. "blocks" / "is blocked by"
  relation: string
  key: string
  summary: string
  status: string
}

export interface Ticket {
  key: string
  summary: string
  description: string
  // Jira browse URL — present in real-Jira mode, null in DEMO_MODE
  url?: string | null
  type: string
  status: string
  assignee: string | null
  reporter: string | null
  story_points: number | null
  labels: string[]
  sprint: string | null
  comments: string[]
  links: LinkedTicket[]
  // every other Jira field this instance exposes, by display name —
  // "Acceptance Criteria", "Priority"... per-project custom fields
  // land here without a schema change
  extra: Record<string, string>
}

export type Phase =
  | 'refining'
  | 'voting'
  | 'revealed'
  | 'discussion'
  | 'proposed'
  | 'committed'

export interface Participant {
  name: string
  is_scrum_master: boolean
}

// one ticket's estimation round inside a session
export interface RoundState {
  ticket_key: string
  phase: Phase
  votes: Record<string, number>
  discussion_notes: string[]
  proposed_points: number | null
  proposed_comment: string | null
  agent_log: string[]
  // unix seconds of the last public chat line — drives the SM's
  // "ready for review" idle cue (env-tunable via IDLE_REVIEW_SEC)
  last_chat_at: number | null
  idle_review_sec: number
  committed: boolean
  closed: boolean
  // unix seconds — SM's timebox deadline; clients count down locally
  timer_ends_at: number | null
  // a spread-analysis turn is in flight between reveal and proposal —
  // the UI shows a thinking cue instead of dead silence
  analyzing: boolean
}

// the meeting: participants + ticket pool + rounds
export interface TicketChange {
  id: string
  ticket_key: string
  field: string
  value: string
  reason: string
}

export interface SessionState {
  session_id: string
  participants: Participant[]
  tickets: Ticket[]
  last_query: string
  active_ticket: string | null
  rounds: Record<string, RoundState>
  agent_log: string[]
  // participant the SM offered the role to — they must accept/decline
  delegate_offer: string | null
  // agent-proposed ticket edits awaiting SM approval
  proposed_changes: TicketChange[]
  // names waiting for the SM to let them in
  pending: string[]
}

export interface ServerMessage {
  event:
    | 'state'
    | 'agent'
    | 'error'
    | 'committed'
    | 'whisper'
    | 'joined'
    | 'reviewed'
    | 'changes_applied'
    | 'search_results'
    | 'session_ended'
  state?: SessionState
  message?: string
  // search_results: SM-private staging — never broadcast; add_ticket
  // promotes one of these into the shared bucket (state.tickets)
  tickets?: Ticket[]
  // session_ended carries everyone who joined during the session —
  // leavers get credit on the wrap-up screen too
  names?: string[]
}

export const FIBONACCI_DECK = [1, 2, 3, 5, 8, 13, 21]
