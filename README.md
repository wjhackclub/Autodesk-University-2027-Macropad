# K3Y AI Enhanced Macropad 

A three-button macropad that edits code with a local AI model. Press a button,
the current line in your editor is sent to an Arduino UNO Q running Ollama, and
the reply is pasted back over that line.

---
<img width="5456" height="3064" alt="IMG_0550" src="https://github.com/user-attachments/assets/c18f8f2a-0fc5-4f70-a667-d3a18f231c0a" /> <br>
Demo: [K3Y AI Demo](https://youtu.be/GaaSQIEMaPs) <br>
## Contents

- [How it works](#how-it-works)
- [The three keys](#the-three-keys)
- [Hardware](#hardware)
- [PCB](#PCB)
- [Wiring](#Wiring)
- [Setup](#setup)
  - [1. Flash the macropad](#1-flash-the-macropad)
  - [2. Prepare the UNO Q](#2-prepare-the-uno-q)
  - [3. Install the PC dependencies](#3-install-the-pc-dependencies)
  - [4. Point the listener at your UNO Q](#4-point-the-listener-at-your-uno-q)
- [Running it](#running-it)
- [The monitor](#the-monitor)
- [Files](#files)
- [Troubleshooting](#troubleshooting)
- [Design notes](#design-notes)
---

## How it works

1. You press a button. The macropad sends `Ctrl+Alt+R`, `Ctrl+Alt+T`, or
   `Ctrl+Alt+Y` over Bluetooth as a normal keyboard.
2. `listner.py` has a low-level keyboard hook. It sees the combo, suppresses the
   final key so your editor never receives it, and starts an action.
3. The action selects the current line with `Ctrl+L`, copies it, and reads the
   clipboard.
4. The line is POSTed to the UNO Q at `http://<uno-q-ip>:5000/process` along with
   a mode (`complete`, `fix`, or `block`).
5. The UNO Q builds a prompt, asks Ollama, extracts the code out of the model's
   reply, validates it, and returns it as JSON.
6. The listener pastes the reply over the still-active selection and restores
   your clipboard.

---

## The three keys

| Key | Hotkey | Mode | What it does | What you type |
|-----|--------|------|--------------|---------------|
| **Key 1** | `Ctrl+Alt+R` | `complete` | Completes the current line | A partial line, e.g. `def add(a, b):` |
| **Key 2** | `Ctrl+Alt+T` | `fix` | Fixes bugs on the current line | A broken line, e.g. `if x = 5:` |
| **Key 3** | `Ctrl+Alt+Y` | `block` | Generates a full program | A comment, e.g. `// print numbers 1 to 5` |

### Behaviour

- **The line is replaced, not appended.** The listener selects the whole line
  with `Ctrl+L` and pastes over it.
- **Empty line = abort.** Nothing is sent; the log says `Line is empty.`
- **Key 3 strips a leading `//` or `#`** and treats the rest as a plain-English
  task. Without a marker the whole line becomes the task.
- **Replies are validated.** The server rejects refusals, greetings, and prose,
  and retries up to 3 times. If all 3 fail you get `FAILED` and the line is left
  untouched.
- **Your clipboard is restored** about 0.6 s after the paste.

See [k3y_practice.txt](k3y_practice.txt) for ten practice problems.

---

## Hardware

### Macropad

| Part | Detail |
| :--- | :--- |
| **MCU** | ESP32-C3 SuperMini |
| **Buttons** | GPIO 0, 1, 2 (`INPUT_PULLUP`, wired to ground) |
| **Status LED** | GPIO 4 |
| **Power** | TP4056 charge board + 3.7V LiPo (with power switch), or USB |
| **Radio** | BLE HID keyboard (NimBLE) |

The macropad presents itself as a Bluetooth keyboard. It needs no driver and no
pairing code beyond the normal Windows Bluetooth flow.

> **Power matters.** The ESP32-C3 browns out if the 3V3 rail sags when the radio
> powers up. Symptoms are a boot loop with `Brownout detector was triggered` and
> the chip dying at `Initialising NimBLE stack...`. A weak USB port or a tired
> LiPo will do it. Use a supply that holds 3.3 V under a ~240 mA spike.

### UNO Q

| Part | Detail |
|------|--------|
| Board | Arduino UNO Q (aarch64, 4 cores, 4 GB RAM) |
| OS | Debian-based Arduino Linux |
| Model | `qwen2.5-coder:0.5b` |
| Server | Flask in a Docker container, port 5000 |
| Inference | Ollama on the host, port 11434 |

> **Disk is tight.** The UNO Q ships with very little free space. The 0.5B model
> is about as large as it will hold. Do not try to pull a bigger one.

---
## PCB
<p>
  <img width="49%" alt="schematic" src="https://github.com/user-attachments/assets/f5d5ce1c-422c-45e1-9503-e0efad85551b" />
  <img width="49%" alt="pcb layout" src="https://github.com/user-attachments/assets/42c939bd-7c90-495d-a2d3-178872c6f635" />
</p>

## Wiring
| From | To |
| :--- | :--- |
| Battery (+) | Charger B+ |
| Battery (-) | Charger B- |
| Charger OUT+ | Power Switch (Outer Pin) |
| Power Switch (Middle Pin) | ESP32 5V |
| Charger OUT- | ESP32 GND |
| ESP32 GPIO0 | One side of SW1 |
| ESP32 GPIO1 | One side of SW2 |
| ESP32 GPIO2 | One side of SW3 |
| Other side of SW1, SW2, SW3 | ESP32 GND |
| ESP32 GPIO4 | Status LED (+) via resistor |
| Status LED (-) | ESP32 GND |

---
## Setup

### 1. Flash the macropad

Open `macropad.ino` in the Arduino IDE with the ESP32 board package installed,
select **ESP32C3 Dev Module**, and upload.

The firmware stores a 3-entry keymap in NVS. Defaults are `F`, `G`, `F6`, which
are **not** what this project needs. Set them to the AI combos over serial:

```
SET 0 0515     # Ctrl+Alt+R  -> Key 1, complete
SET 1 0517     # Ctrl+Alt+T  -> Key 2, fix
SET 2 051C     # Ctrl+Alt+Y  -> Key 3, block
GET            # verify: MAP 0515 0517 051C
```

The encoding is one 16-bit word per key: modifier byte high, HID keycode low.
`0x15` = `R`, `0x17` = `T`, `0x1C` = `Y`, and `0x05` = left Ctrl + left Alt.

Then pair it: Windows **Settings → Bluetooth & devices → Add device**, and pick
the macropad. It shows up as a keyboard.

### 2. Prepare the UNO Q

SSH in (`ssh arduino@<uno-q-ip>`, default password `arduinor`) and create the app
at `~/ArduinoApps/py/`.

**`app.yaml`** — the port must be declared or Docker will not publish it:

```yaml
name: py
description: ""
icon: ""
ports: [5000]
bricks: []
```

**`python/requirements.txt`** — without this the container exits with
`ModuleNotFoundError: No module named 'flask'`:

```
flask
requests
```

**`python/main.py`** — the Flask server. It exposes `/process` (used by the
listener) and `/complete` (a simpler single-shot endpoint). Key pieces:

```python
OLLAMA_URL = "http://172.18.0.1:11434/api/generate"
MODEL_NAME = "qwen2.5-coder:0.5b"
```

`172.18.0.1` is the Docker bridge gateway — how the container reaches Ollama on
the host. `host.docker.internal` does **not** resolve here.

**Ollama must listen on all interfaces.** By default it binds `127.0.0.1`, which
the container cannot reach. Add a systemd drop-in:

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/override.conf >/dev/null <<'EOF'
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

**Pull the model and start the app:**

```bash
ollama pull qwen2.5-coder:0.5b
arduino-app-cli app start user:py
```

**Verify from your PC:**

```bash
curl -X POST http://<uno-q-ip>:5000/process \
  -H "Content-Type: application/json" \
  -d '{"text":"def add(a, b):","mode":"complete"}'
```

You should get `{"completion":"return a + b"}`.

### 3. Install the PC dependencies

Python 3.9+ with tkinter (bundled with the python.org installer).

```bash
pip install pynput pyautogui pyperclip requests
```

| Package | Version tested | Used for |
|---------|----------------|----------|
| `pynput` | 1.8.2 | Low-level keyboard hook |
| `pyautogui` | 0.9.54 | Sending keystrokes |
| `pyperclip` | 1.11.0 | Clipboard read/write |
| `requests` | 2.34.2 | HTTP to the UNO Q |
| `tkinter` | 8.6 | The monitor GUI (stdlib) |

### 4. Point the listener at your UNO Q

Edit `listner.py`:

```python
UNO_Q_IP = "10.0.0.102"          # <- your UNO Q's IP
SERVER_URL = f"http://{UNO_Q_IP}:5000/process"
```

Find the IP with `ping <hostname>.lan` or from your router. Give the UNO Q a
DHCP reservation so it does not move.

---

## Running it

Two processes. Start the listener first.

**Listener** — the thing that actually does the work:

```bash
python listner.py
```

It prints a banner and `hook armed`. Leave it running. It writes to stdout, so
redirect it if you want a log file:

```powershell
python listner.py > listner.log 2> listner.err
```

**Monitor** — optional GUI that shows what happened:

```bash
python k3y_monitor.py
```

Then just press a button with your cursor on a line of code in any editor.

### Autostart (optional)

Put a shortcut to `listner.py` in `shell:startup`, or use Task Scheduler with
"At log on" and `pythonw.exe` to run it without a console window.

---

## The monitor

`k3y_monitor.py` is a small Tkinter window. It tails `listner.log` and shows one
row per button press.

```
▸  19:27:29   Key 3   Generate Full Program              4.1s   ok
     sent  print numbers 1 to 5
     recv  for i in range(1, 6): ⏎     print(i)
```

Click the arrow (or anywhere on the row) to expand it and see every raw log line
for that press:

```
▾  19:27:29   Key 3   Generate Full Program              4.1s   ok
     sent  print numbers 1 to 5
     recv  for i in range(1, 6): ⏎     print(i)
     ┌──────────────────────────────────────────────────────────────
     │ [19:27:29.797] -> Triggered Key 3: Generate Full Program
     │ [19:27:30.249] -> Sending request to Uno Q | Mode: 'block'
     │ [19:27:30.250]    [SENT TEXT]: 'print numbers 1 to 5'
     │ [19:27:34.360] <- Response received in 4.11s | HTTP Status: 200
     │ [19:27:34.361]    [RECEIVED TEXT]: 'for i in range(1, 6):\n    print(i)'
     │ [19:27:34.712] [DONE]
     └──────────────────────────────────────────────────────────────
```

- Header shows `N ok  N failed` and the total press count
- Status colours: green `ok`, red `failed`, yellow `running`, plus `empty line`,
  `no focus`, `error`, `abandoned`
- Latency in seconds on the right of each row
- Loads existing history on launch, then tails live
- Dark theme, scrollable, mouse wheel

The monitor reads `listner.log` from its own folder, so the whole directory can
be moved or copied anywhere.

---

## Files

| File | What it is |
|------|------------|
| `listner.py` | The listener. Keyboard hook, line grab, HTTP, paste. **This is the main program.** |
| `k3y_monitor.py` | Tkinter GUI that visualises `listner.log` |
| `k3y_practice.txt` | Ten practice problems plus the key reference |
| `listner.log` | Runtime log, written by stdout redirection |
| `listner.err` | stderr, usually empty |
| `listner.py.bak` | The original `keyboard`-based listener, kept for reference |
| `listner.spec` | PyInstaller spec for building a standalone `.exe` |

### Building an exe

```bash
pyinstaller listner.spec
```

---

## Troubleshooting

### Buttons do nothing, and the log shows no `Triggered` line

The keyboard hook died. This is the single most common failure.

`listner.py` uses `pynput`, not `keyboard`. The old `keyboard` library (last
released 2020) has a ctypes hook proc with no exception guard, and synthetic
`pyautogui` events desync its modifier tracking, so the combo silently stops
matching while the process stays alive.

Check the heartbeat in the log:

```
heartbeat: 518 key events seen      <- healthy
WATCHDOG: no key events in 60s      <- hook is dead
```

Restart `listner.py`. If it keeps dying, check that no other program is
swallowing the combo.

### The log shows `Triggered` but the line is unchanged

Look at the next lines:

| Log line | Meaning |
|----------|---------|
| `Line is empty. Aborting action.` | Cursor was on a blank line |
| `copy did not land - is the editor focused?` | The editor did not have focus |
| `FAILED` | The server returned nothing usable — press again |
| `ERROR in action: ...` | Exception; the message says which |

### `FAILED` every time

The 0.5B model is nondeterministic and sometimes returns prose or a refusal for
all 3 attempts. Press the key again — it usually works the second time.

If it fails *every* time, test the server directly:

```bash
curl -X POST http://<uno-q-ip>:5000/process \
  -H "Content-Type: application/json" \
  -d '{"text":"def add(a, b):","mode":"complete"}'
```

An empty `completion` means the problem is on the UNO Q, not the PC.

### `Connection refused` or a timeout

```bash
ping <uno-q-ip>
curl http://<uno-q-ip>:5000/process
```

- **Ping fails** — wrong IP, or the UNO Q is off the network.
- **Ping works, port closed** — the container is down. SSH in and run
  `docker ps`; you want `py-main-1` up with `0.0.0.0:5000->5000/tcp`. If it is
  missing, `arduino-app-cli app start user:py`.
- **Container restarting** — `docker logs py-main-1`. A missing
  `python/requirements.txt` shows up as `ModuleNotFoundError: No module named
  'flask'`.

### The macropad will not connect / boot loops

`Brownout detector was triggered` repeating in the serial monitor means the 3V3
rail is collapsing when the radio powers up. It is a power problem, not
firmware — no amount of code fixes it. Use a stronger supply or a fresh battery.

### It replaces the wrong number of lines

Fixed. `Ctrl+L` extends an existing selection by one line each time it is
pressed, so the listener now selects exactly once per action and pastes over
that same selection. If you see it again, check that `_replace_line()` is not
calling `_select_line()`.

### The monitor is empty

It reads `listner.log` from its own folder. If the listener is writing somewhere
else, the monitor sees nothing. Check that both are in the same directory and
that the listener was started with output redirected to `listner.log`.

---

## Design notes

Odd snippets of code that may be confusing

**`Ctrl+L` selects the line, not `Home`/`Shift+End`.** In VS Code a
`Shift+End` selection collapses before the next keystroke arrives, so the paste
appends instead of replacing. `Ctrl+L` survives.

**`Ctrl+L` runs exactly once per action.** With a selection already active it
extends the selection by one line per press. Selecting in both the grab and the
replace step ate three extra lines.

**The trailing newline is preserved.** `Ctrl+L` selects the line *including* its
newline. Pasting text without one pulls the following line up into the current
line. `_replace_line()` appends `\n` before pasting.

**The clipboard is set before the selection.** `pyperclip.copy()` opens a hidden
window on Windows, which can collapse an active selection. So the order is:
copy to clipboard, then select, then paste.

**The clipboard is cleared to a sentinel before copying.** Otherwise a missed
`Ctrl+C` silently returns whatever was on the clipboard before, and that text
gets sent to the AI.

**`suppress_event()` is called outside the `try`.** In `pynput` it signals by
raising `SuppressException` — that exception *is* the suppression mechanism. A
`try/except` around it swallows the suppression and the action never fires.

**Only the final key is suppressed.** Ctrl and Alt are left alone: on their own
they are inert in the editor, and suppressing them would break every other
shortcut on the machine.

**The server validates the reply.** The 0.5B model wraps everything in fences,
prefixes it with "Certainly!", and appends explanations. `extract_code()` pulls
the code out; `looks_like_code()` rejects anything that still looks like prose.
Better to return nothing and leave the line alone than to paste a sentence into
a source file.

**The server retries 3 times.** The model is nondeterministic — the same input
yields code one run and a refusal the next. Three attempts gets the success rate
from roughly 50% to over 90%.

**Ollama binds `0.0.0.0`.** The container reaches the host at `172.18.0.1`, so
Ollama cannot stay on `127.0.0.1`.

---

*Psst: This project was made by a teenager. Want to help fund these projects? go to [wjhackclub.dev](https://wjhackclub.dev)*
