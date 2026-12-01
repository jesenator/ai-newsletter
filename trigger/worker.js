// Starts the Daily Newsletter GitHub workflow on time.
// GitHub's own `schedule` trigger can fire many hours late, so this Cloudflare
// cron presses the workflow's "Run" button (workflow_dispatch) instead.
// The newsletter itself still runs on GitHub Actions.

const URL =
  "https://api.github.com/repos/jesenator/ai-newsletter/actions/workflows/newsletter.yml/dispatches";

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(trigger(env));
  },
};

async function trigger(env) {
  const res = await fetch(URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "ai-newsletter-trigger",
    },
    body: JSON.stringify({ ref: "main", inputs: { trigger: "cloudflare" } }),
  });
  if (!res.ok) {
    throw new Error(`GitHub dispatch failed: ${res.status} ${await res.text()}`);
  }
  console.log("Dispatched Daily Newsletter workflow");
}
