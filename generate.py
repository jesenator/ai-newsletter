"""Newsletter generation functions."""

import os
import re
from html import escape
from pathlib import Path

from agents import ModelSettings
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail, ReplyTo

from agent import Agent
from tools import ALL_TOOLS
from sources import fetch_all, format_rss_for_prompt, format_scraped_for_prompt, format_tweets_for_prompt
from utils import load_recent_newsletters_for_prompt, load_reference_newsletter, now_pacific
from notion import NewsletterConfig
from config import (
  CADENCE, DEFAULT_CADENCE,
  OTHER_SOURCE_MAX_CHARS, REFERENCE_NEWSLETTER_FILE, FEEDBACK_BANNER,
)
from logger import log_info, log_error, log_prompt, log_generation

DATA_DIR = Path(__file__).parent / "data"

FOOTER_HTML = '''
<footer style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #e5e5e5; font-size: 12px; color: #666; text-align: center; line-height: 1.8;">
  Made by <a href="https://jessewgilbert.com" style="color: #666;">jessewgilbert.com</a> · <a href="https://www.notion.so/jessegilbert/Personalized-AI-Newsletter-Dashboard-Beta-2de49c95bdef803c90c9f2515356e277" style="color: #666;">Newsletter Dashboard</a><br>
  Reply to unsubscribe, give feedback, or request a personalized AI newsletter for yourself or a friend.
</footer>
'''

def append_footer(html_content: str) -> str:
  if '</body>' in html_content:
    return html_content.replace('</body>', FOOTER_HTML + '</body>')
  return html_content + FOOTER_HTML

BANNER_HTML = '''
<div style="margin: 0 0 20px; padding: 12px 16px; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px; font-size: 15px; line-height: 1.5; color: #1a1a1a;">
  <strong>Quick favor: is this newsletter useful to you?</strong> <a href="{url}" style="color: #1d4ed8; text-decoration: underline;">Take the 1-minute survey</a>. It'll shape what I change next.
</div>
'''

def add_feedback_banner(html_content: str, newsletter_id: str, today: str) -> str:
  """Put the survey banner above the title, on its one day and newsletter only.

  Use it on the emailed copy, not the saved one: saved issues go into later prompts, and the
  model could start copying the banner.
  """
  b = FEEDBACK_BANNER
  if not b["form_url"] or today != b["date"] or newsletter_id.replace('-', '') != b["newsletter_id"]:
    return html_content
  banner = BANNER_HTML.replace("{url}", escape(b["form_url"], quote=True))
  new, count = re.subn(r'(?=<h1\b)', lambda _: banner, html_content, count=1)
  if not count:
    new = re.sub(r'<body[^>]*>', lambda m: m.group(0) + banner, html_content, count=1)
  return new

def send_email(subject: str, html_content: str, to_email: str):
  api_key = os.getenv('SENDGRID_API_KEY')
  if not api_key:
    log_error("SENDGRID_API_KEY not set")
    print("ERROR: SENDGRID_API_KEY not set")
    return False

  from_email = os.getenv('FROM_EMAIL')
  reply_to_email = os.getenv('REPLY_TO_EMAIL')

  message = Mail(
    from_email=from_email,
    to_emails=to_email,
    subject=subject,
    html_content=html_content
  )
  if reply_to_email:
    message.reply_to = ReplyTo(reply_to_email)

  try:
    sg = SendGridAPIClient(api_key)
    response = sg.send(message)
    print(f"Email sent! Status: {response.status_code}")
    log_info(f"Email sent to {to_email}, status={response.status_code}")
    return True
  except Exception as e:
    log_error(f"Failed to send email to {to_email}", e)
    print(f"ERROR sending email: {e}")
    return False


def get_newsletter_data_dir(newsletter_config: NewsletterConfig) -> Path:
  """Get the data directory for a specific newsletter (by page ID without dashes)."""
  folder_id = newsletter_config.page_id.replace('-', '')
  newsletter_dir = DATA_DIR / folder_id
  newsletter_dir.mkdir(parents=True, exist_ok=True)
  return newsletter_dir

def build_prompt(newsletter_config: NewsletterConfig):
  now = now_pacific()
  current_date = now.strftime("%B %d, %Y")
  day_of_week = now.strftime("%A")
  newsletter_name = newsletter_config.name
  newsletter_data_dir = get_newsletter_data_dir(newsletter_config)

  cadence_cfg = CADENCE.get(newsletter_config.cadence, CADENCE[DEFAULT_CADENCE])
  hours = cadence_cfg["hours"]
  recent_count = cadence_cfg["recent_newsletters"]

  rss_feeds, scraped_pages, tweets = fetch_all(
    newsletter_config.sources,
    hours=hours, max_per_feed=30, max_scrape_chars=OTHER_SOURCE_MAX_CHARS,
  )
  rss_content = format_rss_for_prompt(rss_feeds, hours=hours)
  scraped_content = format_scraped_for_prompt(scraped_pages)
  twitter_content = format_tweets_for_prompt(tweets)

  recent_newsletters_text = load_recent_newsletters_for_prompt(newsletter_data_dir, recent_count)
  reference_html = load_reference_newsletter(DATA_DIR, REFERENCE_NEWSLETTER_FILE)

  system_prompt = f"""You are a personalized newsletter creator.

TODAY'S DATE: {day_of_week}, {current_date}

=== USER INSTRUCTIONS on what they want to see in the newsletter. HONOR THESE INSTRUCTIONS CLOSELY ===
These should override any other instructions you may have.
<user_instructions_and_personalization>
{newsletter_config.prompt}
</user_instructions_and_personalization>

RESEARCH INSTRUCTIONS:
1. Review the three source types provided: RSS feed posts, scraped web pages, and tweets.
2. If you need more detail, call scrape_webpage / search_web / ask_perplexity for specific followups.
3. Your research should be VERY comprehensive, but the output should be VERY brief and skimmable.
4. ONLY include things from the past {hours} hours that are NOT in recent newsletters.
5. CRITICAL ANTI-REPETITION RULE: If a story appeared in ANY recent newsletter, DO NOT include it unless there's a genuinely new development. When in doubt, leave it out.
  If the same story/topic was covered in any recent newsletter, you MUST either:
  a. SKIP IT ENTIRELY (preferred if no meaningful update)
  b. Include ONLY a brief "Update:" with the new information and link
6. WARNING: The user_instructions_and_personalization prompt for this newsletter may be different from that of previous newsletters (and is likely different from the prompt for the reference newsletter). Don't index to heavily on these, and make sure to follow the instructions closely when creating the newsletter.

HTML OUTPUT:
- Title: "{newsletter_name} - {day_of_week}, {current_date}" (use this EXACT title in both <title> and <h1> tags)
- Bulleted list broken into sections, very information dense, very concise. Only the most important things.
- EACH bullet MUST include link(s) to the source AND mention which source (e.g. "Zvi", "Transformer News") with hyperlink
- For Twitter/X sources, attribute as "X: <display name>" (e.g. "X: Jeffery Ladish", "X: Jim Fan")
- Most important items at the TOP
- Keep it brief: ~40 lines max, fewer if there's less news. It's BETTER to have a short newsletter.
- Use a single-column layout, max page width ~900px centered
- Use <h1> for title, <h2> for section headers, <ul>/<li> for items
- No emojis! Use inline SVG icons instead. Use these to make the newsletter more visually interesting.
- Use <mark> around 3-8 key phrases total for the most important parts (not everywhere)
- Use text-fragment URL highlighting when warranted (the #:~:text=... URL parameter)
- Include basic inline CSS for the layout (max-width, columns, padding, readable font). Keep it simple and readable.
- DO NOT wrap in markdown code fences - output raw HTML only, starting with <!DOCTYPE html>
- Do NOT include anything already covered in recent newsletters (unless there's a meaningful update)
- Do NOT include any quote block or blurb at the end of the newsletter.
- Do NOT include a footer. No "Made by" links, no unsubscribe text, no dashboard links. The footer is added automatically by the system.

IMAGES:
- For 2-4 of the most visually interesting stories, include an image from the article
- Look inside the article content for compelling images - screenshots, diagrams, product photos, charts, etc.
- Prefer images that show what the story is about (e.g. a screenshot of a new AI feature, a chart from a research paper)
- Embed images using <img src="..." style="max-width: 200px; float: right; margin: 0 0 10px 10px; border-radius: 4px;">
- Skip logos, icons, author headshots, and generic stock photos
- If you can't find a good image for a story, skip it - don't force it

TO REITERATE:
- Keep the newsletter very brief and skimmable
- Don't repeat things that you already covered in previous newsletters
- Follow the user instructions <user_instructions_and_personalization> closely, those instructions can override any other instructions you may have.
"""

  user_prompt = f"""Generate a newsletter for today based on the user instructions.

TODAY'S DATE: {day_of_week}, {current_date}
=== RSS FEEDS (last {hours} hours) ===
<rss_feeds>
{rss_content}
</rss_feeds>

=== SCRAPED WEB PAGES ===
<scraped_pages>
{scraped_content}
</scraped_pages>

=== TWEETS (last {hours} hours) ===
<tweets>
{twitter_content}
</tweets>

=== RECENT NEWSLETTERS (last {recent_count}). CRITICAL: DO NOT REPEAT THESE ITEMS ===
<recent_newsletters>
{recent_newsletters_text}
</recent_newsletters>

=== REFERENCE NEWSLETTER (USE THIS FORMAT/STYLE) ===
<reference_newsletter>
{reference_html}
</reference_newsletter>
"""

  # Prompts go to the local log file only, never stdout: this repo is public, so its Actions
  # logs are too, and prompts can hold personal details
  log_prompt(f"SYSTEM PROMPT for {newsletter_config.name}", system_prompt)
  log_prompt(f"USER PROMPT for {newsletter_config.name}", user_prompt)
  return (system_prompt, user_prompt)


async def generate_newsletter_for_config(newsletter_config: NewsletterConfig):
  print(f"\n{'='*60}")
  print(f"Generating: {newsletter_config.name}")
  print(f"Date: {now_pacific().strftime('%A, %B %d, %Y')}")
  print(f"Model: {newsletter_config.model}")
  print(f"Sources: {len(newsletter_config.sources)} configured")
  print(f"{'='*60}\n")

  system_prompt, user_prompt = build_prompt(newsletter_config)
  model_settings = ModelSettings(
    parallel_tool_calls=True,
    extra_body={
      'reasoning': {'effort': 'medium'},
      # Each research round re-sends all the sources. Caching makes the repeats far cheaper.
      'cache_control': {'type': 'ephemeral'},
    } if newsletter_config.model.startswith('anthropic/') else {'reasoning': {'effort': 'medium'}},
  )

  agent = Agent(
    name="newsletter_agent",
    instructions=system_prompt,
    tools=ALL_TOOLS,
    model=newsletter_config.model,
    default_max_turns=30,
    default_model_settings=model_settings,
  )

  print("Starting agent...")
  print("-" * 40)
  log_info(f"Starting agent for {newsletter_config.name} with model {newsletter_config.model}")

  result = await agent.run(user_prompt)
  newsletter_content = result.final_output

  print(newsletter_content)
  print("-" * 40)

  agent.print_usage()
  cost = agent.get_cost()

  log_generation(f"GENERATED NEWSLETTER: {newsletter_config.name}", newsletter_content or "(empty)")
  return newsletter_content, cost
