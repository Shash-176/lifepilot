"""Apps and agents LifePilot knows how to connect, so connecting one is a tap and a sign-in.

Every app here is reached at the address its maker gives for MCP, the open standard for giving assistants tools.
Anything that isn't listed can still be added: search the public MCP registry on the Apps page, or paste an address.
The addresses were looked up in December 2026. One that has moved shows up as "couldn't connect", with the reason.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class App:
    id: str
    name: str
    about: str                      # what it's good for, in a few words: shown to you and to the model
    say: tuple[str, ...]            # things you can say once it's connected
    url: str
    sign_in: str = "oauth"          # oauth: sign in on the app's own page | key: paste a key | none
    key_help: str = ""              # where to get the key
    key_url: str = ""
    note: str = ""                  # anything to know first, such as a cost
    register: tuple[str, ...] = ()  # how you register LifePilot there, for an app that only lets in what's registered.
    register_url: str = ""          # {back} in a step is the address the app sends you back to
    scopes: tuple[str, ...] = ()    # what to ask for, if the app itself doesn't say


# The same for an app that isn't in the list.
REGISTER = ("In its developer settings, register a new app or OAuth client. If it asks for a type, choose Web application.",
            "Add this as its redirect address: {back}",
            "Copy the client ID, and the secret if it gives one, into here.")


@dataclass(frozen=True)
class KnownAgent:
    """A command-line agent you may already have on the LifePilot computer, used with your own sign-in."""
    id: str
    name: str
    program: str
    about: str
    say: tuple[str, ...]
    install: str
    note: str = ""


APPS: tuple[App, ...] = (
    App("notion", "Notion", "notes, pages and databases",
        ("What's on my reading list in Notion?", "Add a page called Trip ideas to Notion"),
        "https://mcp.notion.com/mcp"),
    App("todoist", "Todoist", "to-do lists and projects",
        ("What's due today in Todoist?", "Add milk to my shopping list in Todoist"),
        "https://ai.todoist.net/mcp"),
    App("canva", "Canva", "designs, posters and presentations",
        ("Make a birthday poster in Canva", "Find my resume design in Canva"),
        "https://api.canva.com/connect/v1/mcp",
        note="Needs setting up once. It's free and takes about ten minutes.",
        register=("Your Canva account needs two-step sign-in: Settings, Account and security, Authenticator app.",
                  "In Canva's Developer Portal, choose Create an app. Call it LifePilot, and pick Anyone on Canva. It can "
                  "stay a draft, which only you use.",
                  "Open Outside Canva, choose Start integrating, and turn on Canva MCP.",
                  "Under Redirect URLs, add this address: {back}",
                  "Under Credentials, copy the client ID, choose Generate secret, and copy both into here. Canva shows the "
                  "secret only once."),
        register_url="https://www.canva.com/developers/apps",
        scopes=("design:meta:read", "design:content:read", "design:content:write", "folder:read", "folder:write",
                "asset:read", "asset:write", "comment:write")),
    App("linear", "Linear", "issues and projects for software teams",
        ("What's assigned to me in Linear?",), "https://mcp.linear.app/mcp"),
    App("github", "GitHub", "code, issues and pull requests",
        ("Any open pull requests on my repo?", "Open an issue about the login bug"),
        "https://api.githubcopilot.com/mcp/", sign_in="key",
        key_help="Make a fine-grained token with only the repositories and permissions you want it to have.",
        key_url="https://github.com/settings/personal-access-tokens/new"),
    App("zapier", "Zapier", "actions in thousands of other apps, such as Google Sheets, Slack and Trello",
        ("Add a row to my expenses sheet", "Post to my Slack channel"),
        "https://mcp.zapier.com/api/v1/connect", sign_in="key",
        key_help="In Zapier MCP, add a server, choose Other, open Settings and generate a token.",
        key_url="https://mcp.zapier.com/",
        note="Each action uses two tasks from your Zapier plan."),
    App("huggingface", "Hugging Face", "AI models, datasets and papers",
        ("Find recent papers on speech recognition",), "https://huggingface.co/mcp", sign_in="none"),
    App("deepwiki", "DeepWiki", "questions about any public GitHub project",
        ("How does the Pipecat project handle interruptions?",), "https://mcp.deepwiki.com/mcp", sign_in="none"),
)

AGENTS: tuple[KnownAgent, ...] = (
    KnownAgent("claude", "Claude", "claude", "writing, research, code and files, with Claude Code",
               ("Ask Claude to write a script that renames my photos by date",),
               "https://code.claude.com/docs/en/setup", "Uses your own Claude sign-in and its limits."),
    KnownAgent("codex", "ChatGPT Codex", "codex", "code and files, with OpenAI's Codex",
               ("Ask Codex to explain the error in my project",),
               "https://developers.openai.com/codex/cli", "Uses your own ChatGPT sign-in and its limits."),
    KnownAgent("antigravity", "Antigravity", "agy", "code, files and research, with Google's Antigravity",
               ("Ask Antigravity to make a small website for my shop",),
               "https://antigravity.google/docs/cli/", "Uses your own Google sign-in and its limits."),
)


# Google isn't here because it has no MCP server for everyone: LifePilot talks to Calendar and Gmail itself.
GOOGLE = frozenset("google gmail googlemail mail email calendar googlecalendar googleaccount".split())
# These need no connecting: the phone app opens them, plays in them and writes messages in them.
ON_PHONE = frozenset("""whatsapp sms messages textmessages spotify youtube youtubemusic jiosaavn gaana wynk
    maps googlemaps phone calls contacts clock alarm alarms music notifications""".split())


def elsewhere(name: str) -> str | None:
    """"google" or "phone" for something that connects another way than the apps above, else None."""
    want = _plain(name).removeprefix("my")
    wants = {want, want.removesuffix("app")}
    return "google" if wants & GOOGLE else "phone" if wants & ON_PHONE else None


def app(app_id: str) -> App | None:
    return next((a for a in APPS if a.id == app_id), None)


def agent(agent_id: str) -> KnownAgent | None:
    return next((a for a in AGENTS if a.id == agent_id), None)


def find(name: str) -> App | KnownAgent | None:
    """The app or agent someone means when they say "connect my notion"."""
    want = _plain(name)
    if not want:
        return None
    everything = [*APPS, *AGENTS]
    for exact in (True, False):
        for entry in everything:
            names = {_plain(entry.name), entry.id}
            if want in names or (not exact and any(n in want or want in n for n in names if len(n) >= 4)):
                return entry
    return None


def _plain(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())
