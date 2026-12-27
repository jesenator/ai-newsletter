#!/usr/bin/env python3
"""Write the public newsletter issue and post it to Substack.

Usage:
  python publish_substack.py                    # Write the issue only
  python publish_substack.py --mode draft       # Write it and create an unpublished draft
  python publish_substack.py --mode publish     # Write it, publish it and email subscribers
  python publish_substack.py --from-file X.html # Use an existing issue instead of writing one

Posting needs SUBSTACK_COOKIES. See docs/substack.md.
"""

import argparse
import asyncio
import json
import os
import re
from dataclasses import replace
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag
from dotenv import load_dotenv

from notion import NewsletterConfig, fetch_newsletters, format_log_entry, update_log
from utils import clean_html_output, now_pacific, open_in_browser, save_newsletter

NAME = "Jesse's AI Newsletter"
PUBLICATION_URL = "https://jesseainewsletter.substack.com"
NOTION_STATUS = "Substack"  # the email job only runs "Active" rows, so it skips this one

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data" / "substack"

HIGHLIGHT = "#fef08a"
SECTION_COLOR = "#1e48b8"
MIN_STORIES = 3
FOOTER_FILE = ROOT / "substack_footer.md"  # paragraphs and [text](link) only; {model} is filled in

SKIP_TAGS = {"svg", "img", "style", "script", "footer", "h1", "head"}
INLINE_MARKS = {"strong": "strong", "b": "strong", "em": "em", "i": "em", "code": "code"}


def load_config() -> tuple[NewsletterConfig, str]:
  """Return the settings from the Notion row with status "Substack", and that row's page id."""
  rows = fetch_newsletters(status=NOTION_STATUS)
  if len(rows) != 1:
    raise SystemExit(f'ERROR: Expected one Notion row with status "{NOTION_STATUS}", found {len(rows)}')
  row = rows[0]
  if not row.prompt.strip() or not row.sources:
    raise SystemExit("ERROR: The Notion row has no prompt or no sources")
  # page_id names the folder that issues are saved in, and the public name has no "(Substack)"
  return replace(row, page_id="substack", name=NAME, emails=[]), row.page_id


# --- HTML to Substack's document format ---

def _text(value: str, marks: list[dict]) -> dict:
  node = {"type": "text", "text": value}
  if marks:
    node["marks"] = marks
  return node


def _inline(node, marks: list[dict] | None = None) -> list[dict]:
  """Flatten inline HTML into text nodes. Nested lists are handled by _list."""
  marks = marks or []
  if isinstance(node, NavigableString):
    if type(node) is not NavigableString:  # comments, doctype
      return []
    value = re.sub(r"\s+", " ", str(node))
    return [_text(value, marks)] if value else []
  if node.name in SKIP_TAGS or node.name in ("ul", "ol"):
    return []
  if node.name == "br":
    return [_text("\n", [])]  # _with_breaks turns these into real line breaks

  new = None
  if node.name in INLINE_MARKS:
    new = {"type": INLINE_MARKS[node.name]}
  elif node.name == "mark":
    new = {"type": "highlight", "attrs": {"color": HIGHLIGHT}}
  elif node.name == "a" and node.get("href", "").startswith(("http://", "https://")):
    new = {"type": "link", "attrs": {"href": node["href"]}}
  if new and new["type"] not in [m["type"] for m in marks]:
    marks = marks + [new]
  return [out for child in node.children for out in _inline(child, marks)]


def _tidy(nodes: list[dict]) -> list[dict]:
  """Collapse repeated spaces and line breaks across nodes and trim both ends."""
  out: list[dict] = []
  for node in nodes:
    value = node["text"]
    if value == "\n" and out:
      out[-1]["text"] = out[-1]["text"].rstrip(" ")
    if not out or out[-1]["text"].endswith((" ", "\n")):
      value = value.lstrip(" \n")
    if value:
      out.append({**node, "text": value})
  while out:
    out[-1]["text"] = out[-1]["text"].rstrip(" \n")
    if out[-1]["text"]:
      break
    out.pop()
  return out


def _with_breaks(nodes: list[dict]) -> list[dict]:
  return [{"type": "hard_break"} if n["text"] == "\n" else n for n in nodes]


def _paragraph(nodes: list[dict]) -> dict | None:
  nodes = _with_breaks(_tidy(nodes))
  return {"type": "paragraph", "content": nodes} if nodes else None


def _story(li: Tag) -> dict:
  """Split one story into its title, sources and text."""
  title = li.find(class_="item-title")
  if title is not None and title.find_parent("li") is not li:
    title = None
  sources = [s for s in li.find_all(class_="source") if s.find_parent("li") is li]
  # Sometimes the link is around the source tag instead of inside it
  sources = [s.parent if s.parent.name == "a" else s for s in sources]
  story = {
    "title": _tidy(_inline(title)) if title is not None else [],
    "sources": [n for n in (_tidy(_inline(s)) for s in sources) if n],
  }
  for el in [title, *sources]:
    if el is not None:
      el.extract()
  story["text"] = _tidy(_inline(li))
  return story


def _with_mark(nodes: list[dict], mark: dict) -> list[dict]:
  """Add a mark to every text node, replacing any mark of the same type."""
  return [{**n, "marks": [m for m in n.get("marks", []) if m["type"] != mark["type"]] + [mark]} for n in nodes]


def _story_blocks(story: dict, nested: list[dict]) -> list[dict]:
  """A story as one paragraph: bold title, then on a new line its source tags and text."""
  title = _with_mark([n for n in story["title"] if n["text"] != "\n"], {"type": "strong"})
  body: list[dict] = []
  for source in story["sources"]:
    body += _with_mark(source, {"type": "code"}) + [_text(" ", [])]
  body = _with_breaks(_tidy(body + story["text"]))
  content = title + ([{"type": "hard_break"}] if title and body else []) + body
  return ([{"type": "paragraph", "content": content}] if content else []) + nested


def _section_heading(el: Tag) -> dict | None:
  content = _with_mark(_tidy(_inline(el)), {"type": "textStyle", "attrs": {"color": SECTION_COLOR}})
  content = [{**n, "text": n["text"].upper()} for n in content if n["text"] != "\n"]
  return {"type": "heading", "attrs": {"level": 4}, "content": content} if content else None


def _list(el: Tag, top: bool = False) -> dict | None:
  """A list. Each item of a top-level list is a story, which `lay_out` later unwraps."""
  items = []
  for li in el.find_all("li", recursive=False):
    nested = [_list(sub) for sub in li.find_all(["ul", "ol"]) if sub.find_parent("li") is li]
    nested = [n for n in nested if n]
    if top:
      content = _story_blocks(_story(li), nested)
    else:
      content = [c for c in [_paragraph(_inline(li)), *nested] if c]
    if content:
      items.append({"type": "list_item", "content": content})
  kind = "ordered_list" if el.name == "ol" else "bullet_list"
  return {"type": kind, "content": items} if items else None


def _blocks(parent: Tag) -> list[dict]:
  blocks: list[dict] = []
  loose: list[dict] = []

  def flush():
    paragraph = _paragraph(loose)
    if paragraph:
      blocks.append(paragraph)
    loose.clear()

  for el in parent.children:
    if isinstance(el, NavigableString):
      loose.extend(_inline(el))
      continue
    if el.name in SKIP_TAGS:
      continue
    # An unclosed date div can swallow the whole issue, so only skip a real date line
    if "date" in el.get("class", []) and not el.find("li"):
      continue
    if el.name in ("h2", "h3", "h4"):
      flush()
      block = _section_heading(el)
      if block:
        blocks.append(block)
    elif el.name in ("ul", "ol"):
      flush()
      block = _list(el, top=True)
      if block:
        blocks.append(block)
    elif el.name == "p" or (el.name == "div" and not el.find(["h2", "h3", "ul", "ol", "p", "div"])):
      flush()
      block = _paragraph(_inline(el))
      if block:
        blocks.append(block)
    elif el.name in ("div", "section", "main", "article", "header", "body"):
      flush()
      blocks.extend(_blocks(el))
    else:
      loose.extend(_inline(el))
  flush()
  return blocks


def footer_blocks(model: str) -> list[dict]:
  # "anthropic/claude-opus-5.6" -> "Claude Opus 5.6"
  name = " ".join(w if w[0].isdigit() else w.capitalize() for w in model.split("/")[-1].split("-") if w)
  blocks = []
  for part in FOOTER_FILE.read_text().replace("{model}", name or "an AI model").split("\n\n"):
    nodes, end = [], 0
    for link in re.finditer(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", part):
      nodes.append(_text(part[end:link.start()], []))
      nodes.append(_text(link[1], [{"type": "link", "attrs": {"href": link[2]}}]))
      end = link.end()
    nodes.append(_text(part[end:], []))
    block = _paragraph([{**n, "text": re.sub(r"\s+", " ", n["text"])} for n in nodes if n["text"]])
    if block:
      blocks.append(block)
  return blocks


def html_to_post(html: str) -> tuple[str | None, dict]:
  """Return (headline, Substack document) for a generated issue."""
  soup = BeautifulSoup(html, "html.parser")
  meta = soup.find("meta", attrs={"name": "headline"})
  headline = re.sub(r"\s+", " ", (meta.get("content") or "")).strip() if meta else ""
  blocks = _blocks(soup.body or soup)
  blocks.append({"type": "horizontal_rule"})
  model = soup.find("meta", attrs={"name": "model"})
  blocks += footer_blocks((model.get("content") or "") if model else "")
  return headline or None, {"type": "doc", "content": blocks}


def check_document(doc: dict) -> None:
  """Drop stories with no source link, and refuse to post what isn't a full issue."""
  kept = 0
  for block in doc["content"]:
    if not block["type"].endswith("_list"):
      continue
    linked = [s for s in block["content"] if '"type": "link"' in json.dumps(s)]
    if len(linked) < len(block["content"]):
      print(f"Dropped {len(block['content']) - len(linked)} stories with no source link")
    block["content"] = linked
    kept += len(linked)
  if kept < MIN_STORIES:
    raise ValueError(f"Only {kept} sourced stories found, expected at least {MIN_STORIES}")

  # Remove emptied lists, then headings left with nothing under them
  blocks = [b for b in doc["content"] if not b["type"].endswith("_list") or b["content"]]
  doc["content"] = [
    b for b, after in zip(blocks, blocks[1:] + [{"type": "end"}])
    if b["type"] != "heading" or after["type"] not in ("heading", "horizontal_rule", "end")
  ]


def lay_out(doc: dict) -> None:
  """Unwrap the story lists into plain paragraphs."""
  out: list[dict] = []
  for block in doc["content"]:
    if block["type"].endswith("_list"):
      out += [b for item in block["content"] for b in item["content"]]
      continue
    out.append(block)
  doc["content"] = out


# --- Posting ---

def post_to_substack(title: str, subtitle: str, doc: dict, mode: str, record: Path) -> None:
  from substack import Api
  from substack.post import Post

  cookies = os.getenv("SUBSTACK_COOKIES")
  if not cookies:
    raise SystemExit("ERROR: SUBSTACK_COOKIES is not set")
  api = Api(cookies_string=cookies, publication_url=PUBLICATION_URL, timeout=60)
  post = Post(title=title, subtitle=subtitle, user_id=api.get_user_id())
  post.draft_body = doc
  draft_id = api.post_draft(post.get_draft())["id"]
  print(f"Created draft: {PUBLICATION_URL}/publish/post/{draft_id}")
  if mode == "draft":
    return

  api.prepublish_draft(draft_id)
  # Recorded before publishing: if the call times out, a rerun must not email everyone twice.
  record.write_text(json.dumps({"draft_id": draft_id, "title": title}, indent=2) + "\n")
  api.publish_draft(draft_id, send=True, share_automatically=False)
  print("Published and emailed to subscribers")


async def write_issue() -> str:
  from generate import generate_newsletter_for_config
  config, notion_page = load_config()
  content, cost = await generate_newsletter_for_config(config)
  try:
    update_log(notion_page, format_log_entry([], cost=cost))
  except Exception as e:
    print(f"WARNING: Could not update the Notion log: {e}")
  if not content:
    raise SystemExit("ERROR: No content generated")
  # Kept in the saved issue so the footer names the model that wrote it
  return clean_html_output(content).replace("<head>", f'<head>\n<meta name="model" content="{config.model}">', 1)


def main():
  load_dotenv()
  parser = argparse.ArgumentParser(description="Write the public newsletter and post it to Substack")
  parser.add_argument("--mode", choices=["write", "draft", "publish"], default="write")
  parser.add_argument("--from-file", type=Path, help="Use this HTML issue instead of writing one")
  parser.add_argument("--open", action="store_true", help="Open the issue in a browser")
  args = parser.parse_args()

  now = now_pacific()
  day = now.strftime("%Y-%m-%d")
  DATA_DIR.mkdir(parents=True, exist_ok=True)
  record = DATA_DIR / f"posted_{day}.json"
  if args.mode == "publish" and record.exists():
    print(f"Already posted today ({record.name}), nothing to do")
    return

  if args.from_file:
    html = args.from_file.read_text()
  else:
    html = asyncio.run(write_issue())
    path = save_newsletter(DATA_DIR, html, day)
    print(f"Saved to: {path}")
    if args.open:
      open_in_browser(path)

  headline, doc = html_to_post(html)
  check_document(doc)
  lay_out(doc)
  date_line = f"{now.strftime('%A, %B')} {now.day}, {now.year}"
  title = headline or f"AI news for {date_line}"
  print(f"Title: {title}\nSubtitle: {date_line}")
  if args.mode != "write":
    post_to_substack(title, date_line, doc, args.mode, record)


if __name__ == "__main__":
  main()
