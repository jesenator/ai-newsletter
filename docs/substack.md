# The public Substack version

- **Settings:** the row with status `Substack` in the Notion newsletter database. The page body is
  the prompt, and Sources and Model work like the other newsletters'. Edits apply to the next issue.
- **Footer:** `substack_footer.md`. `{model}` becomes the name of the model that wrote the issue.
- **Code:** `publish_substack.py` writes the issue, converts it to Substack's format and posts it.
- **On/off switch:** the GitHub Actions variable `SUBSTACK_MODE` (`off`, `draft` or `publish`).
- **Login:** the GitHub secret `SUBSTACK_COOKIES`, a browser cookie string. It expires, and then
  the job fails until it is replaced.
- **Fragile:** posting uses the unofficial `python-substack` library. Substack has no official
  posting API, so this can break without notice.
- **No double posts:** `data/substack/posted_<date>.json` stops the same day being posted twice. It
  is written before the publish call on purpose: if that call fails, check Substack before deleting it.
- **Local copies:** `python pull_prompts.py` saves every newsletter's prompt and sources to
  `prompts/`, which is gitignored because this repo is public. Notion stays the main version.
