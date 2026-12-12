## What & why

<!-- One or two sentences: what does this change and why is it needed? Link the issue if there is one. -->

## How

<!-- Brief description of the approach. Note anything reviewers should look at carefully. -->

## Checklist

- [ ] `cd backend && python -m pytest tests/ -q` passes
- [ ] `cd frontend && npm test` passes
- [ ] `cd frontend && npx tsc --noEmit` passes
- [ ] New/changed ws behavior has a test in `backend/tests/`
- [ ] No `.env`, secrets, or machine-specific config committed
- [ ] I agree to the Contributor License Agreement in `CONTRIBUTING.md`
      (required — PokerPilot is dual-licensed AGPL-3.0 + commercial)
