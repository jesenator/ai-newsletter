import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import publish_substack as ps
from notion import NewsletterConfig

ISSUE = """<html><head><meta name="headline" content="Big  news"></head><body><div class="container">
<h1>Title</h1><div class="date">Friday</div><p class="intro">Costs $3 to $5, *not* _more_.</p>
<h2><svg><path d="x"/></svg> Safety &amp; Policy</h2><ul>
<li><span class="item-title">One</span> <span class="source"><a href="https://a.com">A</a></span>
<span class="source"><a href="https://b.com">X: B</a></span> Text <mark>key <a href="https://c.com">bit</a></mark>.</li>
<li><span class="item-title">Two</span> <a href="https://d.com">D</a><img src="https://x.com/i.png"></li>
<li><a href="javascript:alert(1)">bad</a> <a href="https://e.com">E</a><ul><li>sub</li></ul></li>
</ul></div><footer>Email footer</footer></body></html>"""


@pytest.fixture(autouse=True)
def footer(monkeypatch, tmp_path):
  """A fixed footer, so editing the real one doesn't break the tests."""
  monkeypatch.setattr(ps, "FOOTER_FILE", tmp_path / "footer.md")
  ps.FOOTER_FILE.write_text("One\n\nTwo by {model}\n")


def text_of(node):
  return node.get("text", "") + "".join(text_of(c) for c in node.get("content", []))


def test_conversion():
  headline, doc = ps.html_to_post(ISSUE)
  blocks = doc["content"]
  assert headline == "Big news"
  assert [b["type"] for b in blocks] == ["paragraph", "heading", "bullet_list", "horizontal_rule", "paragraph", "paragraph"]
  assert text_of(blocks[0]) == "Costs $3 to $5, *not* _more_."
  assert text_of(blocks[1]) == "SAFETY & POLICY"
  items = blocks[2]["content"]
  assert [text_of(b) for b in items[0]["content"]] == ["OneA X: B Text key bit."]
  assert [n["type"] for n in items[0]["content"][0]["content"]][:2] == ["text", "hard_break"]
  assert [c["type"] for c in items[2]["content"]] == ["paragraph", "bullet_list"]
  raw = json.dumps(doc)
  assert "javascript:" not in raw and "Email footer" not in raw and "i.png" not in raw
  ps.check_document(doc)


def test_link_around_the_source_tag_is_kept():
  html = ISSUE.replace('<span class="source"><a href="https://a.com">A</a></span>',
                       '<a href="https://a.com"><span class="source">A</span></a>')
  assert ps.html_to_post(html) == ps.html_to_post(ISSUE)


def test_footer():
  ps.FOOTER_FILE.write_text("By [me](https://a.com) · [Code](https://b.com)\n\nWritten by {model},\nok.\n")
  first, second = ps.footer_blocks("anthropic/claude-opus-5.6")
  assert [n["text"] for n in first["content"]] == ["By ", "me", " · ", "Code"]
  assert first["content"][3]["marks"][0]["attrs"]["href"] == "https://b.com"
  assert text_of(second) == "Written by Claude Opus 5.6, ok."
  assert "an AI model" in text_of(ps.footer_blocks("")[1])


def test_line_breaks_inside_a_story_are_kept():
  html = ISSUE.replace("Text <mark>", "<br>Points: <br/><br> • a<br>• b <mark>")
  story = ps.html_to_post(html)[1]["content"][2]["content"][0]["content"][0]["content"]
  assert "".join("|" if n["type"] == "hard_break" else n["text"] for n in story) == "One|A X: B Points:|• a|• b key bit."


def test_layout():
  _, doc = ps.html_to_post(ISSUE.replace("</div><footer>",
    '<h2>More</h2><ul><li><span class="item-title">T</span> <a href="https://z.com">Z</a></li></ul></div><footer>'))
  ps.check_document(doc)
  ps.lay_out(doc)
  assert [b["type"] for b in doc["content"]] == [
    "paragraph", "heading", "paragraph", "paragraph", "paragraph", "bullet_list",
    "heading", "paragraph", "horizontal_rule", "paragraph", "paragraph"]


def test_check_rejects_short_or_unsourced():
  with pytest.raises(ValueError):
    ps.check_document(ps.html_to_post("<body><p>Sorry, I can't do that.</p></body>")[1])
  unsourced = "<body><ul>" + "<li>claim</li>" * 4 + "</ul></body>"
  with pytest.raises(ValueError):
    ps.check_document(ps.html_to_post(unsourced)[1])


def test_unsourced_story_and_its_empty_section_are_dropped():
  html = ISSUE.replace("</div><footer>", "<h2>Rumors</h2><ul><li>no link</li></ul></div><footer>")
  _, doc = ps.html_to_post(html)
  ps.check_document(doc)
  assert "RUMORS" not in text_of(doc) and "no link" not in text_of(doc) and "One" in text_of(doc)


def test_unclosed_date_div_keeps_the_stories():
  _, doc = ps.html_to_post(ISSUE.replace("Friday</div>", "Friday"))
  ps.check_document(doc)


class FakeApi:
  calls = []
  fail = False

  def __init__(self, **kwargs): self.calls.append("login")
  def get_user_id(self): return 1
  def post_draft(self, body):
    json.loads(body["draft_body"])
    self.calls.append("draft")
    return {"id": 7}
  def prepublish_draft(self, draft): self.calls.append("prepublish")
  def publish_draft(self, draft, send, share_automatically):
    self.calls.append(("publish", send, share_automatically))
    if self.fail: raise TimeoutError


@pytest.fixture
def run(monkeypatch, tmp_path):
  import substack
  FakeApi.calls, FakeApi.fail = [], False
  monkeypatch.setattr(substack, "Api", FakeApi)
  monkeypatch.setattr(ps, "DATA_DIR", tmp_path)
  monkeypatch.setenv("SUBSTACK_COOKIES", "a=b")
  issue = tmp_path / "issue.html"
  issue.write_text(ISSUE)

  def go(mode):
    monkeypatch.setattr(sys, "argv", ["x", "--mode", mode, "--from-file", str(issue)])
    ps.main()
  return go


def test_modes(run):
  run("write")
  assert FakeApi.calls == []
  run("draft")
  assert FakeApi.calls == ["login", "draft"]


def test_never_publishes_twice_even_after_a_timeout(run):
  FakeApi.fail = True
  with pytest.raises(TimeoutError):
    run("publish")
  assert FakeApi.calls[-1] == ("publish", True, False)
  count = len(FakeApi.calls)
  run("publish")
  assert len(FakeApi.calls) == count


def test_config_comes_from_the_one_substack_row(monkeypatch):
  row = NewsletterConfig("abc", "N (Substack)", "m", "Daily", ["http://a"], ["x@example.com"], "prompt")
  monkeypatch.setattr(ps, "fetch_newsletters", lambda status: [row] if status == "Substack" else [])
  config, page = ps.load_config()
  assert (config.page_id, config.name, config.emails, page) == ("substack", ps.NAME, [], "abc")
  for bad in ([], [row, row], [replace(row, prompt=" ")], [replace(row, sources=[])]):
    monkeypatch.setattr(ps, "fetch_newsletters", lambda status: bad)
    with pytest.raises(SystemExit):
      ps.load_config()


def test_real_footer_reads_well(monkeypatch):
  monkeypatch.setattr(ps, "FOOTER_FILE", ps.ROOT / "substack_footer.md")
  text = " ".join(text_of(b) for b in ps.footer_blocks("anthropic/claude-opus-5.6"))
  assert "Claude Opus 5.6" in text and not any(c in text for c in "{}[]")
