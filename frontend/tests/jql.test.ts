import { describe, expect, it } from 'vitest'
import { looksLikeJQL } from '../src/lib/jql'

// Enter routing: English -> Ask AI (translate), JQL -> raw search.
// The detector must catch real JQL but never swallow plain English.
describe('looksLikeJQL', () => {
  it.each([
    'get all open tickets',
    'tickets in progress',
    'show me the login bug',
    'what is left unestimated',
    'list the stories', // "stories" is not "story point" — stays English
  ])('treats English as natural language: %s', (t) => {
    expect(looksLikeJQL(t)).toBe(false)
  })

  it.each([
    'project = SCRUM AND status = "To Do"',
    'summary ~ "login"',
    'status in ("To Do", "In Progress")',
    'assignee is empty',
    'sprint in openSprints()',
    '"Story point estimate" IS EMPTY',
    'project = SCRUM order by priority desc',
  ])('detects JQL: %s', (t) => {
    expect(looksLikeJQL(t)).toBe(true)
  })
})
