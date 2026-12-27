import base64
import hashlib
from html import escape
from urllib.parse import urlsplit

from starlette.responses import HTMLResponse

from synapse_mcp.config import is_loopback

STYLE = """
:root { color-scheme: light dark; --back: #f6f7f9; --card: #fff; --text: #16181d; --soft: #5b6270;
  --line: #d5d9e0; --main: #2f5bea; --warn: #fff4e0; --bad: #b3261e; }
@media (prefers-color-scheme: dark) { :root { --back: #0f1115; --card: #181b21; --text: #eceef2;
  --soft: #a2a9b6; --line: #333843; --main: #4d74f5; --warn: #33290f; --bad: #ff8a80; } }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1.5rem;
  background: var(--back); color: var(--text); font: 1rem/1.5 system-ui, sans-serif; }
main { width: 100%; max-width: 26rem; padding: 2rem; border: 1px solid var(--line); border-radius: .75rem;
  background: var(--card); }
h1 { margin: 0 0 1rem; font-size: 1.375rem; line-height: 1.3; }
p { margin: 0 0 1rem; }
.note { padding: .75rem 1rem; border-radius: .5rem; background: var(--warn); font-size: .9375rem; }
.error { color: var(--bad); font-weight: 600; }
.soft { color: var(--soft); font-size: .875rem; }
label { display: block; margin-bottom: 1rem; font-weight: 600; }
input { display: block; width: 100%; margin-top: .25rem; padding: .625rem .75rem; font: inherit;
  color: inherit; background: transparent; border: 1px solid var(--line); border-radius: .5rem; }
button { width: 100%; padding: .7rem; margin-bottom: .75rem; font: inherit; font-weight: 600; cursor: pointer;
  border: 1px solid var(--line); border-radius: .5rem; background: transparent; color: inherit; }
button.main { background: var(--main); border-color: var(--main); color: #fff; }
:focus-visible { outline: 2px solid var(--main); outline-offset: 2px; }
strong { overflow-wrap: anywhere; }
a { color: inherit; }
"""

STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
SITE = "https://app.synapsecloud.dev"


def sign_in(
    application: str, redirect_uri: str, fields: dict[str, str], error: str = "", status: int = 200
) -> HTMLResponse:
    parts = urlsplit(redirect_uri)
    host = parts.hostname or ""
    hidden = "".join(
        f'<input type="hidden" name="{escape(name)}" value="{escape(value)}">'
        for name, value in fields.items()
    )
    local = (
        "<p class='note'>The answer goes to a program on this computer. "
        "Continue only if you started this from that program.</p>"
        if is_loopback(host)
        else ""
    )

    content = f"""
<h1>Connect {escape(application)} to your Synapse cluster</h1>
<p>Sign in with the email and password of your cluster. Then you go back to <strong>{escape(host)}</strong>.</p>
<p class="note"><strong>{escape(application)}</strong> will be able to run commands on your machines without a
sandbox, read results and manage or remove machines. Continue only if you started this.</p>
{local}
{f'<p class="error" role="alert">{escape(error)}</p>' if error else ""}
<form method="post" action="/authorize">
{hidden}
<label>Email <input type="email" name="email" autocomplete="username" maxlength="320" required autofocus></label>
<label>Password <input type="password" name="password" autocomplete="current-password" maxlength="1024"
required></label>
<button class="main" name="action" value="allow">Sign in and allow</button>
<button name="action" value="cancel" formnovalidate>Cancel</button>
</form>
<p class="soft">Access ends after 7 days, when you disconnect, or when you change your password.
{escape(application)} never receives the password.</p>
<p class="soft"><a href="{SITE}/privacy">Privacy</a> · <a href="{SITE}/terms">Terms</a> ·
<a href="{SITE}">Synapse</a></p>"""

    return _page("Sign in to Synapse", content, status, f"{parts.scheme}://{parts.netloc}")


def refusal(reason: str, status: int = 400) -> HTMLResponse:
    return _page("Synapse", f"<h1>This request cannot continue</h1><p>{escape(reason)}</p>", status)


def _page(title: str, content: str, status: int, target: str = "") -> HTMLResponse:
    policy = (
        f"default-src 'none'; style-src 'sha256-{STYLE_HASH}'; form-action 'self' {target}; "
        "frame-ancestors 'none'; base-uri 'none'"
    )

    return HTMLResponse(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<style>{STYLE}</style></head><body><main>{content}</main></body></html>",
        status,
        {
            "Cache-Control": "no-store",
            "Content-Security-Policy": policy,
            "Referrer-Policy": "same-origin",
            "Strict-Transport-Security": "max-age=31536000",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
        },
    )
