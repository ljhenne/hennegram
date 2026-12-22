from __future__ import annotations

import html

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse

from hennegram.auth import get_optional_user
from hennegram.models import User

router = APIRouter()

_BASE_STYLE = """
body {
  font-family: system-ui, -apple-system, sans-serif;
  max-width: 420px;
  margin: 3rem auto;
  padding: 0 1rem;
  line-height: 1.5;
}
form {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  margin-bottom: 2rem;
}
label {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-weight: 500;
}
input, button {
  font: inherit;
  padding: 0.5rem 0.65rem;
}
button {
  cursor: pointer;
}
.error {
  color: #b00020;
  min-height: 1.5rem;
}
"""


def _render_logged_in(user: User) -> str:
    safe_username = html.escape(user.username)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Hennegram</title>
  <style>{_BASE_STYLE}</style>
</head>
<body>
  <h1>Hennegram</h1>
  <p>You're logged in as <strong>{safe_username}</strong></p>
  <button id="logout-btn" type="button">Log out</button>
  <p id="error" class="error" role="alert"></p>
  <script>
    document.getElementById("logout-btn").addEventListener("click", async () => {{
      const res = await fetch("/auth/logout", {{
        method: "POST",
        credentials: "same-origin",
      }});
      if (res.ok) {{
        window.location.reload();
      }} else {{
        document.getElementById("error").textContent = "Failed to log out.";
      }}
    }});
  </script>
</body>
</html>
"""


def _render_auth_forms() -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Hennegram</title>
  <style>{_BASE_STYLE}</style>
</head>
<body>
  <h1>Hennegram</h1>
  <p id="error" class="error" role="alert"></p>

  <h2>Log in</h2>
  <form id="login-form">
    <label>Username
      <input name="username" type="text" autocomplete="username" required>
    </label>
    <label>Password
      <input name="password" type="password" autocomplete="current-password" required>
    </label>
    <button type="submit">Log in</button>
  </form>

  <h2>Register</h2>
  <form id="register-form">
    <label>Username
      <input name="username" type="text" autocomplete="username"
             minlength="3" maxlength="64" required>
    </label>
    <label>Display name (optional)
      <input name="display_name" type="text" maxlength="128">
    </label>
    <label>Password
      <input name="password" type="password" autocomplete="new-password"
             minlength="8" maxlength="128" required>
    </label>
    <button type="submit">Register</button>
  </form>

  <script>
    const errorEl = document.getElementById("error");

    async function submitJson(url, payload) {{
      errorEl.textContent = "";
      const res = await fetch(url, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        credentials: "same-origin",
        body: JSON.stringify(payload),
      }});
      if (res.ok) {{
        window.location.reload();
        return;
      }}
      let message = "Request failed.";
      try {{
        const data = await res.json();
        if (typeof data.detail === "string") {{
          message = data.detail;
        }} else if (Array.isArray(data.detail) && data.detail[0]?.msg) {{
          message = data.detail[0].msg;
        }}
      }} catch (_) {{}}
      errorEl.textContent = message;
    }}

    document.getElementById("login-form").addEventListener("submit", (event) => {{
      event.preventDefault();
      const form = new FormData(event.target);
      submitJson("/auth/login", {{
        username: form.get("username"),
        password: form.get("password"),
      }});
    }});

    document.getElementById("register-form").addEventListener("submit", (event) => {{
      event.preventDefault();
      const form = new FormData(event.target);
      const displayName = form.get("display_name");
      submitJson("/auth/register", {{
        username: form.get("username"),
        display_name: displayName ? displayName : null,
        password: form.get("password"),
      }});
    }});
  </script>
</body>
</html>
"""


@router.get("/", response_class=HTMLResponse)
def index(user: User | None = Depends(get_optional_user)) -> HTMLResponse:
    if user is not None:
        return HTMLResponse(content=_render_logged_in(user))
    return HTMLResponse(content=_render_auth_forms())
