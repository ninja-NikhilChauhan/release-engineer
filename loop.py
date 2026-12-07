"""The agent loop from Weeks 1 to 3: model calls with pacing and rate-limit waits, tools checked before they
run, stop conditions, and a trace of every step. The Release Engineer and its team run on it."""
import json
import time

from groq import APIConnectionError, APIStatusError, BadRequestError, Groq, RateLimitError

import app_repo  # noqa: F401  (loads .env)
import free_tier

client = free_tier.Client()
MODEL = "openai/gpt-oss-120b"
MAX_STEPS = 20                        # stop condition: most model calls per run
TOKEN_BUDGET = 40_000                 # stop condition: most tokens per run
MIN_SECONDS_BETWEEN_CALLS = 3
MAX_WAIT_SECONDS = 120                # a 64-second wait can still be the per-minute limit, not the daily one
UNREADABLE = ("tool_use_failed", "output_parse_failed")


def schema(name, description, properties=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


class StopRun(Exception):
    """Raised when the run cannot continue, for example when the daily limit is reached."""


_last_call = 0.0


def call_model(messages, max_attempts=5, reasoning="low", **options):
    """One model call with pacing and rate-limit waits. options are tools=... or response_format=..."""
    global _last_call
    for attempt in range(1, max_attempts + 1):
        wait = MIN_SECONDS_BETWEEN_CALLS - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
        try:
            return client.chat.completions.create(model=MODEL, messages=messages, temperature=0.3,
                                                  reasoning_effort=reasoning, **options)
        except RateLimitError as e:
            delay = float(e.response.headers.get("retry-after", 2 ** attempt))
            if delay > MAX_WAIT_SECONDS:
                raise StopRun(f"Groq asked us to wait {delay:.0f} seconds, which usually means a daily limit "
                              "has been reached. Try again later.") from e
            print(f"   [rate limited, attempt {attempt}: waiting {delay:.0f}s]")
            time.sleep(delay)
        except APIConnectionError:                           # the network dropped (classroom Wi-Fi): wait, retry
            print(f"   [no connection to Groq, attempt {attempt}: waiting {2 ** attempt}s]")
            time.sleep(2 ** attempt)
    raise StopRun("still rate limited or offline after several attempts.")


def assistant_message(msg):
    entry = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        entry["tool_calls"] = [{"id": c.id, "type": "function",
                                "function": {"name": c.function.name, "arguments": c.function.arguments}}
                               for c in msg.tool_calls]
    return entry


def run_tool(tools, name, arguments):
    if name not in tools:
        return f"Error: there is no tool named '{name}'."
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return f"Error: the arguments for {name} were not valid JSON."
    try:
        return tools[name](**args)
    except TypeError as e:
        return f"Error: wrong arguments for {name}: {e}."
    except Exception as e:                                       # a browser or git error: the model reads it
        return f"Error: {type(e).__name__}: {str(e).splitlines()[0][:200]}"


def run_agent(system, task, tools, schemas, compact=None, reasoning="low"):
    """Run the loop until the model answers without asking for a tool. compact, if given, may shorten old
    messages before each call; reasoning is the model's reasoning effort. Returns a dict: status, text, steps, tokens, seconds."""
    started, tokens = time.monotonic(), 0
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]

    def finish(status, text, steps):
        return {"status": status, "text": text, "steps": steps, "tokens": tokens,
                "seconds": int(time.monotonic() - started)}

    for step in range(1, MAX_STEPS + 1):
        if tokens >= TOKEN_BUDGET:
            return finish("STOPPED", "the token budget is used up", step - 1)
        if compact:
            compact(messages)
        try:
            response = call_model(messages, tools=schemas, reasoning=reasoning)
        except BadRequestError as e:
            if not any(code in str(e) for code in UNREADABLE):
                raise
            print(f"[step {step}] the model wrote something that could not be read; asking it to retry")
            messages.append({"role": "user", "content": "Your last reply could not be read, so nothing in it ran. "
                             "Make that tool call or write that answer again."})
            continue
        except APIStatusError as e:
            if e.status_code != 413:
                raise
            return finish("STOPPED", "the conversation is too large for one request", step - 1)
        except StopRun as e:
            return finish("STOPPED", str(e), step - 1)
        tokens += response.usage.total_tokens
        print(f"[step {step}] model call: {response.usage.prompt_tokens} tokens in, "
              f"{response.usage.completion_tokens} out (run total {tokens:,})")
        message = response.choices[0].message
        messages.append(assistant_message(message))
        if not message.tool_calls:
            if not (message.content or "").strip():         # without this, an empty reply ended a mission
                messages.append({"role": "user", "content": "Your reply was empty. Carry on with the task, or "
                                 "if it is done, say what you found."})
                continue
            return finish("DONE", message.content, step)
        for call in message.tool_calls:
            print(f"[step {step}] {call.function.name} {call.function.arguments[:90]}")
            result = run_tool(tools, call.function.name, call.function.arguments)
            print(f"           -> {(result.strip().splitlines() or ['(empty)'])[0][:100]}")
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    return finish("STOPPED", "the step limit was reached", MAX_STEPS)


def describe(run):
    return f"{run['status']}: {run['steps']} steps, {run['tokens']:,} tokens, {run['seconds'] // 60}m {run['seconds'] % 60:02d}s"
