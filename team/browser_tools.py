"""The Week 3 tester's browser tools: navigate, click, type, read the page and take a screenshot, plus a second
browser for a second person. Every action is recorded as a step, so a bug report's steps are what the tester
did, not what it says it did. Buttons are named by their aria-label when they have one ("Add Bananas"), and
text in a div or span counts too (without that, the tester could not see a banner in a div)."""
from pathlib import Path
from urllib.parse import parse_qsl

from playwright.sync_api import sync_playwright

PAGE_LIMIT = 3000                       # characters of page text sent to the model
EVIDENCE = Path(__file__).parent.parent / "runs" / "evidence"   # the tester points it at its run folder

# Runs in the page. Lists the visible text and every usable element (links, buttons, inputs) in page order,
# numbering the elements, and works out a stable selector for each so the same element is found on a replay.
READ_PAGE_JS = r"""() => {
  const lines = [], refs = {};
  const seen = {};
  let n = 0;
  const BLOCKS = 'h1, h2, h3, p, li, tr';
  for (const el of document.querySelectorAll('h1, h2, h3, p, li, tr, div, span, small, strong, label, a, button, input')) {
    const usable = ['A', 'BUTTON', 'INPUT'].includes(el.tagName);
    if (el.type === 'hidden' || (!el.offsetParent && el.tagName !== 'INPUT')) continue;
    if (!usable && !el.matches(BLOCKS)) {    // a div or span: only its own text, and only outside the blocks above
      if (el.closest('a, button') || (el.parentElement && el.parentElement.closest(BLOCKS))) continue;
      const own = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ');
      if (own.trim()) lines.push(own.trim().replace(/\s+/g, ' '));
      continue;
    }
    if (!usable) {
      if (el.closest('a, button')) continue;
      const text = el.innerText.trim().replace(/\s+/g, ' ');   // a row's text, even when it holds a checkbox or link
      if (text) lines.push(text);
      continue;
    }
    if (el.disabled) {                       // shown, but without a number: it cannot be used
      lines.push(`${el.getAttribute('aria-label') || el.innerText.trim()} (not clickable)`);
      continue;
    }
    const tag = el.tagName.toLowerCase();
    let label, selector;
    if (tag === 'button' && el.getAttribute('aria-label')) {
      label = el.getAttribute('aria-label');
      selector = `button[aria-label=${JSON.stringify(label)}]`;
    } else if (tag === 'input') {
      label = el.type === 'checkbox' ? `${el.name} ${el.checked ? 'ticked' : 'not ticked'}`
                                     : `${el.getAttribute('aria-label') || el.placeholder || el.name}: "${el.value}"`;
      selector = `input[name="${el.name}"]`;
    } else {
      label = el.innerText.trim().replace(/\s+/g, ' ');
      const key = `${tag}|${label}`;
      seen[key] = (seen[key] || 0) + 1;
      selector = `${tag}:text-is(${JSON.stringify(label)}) >> nth=${seen[key] - 1}`;
    }
    n += 1;
    refs[n] = {selector, label: `${tag === 'a' ? 'link' : el.type === 'checkbox' ? 'checkbox' : tag} "${label}"`};
    lines.push(`[${n}] ${refs[n].label}`);
  }
  return {lines, refs};
}"""


class Browser:
    """A Playwright browser with one session per person, the numbered elements of the last page read, and the
    steps recorded so far."""

    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch()
        self.sessions, self.current, self.refs, self.steps, self.sent = {}, None, {}, [], []
        self.new_session("person 1", record=False)

    @property
    def page(self):
        return self.sessions[self.current]

    def record(self, action, **details):
        """Record a step, with the forms the page sent during it: the fixer's test sends the same requests."""
        sent = {"sent": self.sent} if self.sent else {}
        self.steps.append({"person": self.current, "action": action, **details, **sent})
        self.sent = []

    def note_form(self, response):
        """Called for every response: note each form sent (a POST), its data and where the app sent the browser."""
        if response.request.method == "POST":
            data = dict(parse_qsl(response.request.post_data or ""))
            where = f" -> {response.status} {response.headers.get('location', '')}".rstrip()
            self.sent.append(f"POST {response.url.replace(self.base_url, '')} data={data}{where}")

    def new_session(self, name, record=True):
        self.sessions[name] = self._browser.new_context().new_page()
        self.sessions[name].on("response", self.note_form)
        self.current, self.refs = name, {}
        if record:
            self.record("new_session")

    def switch(self, name):
        self.current, self.refs = name, {}
        self.record("switch_session")

    def settle(self):
        self.page.wait_for_load_state("load")

    def text(self):
        """The current page as the tester reads it, without the element numbers: a report's evidence is checked
        against this, so text copied from read_page always matches."""
        lines = self.page.evaluate(READ_PAGE_JS)["lines"]
        return "\n".join(line.split("] ", 1)[1] if line.startswith("[") else line for line in lines)

    def close(self):
        self._browser.close()
        self._playwright.stop()


browser = None                          # the Browser for this run: start() sets it


def start(base_url):
    global browser
    browser = Browser(base_url)
    return browser


def stop():
    global browser
    if browser:
        browser.close()
    browser = None


def navigate(path):
    """Open a page of the app, such as '/' or '/shows/4', and return what it shows."""
    browser.page.goto(browser.base_url + path)
    browser.record("navigate", path=path)
    return read_page()


def read_page():
    """The current page as short text: what it says, and every element you can use, numbered like [3] button "F7 free"."""
    found = browser.page.evaluate(READ_PAGE_JS)
    browser.refs = {int(n): ref for n, ref in found["refs"].items()}
    page = f"[{browser.current} on {browser.page.url.replace(browser.base_url, '') or '/'}]\n" + "\n".join(found["lines"])
    return page if len(page) <= PAGE_LIMIT else page[:PAGE_LIMIT] + "\n... [the rest of the page was cut]"


def click(ref):
    """Click element [ref] from the last page read. Say what was clicked, then return the page after the click.
    With no element [ref], say so and return the page as it is now: its numbers change with the page."""
    target = browser.refs.get(ref)
    if target is None:
        return f"Error: this page has no element [{ref}]. Its numbers change with the page:\n" + read_page()
    browser.page.click(target["selector"])
    browser.settle()
    browser.record("click", selector=target["selector"], label=target["label"])
    return f"You clicked [{ref}] {target['label']}.\n" + read_page()


def type_text(ref, text):
    """Type text into input [ref] from the last page read, replacing what was there. Say what was typed and that
    typing sends nothing, then return the page. With no text box [ref], say so and return the page as it is now."""
    target = browser.refs.get(ref)
    if target is None or not target["selector"].startswith("input"):
        return f"Error: [{ref}] is not a text box on this page. Its numbers change with the page:\n" + read_page()
    browser.page.fill(target["selector"], text)
    browser.record("type", selector=target["selector"], label=target["label"], text=text)
    done = f"You typed {text!r} into [{ref}]. Typing sends nothing: click the form's button to send it."
    return done + "\n" + read_page()


def screenshot(name):
    """Save a picture of the page to evidence/<name>.png, for people to look at: the model reads text, not pictures."""
    EVIDENCE.mkdir(exist_ok=True)
    path = EVIDENCE / f"{name}.png"
    browser.page.screenshot(path=str(path))
    return f"Saved evidence/{path.name}"


def new_session(person):
    """Open a second browser as another person (its own guest id), and switch to it."""
    if person in browser.sessions:
        return f"Error: {person} already has a browser. Use switch_session."
    browser.new_session(person)
    return f"Opened a new browser for {person}. Use navigate to open a page."


def switch_session(person):
    """Go back to another person's browser, on the page they had open, without reloading it."""
    if person not in browser.sessions:
        return f"Error: {person} has no browser yet. Open one with new_session."
    browser.switch(person)
    return read_page()
