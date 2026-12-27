#!/usr/bin/env python3
"""Save every newsletter's prompt and sources from Notion to prompts/ (gitignored).

Notion is the main version. A local file that was edited since the last pull is kept, not
overwritten, unless you pass --force.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

from dotenv import load_dotenv

from notion import fetch_newsletters

FOLDER = Path(__file__).parent / "prompts"
STATE = FOLDER / ".pulled.json"


def digest(text: str) -> str:
  return hashlib.sha256(text.encode()).hexdigest()


def save(path: Path, text: str, pulled: dict, force: bool) -> str:
  old = path.read_text() if path.exists() else None
  if old == text:
    status = "unchanged"
  elif old is not None and digest(old) != pulled.get(path.name) and not force:
    return "KEPT your local edits (not in Notion yet)"
  else:
    path.write_text(text)
    status = "saved"
  pulled[path.name] = digest(text)
  return status


def main():
  load_dotenv()
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--force", action="store_true", help="Overwrite local edits")
  args = parser.parse_args()
  FOLDER.mkdir(exist_ok=True)
  pulled = json.loads(STATE.read_text()) if STATE.exists() else {}
  for row in fetch_newsletters(status=None):
    name = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", row.name.lower())).strip("-")
    for suffix, text in ((".md", row.prompt.strip()), (".sources.txt", "\n".join(row.sources))):
      path = FOLDER / f"{name}{suffix}"
      print(f"{path.name}: {save(path, text + chr(10), pulled, args.force)}")
  STATE.write_text(json.dumps(pulled, indent=2) + "\n")


if __name__ == "__main__":
  main()
