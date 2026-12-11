export interface Ticket {
  key: string
  summary: string
  description: string
  type: string
  status: string
  assignee: string | null
  reporter: string | null
  story_points: number | null
  labels: string[]
  sprint: string | null
  comments: string[]
}

export type Phase =
  | 'lobby'
  | 'voting'
  | 'revealed'
  | 'discussion'
  | 'proposed'
  | 'committed'

export interface Participant {
  name: string
  is_scrum_master: boolean
}

export interface SessionState {
  session_id: string
  ticket_key: string
  phase: Phase
  participants: Participant[]
  votes: Record<string, number>
  discussion_notes: string[]
  proposed_points: number | null
  agent_log: string[]
  committed: boolean
}

export interface ServerMessage {
  event: 'state' | 'agent' | 'error' | 'committed' | 'whisper'
  state?: SessionState
  message?: string
}

export const FIBONACCI_DECK = [1, 2, 3, 5, 8, 13, 21]
