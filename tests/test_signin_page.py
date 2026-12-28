"""P51: the sign-in screen explains itself.

The page has no build step, so these checks read `web/index.html` itself, as P20's, P35's and
P36's do. They hold Google's account chooser; a "Signed in as" line, put in as text; a refusal
that stays on screen until a new attempt has a result; a reload when the same account signs in
again; plain words when signing in doesn't work; load and startup problems shown where people
can see them, with a way to try again; a Sign in button that waits for its handler; and a hint
for people who open the page inside another app.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SERVER_DOWN = "Couldn't reach the server. Check your connection, then try again."
FIREBASE_DOWN = "Couldn't load Google sign-in. Check your connection, then try again."
GOOGLE_DOWN = "Couldn't reach Google. Check your connection, then try again."
BLOCKED = "Your browser blocked the sign-in window. Tap the button again."
IN_APP_HINT = "Opened this from another app? Open it in Safari or Chrome to sign in."


def _page() -> str:
    return (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")


def _section(html: str, start: str, end: str) -> str:
    i = html.index(start)
    return html[i : html.index(end, i)]


def _js_block(src: str, anchor: str) -> str:
    """Return the brace-delimited body that follows `anchor`, skipping braces in
    strings, template literals and comments."""
    i = src.index(anchor)
    i = src.index("{", i)
    depth = 0
    j = i
    n = len(src)
    while j < n:
        c = src[j]
        if c in "\"'":
            j += 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
        elif c == "`":
            j += 1
            while j < n and src[j] != "`":
                if src[j] == "\\":
                    j += 2
                    continue
                if src.startswith("${", j):
                    inner = 1
                    j += 2
                    while j < n and inner:
                        inner += {"{": 1, "}": -1}.get(src[j], 0)
                        j += 1
                    continue
                j += 1
        elif src.startswith("//", j):
            j = src.index("\n", j)
            continue
        elif src.startswith("/*", j):
            j = src.index("*/", j) + 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[i : j + 1]
        j += 1
    raise AssertionError(f"no closing brace after {anchor!r}")


def test_p51a_account_chooser_and_signed_in_as() -> None:
    html = _page()

    # 1. Every sign-in offers Google's account chooser.
    assert re.search(
        r'provider\.setCustomParameters\(\s*\{\s*prompt:\s*"select_account"\s*\}\s*\)', html
    ), "the GoogleAuthProvider must ask for the account chooser"

    # 2. The sign-in screen has a "Signed in as" line, filled from Firebase as text.
    gate = _section(html, '<section id="auth-gate">', "</section>")
    assert 'id="auth-account"' in gate
    assert 'const authAccountEl = document.getElementById("auth-account");' in html
    show_gate = _js_block(html, "function showAuthGate(")
    assert "if (currentUser)" in show_gate, "it names an account only when there is one"
    signed_in = _js_block(show_gate, "if (currentUser)")
    assert "Signed in as " in signed_in
    assert "authAccountEl.textContent" in signed_in
    assert "currentUser.email" in signed_in
    assert 'authAccountEl.style.display = "block"' in signed_in, "nobody would see it"

    # 3. The page only ever clears HTML; text goes in as text.
    for value in re.findall(r"\.innerHTML\s*=\s*([^;]+);", html):
        assert value.strip() == '""', f"innerHTML may only be cleared, found {value.strip()!r}"


def test_p51b_refusal_stays_and_same_account_reloads() -> None:
    html = _page()
    handler = _js_block(html, 'googleSigninBtn.addEventListener("click"')

    # 1. A tap keeps the last refusal or error on screen until the new attempt has a result.
    assert 'showAuthGate("")' not in handler
    assert not re.search(r'authGateError\s*=\s*""', handler)

    # 2. Nothing is awaited before Google's sign-in window opens: Safari blocks a
    #    pop-up opened after an await.
    calls = [m.start() for m in re.finditer(r"signInWith(?:Popup|Redirect)\(", handler)]
    assert calls, "the click handler must call signInWithPopup or signInWithRedirect"
    for pos in calls:
        before = re.sub(r"await\s+authMod\.signInWith(?:Popup|Redirect)\(", "", handler[:pos])
        before = re.sub(r"await\s+authMod\.$", "", before.rstrip())
        assert not re.search(r"\bawait\b", before), "no await may run before a sign-in call"

    # 3. Signing in again as the same account reloads the chat: Firebase reports a
    #    change only when the account changes.
    popup = handler.index("signInWithPopup(")
    m = re.search(
        r"const\s+uidBefore\s*=\s*currentUser\s*(?:\?\s*currentUser\.uid\s*:\s*null|&&\s*currentUser\.uid)",
        handler,
    )
    assert m and m.start() < popup, "uidBefore must be taken from currentUser before the pop-up opens"
    after = handler[popup:]
    assert "=== uidBefore" in after
    assert "loadHistory()" in after

    # 4. Once the chat opens, an old sign-in error is gone, so it can't come back at sign-out.
    assert 'authGateError = "";' in _js_block(html, "function showChatUI(")

    # 5. Closing Google's window, or saying no there, is not an error. The other problems get
    #    plain words, and both ways to sign in (a new window, or this one) say the same things.
    problem = _js_block(html, "function signInProblem(")
    for code in ("popup-closed-by-user", "cancelled-popup-request", "user-cancelled"):
        assert f'"auth/{code}"' in problem
    assert 'return "";' in problem
    assert BLOCKED in problem
    assert GOOGLE_DOWN in problem
    assert 'return err.message || "Google sign-in failed.";' in problem, "a surprise is never silent"
    assert "signInProblem(err)" in handler
    assert re.search(r"if \(!problem\)\s*\{?\s*return;", handler), "closing the window must change nothing"
    assert "authGateError = problem;" in handler
    back = html[html.index("getRedirectResult(firebaseAuth)") :]
    assert "signInProblem(err)" in _js_block(back, "catch (err)")


def test_p51c_load_and_startup_errors_are_visible_with_retry() -> None:
    html = _page()

    # 1. A history load that fails for a reason other than sign-in shows the chat
    #    area, the reason and a retry, never a bubble in a hidden area.
    load = _js_block(html, "async function loadHistory(")
    assert "showAuthGate(data.error" in load, "a refusal belongs on the sign-in screen"
    assert "showLoadError(" in load
    assert 'appendBubble("error", err.message' not in load
    assert SERVER_DOWN in load, "a network failure needs plain words, not the browser's own"
    assert '"auth/network-request-failed"' in load, "Firebase has its own name for one"
    show_load = _js_block(html, "function showLoadError(")
    assert "showChatUI()" in show_load
    assert '"Try again"' in show_load
    assert "loadHistory()" in show_load
    retry = _js_block(html, "function appendRetryButton(")
    assert "messagesEl.appendChild(" in retry
    assert "onTap()" in retry

    # 2. A failed setup request or Firebase load says which, with a retry, and stops there.
    assert "Unable to initialize app." not in html
    show_start = _js_block(html, "function showStartupError(")
    assert '"Try again"' in show_start
    assert "location.reload()" in show_start
    assert 'messagesEl.style.display = "flex"' in show_start
    init = _js_block(html, "async function initAuthAndLoad(")
    for words in (SERVER_DOWN, FIREBASE_DOWN):
        assert re.search(re.escape(f'showStartupError("{words}");') + r"\s*return;", init)

    # 3. Until the setup request answers, the page expects a sign-in, so coming back to it
    #    after a failed start can't load a chat over the message.
    assert "let authRequired = true;" in html
    assert re.search(r"authRequired\s*=\s*Boolean\(\w+\.auth_required\)", init)


def test_p51d_sign_in_waits_for_its_handler_and_hints_in_app_browsers() -> None:
    html = _page()

    # 1. The Sign in button starts disabled and is enabled only after its handler exists.
    assert re.search(r'<button id="google-signin-btn"[^>]*\sdisabled[\s>]', html)
    idx_handler = html.index('googleSigninBtn.addEventListener("click"')
    idx_enable = html.index("googleSigninBtn.disabled = false;")
    assert idx_handler < idx_enable
    handler = _js_block(html, 'googleSigninBtn.addEventListener("click"')
    assert "googleSigninBtn.disabled" not in handler, "a tap can't switch on a button that is off"

    # 2. A fixed hint on the sign-in screen for pages opened inside another app.
    gate = _section(html, '<section id="auth-gate">', "</section>")
    assert IN_APP_HINT in gate
