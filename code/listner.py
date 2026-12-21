# K3Y macropad listener
# watches for ctrl+alt+r/t/y, grabs the current line, sends it to the uno q
# and pastes the reply back. uses pynput because the old keyboard hook kept dying.

import ctypes
import threading
import time
from datetime import datetime

import pyautogui
import pyperclip
import requests
from pynput import keyboard

UNO_Q_IP = "10.0.0.102"  # change this if the uno q gets a new ip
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

pyautogui.FAILSAFE = False  # don't abort if the mouse hits a corner
pyautogui.PAUSE = 0.02  # small delay between key presses

_listener = None
_event_count = 0
_lock = threading.Lock()


def log(message):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    print(f"[{timestamp}] {message}", flush=True)


def _key_down(vk):
    # high bit is set while the key is held
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


# posts the line to the uno q and returns the completion ("" if it failed)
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
    # right arrow drops the selection without changing the text
    pyautogui.press("right")


def _select_line():
    # ctrl+l selects the whole line in vscode, including the newline.
    # only call this once per action, calling it again grows the selection.
    pyautogui.hotkey("ctrl", "l")
    time.sleep(0.2)


def _grab_line():
    # selects the current line and copies it. returns None if the line is empty
    # or the copy didn't land. leaves the selection active for _replace_line.
    sentinel = f"__K3Y_{time.time_ns()}__"
    try:
        pyperclip.copy(sentinel)  # clear clipboard so we know ctrl+c worked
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
    # paste over the selection _grab_line left active. no ctrl+l here,
    # a second one would select the next line too.
    pyperclip.copy(text.rstrip("\r\n") + "\n")  # keep the trailing newline
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "v")


def _run_action(mode, label):
    # one full key press: grab line -> ask the ai -> paste the reply
    log(f"-> Triggered {label}")

    saved_clip = ""
    try:
        saved_clip = pyperclip.paste()  # remember the clipboard so we can restore it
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
            # key 3: strip a leading // or # from the instruction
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
        # wait a bit before restoring the clipboard, otherwise the paste gets the old text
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
    # run in a thread so the keyboard hook doesn't block
    threading.Thread(target=_run_action, args=(mode, label), daemon=True).start()


def _win32_event_filter(msg, data):
    # only suppress the last key of the combo, ctrl and alt are left alone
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

    # keep this outside the try, suppress_event() works by raising an exception
    if suppress and _listener is not None:
        _listener.suppress_event()


def _noop(*_args, **_kwargs):
    # pynput needs on_press/on_release callbacks, we don't use them
    pass


def _heartbeat():
    # logs every 60s so we can tell if the hook stopped getting events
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

    # restart the listener if the hook thread dies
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
