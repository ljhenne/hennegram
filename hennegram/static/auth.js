const errorEl = document.getElementById("error");

async function submitJson(url, payload, submitBtn) {
  if (errorEl) {
    errorEl.textContent = "";
  }
  if (submitBtn) {
    submitBtn.disabled = true;
  }
  let reloading = false;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      reloading = true;
      window.location.reload();
      return;
    }
    let message = "Request failed.";
    try {
      const data = await res.json();
      if (typeof data.detail === "string") {
        message = data.detail;
      } else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        message = data.detail[0].msg;
      }
    } catch (_) {}
    if (errorEl) {
      errorEl.textContent = message;
    }
  } catch (_) {
    if (errorEl) {
      errorEl.textContent = "Network error. Please try again.";
    }
  } finally {
    if (submitBtn && !reloading) {
      submitBtn.disabled = false;
    }
  }
}

const loginForm = document.getElementById("login-form");
if (loginForm) {
  loginForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const submitBtn = loginForm.querySelector('button[type="submit"]');
    submitJson(
      "/auth/login",
      {
        username: form.get("username"),
        password: form.get("password"),
      },
      submitBtn
    );
  });
}

const registerForm = document.getElementById("register-form");
if (registerForm) {
  registerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const displayName = form.get("display_name");
    const submitBtn = registerForm.querySelector('button[type="submit"]');
    submitJson(
      "/auth/register",
      {
        username: form.get("username"),
        display_name: displayName ? displayName : null,
        password: form.get("password"),
      },
      submitBtn
    );
  });
}

const logoutBtn = document.getElementById("logout-btn");
if (logoutBtn) {
  logoutBtn.addEventListener("click", async () => {
    if (errorEl) {
      errorEl.textContent = "";
    }
    logoutBtn.disabled = true;
    let reloading = false;
    try {
      const res = await fetch("/auth/logout", {
        method: "POST",
        credentials: "same-origin",
      });
      if (res.ok || res.status === 401) {
        reloading = true;
        window.location.reload();
        return;
      }
      if (errorEl) {
        errorEl.textContent = "Failed to log out.";
      }
    } catch (_) {
      if (errorEl) {
        errorEl.textContent = "Network error. Please try again.";
      }
    } finally {
      if (!reloading) {
        logoutBtn.disabled = false;
      }
    }
  });
}
