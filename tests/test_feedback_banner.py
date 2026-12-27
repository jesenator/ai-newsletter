"""Tests for the one-day survey banner."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import generate

PAGE = '<html><body class="x"><div><h1>Title</h1><p>Hi</p></div></body></html>'
ID = "2e949c95-bdef-807f-82c7-f52f57f51788"
URL = "https://example.com/form?a=1&b=2"


@pytest.fixture(autouse=True)
def banner(monkeypatch):
  monkeypatch.setattr(generate, "FEEDBACK_BANNER", {
    "date": "2027-01-05", "newsletter_id": ID.replace("-", ""), "form_url": URL})


def test_added_once_above_title():
  out = generate.add_feedback_banner(PAGE, ID, "2027-01-05")
  assert out.count("1-minute survey") == 1
  assert out.index("1-minute survey") < out.index("<h1>")
  assert 'href="https://example.com/form?a=1&amp;b=2"' in out


def test_falls_back_to_body_without_title():
  out = generate.add_feedback_banner("<body class='x'><p>Hi</p></body>", ID, "2027-01-05")
  assert out.index("<body class='x'>") < out.index("1-minute survey") < out.index("<p>Hi")


@pytest.mark.parametrize("newsletter,day", [(ID, "2027-01-04"), (ID, "2027-01-06"), ("other", "2027-01-05")])
def test_not_added_otherwise(newsletter, day):
  assert generate.add_feedback_banner(PAGE, newsletter, day) == PAGE


def test_off_without_form_url(monkeypatch):
  monkeypatch.setitem(generate.FEEDBACK_BANNER, "form_url", "")
  assert generate.add_feedback_banner(PAGE, ID, "2027-01-05") == PAGE
