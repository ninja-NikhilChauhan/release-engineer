"""The free-tier kit: a stand-in for Groq() that keeps your agents running on free plans.

Use it where your agent makes its Groq client, with one line:

    client = free_tier.Client()          # instead of Groq(max_retries=0)

Everything else in your agent stays the same: client.chat.completions.create(...) takes the same arguments and
returns the same kind of reply, and it raises the same Groq errors your code already handles.

What it does, in this order:
1. It calls Groq's openai/gpt-oss-120b, as before.
2. When Groq's daily limit is reached, or a request is too large for Groq's free plan (about 8,000 tokens), it moves
   to the same model on Cloudflare Workers AI, if CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are in your .env.
3. When that is used up too, it moves to Groq's smaller openai/gpt-oss-20b.
Per-minute limits are not a reason to switch: they reach your agent as before, and it waits as it always has.
When every model's daily allowance is used up, your agent stops with its usual "daily limit" message.

Settings, in .env: GROQ_API_KEY (needed), CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (optional), and
FREE_TIER_START=cloudflare or FREE_TIER_START=groq-small to start further down the list.
"""
import os
import re
import types

import groq
import httpx
from groq.types.chat import ChatCompletion

MODELS = {"groq": "openai/gpt-oss-120b", "cloudflare": "@cf/openai/gpt-oss-120b", "groq-small": "openai/gpt-oss-20b"}
NAMES = {"groq": "Groq's gpt-oss-120b", "cloudflare": "gpt-oss-120b on Cloudflare", "groq-small": "Groq's gpt-oss-20b"}
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions"
DAILY = re.compile(r"per day \((TPD|RPD)\)|daily free allocation")       # Groq's and Cloudflare's daily limits


class Client:
    """Use like Groq(): client.chat.completions.create(model=..., messages=..., ...)."""

    def __init__(self, groq_client=None, http=None):
        self.groq = groq_client or groq.Groq(max_retries=0)               # your agent handles waits, as before
        self.http = http or httpx.Client(timeout=120)
        self.account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        self.order = [p for p in MODELS if p != "cloudflare" or (self.account and self.token)]
        start = os.environ.get("FREE_TIER_START", "groq").strip()
        self.at = self.order.index(start) if start in self.order else 0
        self.chat = types.SimpleNamespace(completions=self)

    def create(self, **request):
        while True:
            provider = self.order[self.at]
            try:
                return self.call(provider, request)
            except groq.RateLimitError as error:
                if not DAILY.search(str(error)):
                    raise                                                  # a per-minute limit: your agent waits
                if not self.move_on(f"{NAMES[provider]} reached its daily limit"):
                    raise self.all_used_up(error) from error
            except groq.APIStatusError as error:
                if error.status_code != 413 or provider == "cloudflare" or "cloudflare" not in self.order[self.at:]:
                    raise
                self.at = self.order.index("cloudflare")                    # the conversation only grows: stay there
                print(f"   [free-tier kit: the request is too large for Groq's free plan; now using {NAMES['cloudflare']}]",
                      flush=True)

    def move_on(self, why):
        """Switch to the next model, saying so once. False when there is none left."""
        if self.at + 1 >= len(self.order):
            return False
        self.at += 1
        print(f"   [free-tier kit: {why}; now using {NAMES[self.order[self.at]]}]", flush=True)
        return True

    def all_used_up(self, error):
        """Every model's daily limit is reached: an error your agent reads as a long wait, so it stops at once."""
        response = httpx.Response(429, headers={"retry-after": "3600"}, request=error.response.request, json={"error": {
            "message": "Every free model has reached its daily limit (tokens per day (TPD)). Try again later.",
            "type": "tokens", "code": "rate_limit_exceeded"}})
        return self.groq._make_status_error_from_response(response)

    def call(self, provider, request):
        request = {**request, "model": MODELS[provider]}
        if provider != "cloudflare":
            return self.groq.chat.completions.create(**request)
        # Workers AI otherwise defaults to 256 output tokens, truncating plans and tool-call arguments.
        completion_limit = request.pop("max_completion_tokens", 4096)
        request.setdefault("max_tokens", completion_limit)
        url = CLOUDFLARE_URL.format(account=self.account)
        try:
            response = self.http.post(url, json=request, headers={"Authorization": f"Bearer {self.token}"})
        except httpx.HTTPError as error:                                   # the network dropped: as Groq reports it
            raise groq.APIConnectionError(request=httpx.Request("POST", url)) from error
        if response.status_code != 200:
            raise self.groq._make_status_error_from_response(response)      # the same Groq error classes and text
        return ChatCompletion.model_validate(response.json())
