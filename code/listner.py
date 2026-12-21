"""K3Y Macro Pad AI listener.

Replaces the `keyboard`-based hook, which silently died on Windows: its
ctypes hook proc had no exception guard, and synthetic pyautogui events
desynced its internal modifier state so the combo stopped matching.
pynput does not track modifier state that way, so it survives.
"""

import ctypes
import threading
import time
from datetime import datetime

import pyautogui
import pyperclip
import requests
from pynput import keyboard

UNO_Q_IP = "10.0.0.102"
SERVER_URL = f"http://{UNO_Q_IP}:5000/process"

WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_CONTROL = 0x11
VK_MENU = 0x12

# vkCode -> (mode, label)
HOTKEYS = {
    0x52: ("complete", "Key 1: Complete Current Line"),
    0x54: ("fix", "Key 2: Fix Bugs on Line"),
    0x59: ("block", "Key 3: Generate Full Program"),
}

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.02

_listener = None
_event_count = 0
_lock = threading.Lock()


def log(message):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    print(f"[{timestamp}] {message}", flush=True)


def _key_down(vk):
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


def send_to_ai(text, mode):
    log(f"-> Sending request to Uno Q | Mode: '{mode}'")
    log(f"   [SENT TEXT]: {repr(text)}")

    start = time.time()
    try:
        response = requests.post(
            SERVER_URL, json={"text": text, "mode": mode}, timeout=180
        )
        elapsed = time.time() - start
        log(f"<- Response received in {elapsed:.2f}s | HTTP Status: {response.status_code}")

        if response.status_code == 200:
            completion = response.json().get("completion", "").strip()
            log(f"   [RECEIVED TEXT]: {repr(completion)}")
            return completion

        log(f"   ERROR: Server returned unexpected status code {response.status_code}")
    except requests.exceptions.Timeout:
        log(f"   ERROR: Request timed out after {time.time() - start:.2f}s.")
    except Exception as exc:
        log(f"   ERROR: Failed to communicate after {time.time() - start:.2f}s: {exc}")

    return ""


def _collapse_selection():
    """Drop an active selection without altering the text."""
    pyautogui.press("right")


def _select_line():
    """Select the current line.

    VS Code's ctrl+l selects the whole line, including its trailing newline.
    That newline matters: pasting over it keeps the line count intact, while
    pasting over a selection without it swallows the following line.

    ctrl+l must only ever run once per action. With a selection already
    active it extends the selection by one line each time, which is what
    used to eat three extra lines.
    """
    pyautogui.hotkey("ctrl", "l")
    time.sleep(0.2)


def _grab_line():
    """Select the current line and return its text, or None when empty.

    The clipboard is cleared to a sentinel first so we can tell whether the
    copy actually landed. Without this, a missed ctrl+c silently returns
    whatever was on the clipboard before, and that text gets sent to the AI.

    The selection made here is deliberately left active. _replace_line()
    pastes straight over it instead of selecting again, because a second
    ctrl+l would grow the selection by a line.
    """
    sentinel = f"__K3Y_{time.time_ns()}__"
    try:
        pyperclip.copy(sentinel)
    except Exception as exc:
        log(f"   clipboard unavailable: {exc}")
        return None

    _select_line()
    pyautogui.hotkey("ctrl", "c")

    text = sentinel
    for _ in range(20):
        time.sleep(0.05)
        try:
            text = pyperclip.paste()
        except Exception:
            continue
        if text != sentinel:
            break

    if text == sentinel:
        log("   copy did not land - is the editor focused?")
        _collapse_selection()
        return None

    text = text.rstrip("\r\n")
    if not text.strip():
        _collapse_selection()
        return None
    return text


def _replace_line(text):
    """Paste over the selection _grab_line() left active.

    No re-select here on purpose. ctrl+l with a selection already active
    extends it by one line, so selecting again would replace the current
    line plus the next one.

    The trailing newline is restored because ctrl+l selects it and the paste
    has to cover it, otherwise the following line gets pulled up.
    """
    pyperclip.copy(text.rstrip("\r\n") + "\n")
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "v")


def _run_action(mode, label):
    log(f"-> Triggered {label}")

    saved_clip = ""
    try:
        saved_clip = pyperclip.paste()
    except Exception:
        pass

    try:
        time.sleep(0.15)
        line = _grab_line()
        if line is None:
            log("Line is empty. Aborting action.")
            return

        prompt = line
        if mode == "block":
            prompt = line.strip()
            if prompt.startswith("//"):
                prompt = prompt[2:].strip()
            elif prompt.startswith("#"):
                prompt = prompt[1:].strip()
            if not prompt:
                log("Instruction line is empty. Aborting action.")
                _collapse_selection()
                return

        result = send_to_ai(prompt, mode)
        if not result:
            log("FAILED")
            _collapse_selection()
            return

        _replace_line(result)
        log("[DONE]")
        # Give the target app time to actually read the clipboard before we
        # put the user's original contents back, or it pastes the old text.
        time.sleep(0.6)
    except Exception as exc:
        log(f"ERROR in action: {exc}")
        try:
            _collapse_selection()
        except Exception:
            pass
    finally:
        try:
            if saved_clip:
                pyperclip.copy(saved_clip)
        except Exception:
            pass


def _dispatch(mode, label):
    threading.Thread(target=_run_action, args=(mode, label), daemon=True).start()


def _win32_event_filter(msg, data):
    """Suppress only the final key of a combo so the editor never sees it.

    Ctrl and Alt are left alone: on their own they are inert in the editor,
    and suppressing them would break every other shortcut on the machine.
    """
    global _event_count
    suppress = False
    try:
        if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
            with _lock:
                _event_count += 1

            vk = data.vkCode
            if vk in HOTKEYS and _key_down(VK_CONTROL) and _key_down(VK_MENU):
                mode, label = HOTKEYS[vk]
                _dispatch(mode, label)
                suppress = True
    except Exception as exc:
        log(f"hook filter error (ignored): {exc!r}")

    # Must stay outside the try: suppress_event() signals by raising
    # SuppressException, which has to propagate out of the filter.
    if suppress and _listener is not None:
        _listener.suppress_event()


def _noop(*_args, **_kwargs):
    pass


def _heartbeat():
    last = -1
    while True:
        time.sleep(60)
        with _lock:
            count = _event_count
        if count == last:
            log(f"WATCHDOG: no key events in 60s (total {count}) - hook may be dead")
        else:
            log(f"heartbeat: {count} key events seen")
        last = count


def main():
    global _listener

    log("=== K3Y Macro Pad Listener Started ===")
    log(f"Target Uno Q Endpoint: {SERVER_URL}")
    log("  - Ctrl+Alt+R (Key 1): Complete current line")
    log("  - Ctrl+Alt+T (Key 2): Fix bugs on current line")
    log("  - Ctrl+Alt+Y (Key 3): Generate full program from `//` instruction")
    log("Press Ctrl+C to exit.\n")

    threading.Thread(target=_heartbeat, daemon=True).start()

    while True:
        try:
            _listener = keyboard.Listener(
                on_press=_noop,
                on_release=_noop,
                win32_event_filter=_win32_event_filter,
            )
            _listener.start()
            log("hook armed")

            while _listener.running:
                time.sleep(2)
                thread = getattr(_listener, "_thread", None)
                if thread is not None and not thread.is_alive():
                    log("WATCHDOG: hook thread died, re-arming")
                    break

            try:
                _listener.stop()
            except Exception:
                pass
        except KeyboardInterrupt:
            log("shutting down")
            return
        except Exception as exc:
            log(f"listener crashed: {exc}")

        time.sleep(1)


if __name__ == "__main__":
    main()
