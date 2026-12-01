# trigger/

Cloudflare Worker (`ai-newsletter-trigger`) that starts the Daily Newsletter workflow at
13:52 UTC through `workflow_dispatch` with `trigger: cloudflare`. GitHub's `schedule`
trigger was firing 3 to 14+ hours late (Oct to Nov 2026), so it is only a backup now and
skips itself if a Cloudflare-triggered run already succeeded that day.

- Deploy: `cd trigger && wrangler deploy`
- Token: `wrangler secret put GITHUB_TOKEN` (fine-grained, this repo only, Actions read/write).
  When it expires, dispatches fail with 401 and the late backup run sends instead.
- Logs: Cloudflare dashboard > Workers > ai-newsletter-trigger > Logs, or `wrangler tail`.
