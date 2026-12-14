// @vitest-environment jsdom
// PeekModal — real-Jira tickets get an "Open in Jira" jump button;
// demo tickets (url unset) don't.
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import PeekModal from '../src/components/PeekModal'
import type { Ticket } from '../src/types'

const TICKET: Ticket = {
  key: 'PROJ-42',
  summary: 's',
  description: 'd',
  type: 'Story',
  status: 'Backlog',
  assignee: null,
  reporter: null,
  story_points: null,
  labels: [],
  sprint: null,
  comments: [],
  links: [],
  extra: {},
}

afterEach(cleanup)

describe('PeekModal Jira link', () => {
  it('shows an Open-in-Jira button when the ticket has a url', () => {
    render(
      <PeekModal
        ticket={{
          ...TICKET,
          url: 'https://x.atlassian.net/browse/PROJ-42',
        }}
        isActive={false}
        onClose={vi.fn()}
      />
    )
    const a = screen.getByRole('link', { name: /Open in Jira/ })
    expect(a).toHaveProperty(
      'href',
      'https://x.atlassian.net/browse/PROJ-42'
    )
    expect(a).toHaveProperty('target', '_blank')
  })

  it('hides the button for demo tickets (no url)', () => {
    render(
      <PeekModal
        ticket={TICKET}
        isActive={false}
        onClose={vi.fn()}
      />
    )
    expect(screen.queryByRole('link')).toBeNull()
  })
})
