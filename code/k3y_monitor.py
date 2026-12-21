# K3Y macropad monitor
# shows one row per button press, click a row to see the raw log lines.
# run with: python k3y_monitor.py

import ast
import os
import re
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

LISTENER_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "listner.log")  # log sits next to this script

# log line patterns
TS_RE = re.compile(r"^\[(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\] (?P<msg>.*)$")
TRIGGER_RE = re.compile(r"-> Triggered Key (\d+): (.+)")
MODE_RE = re.compile(r"Mode: '(\w+)'")
SENT_RE = re.compile(r"\[SENT TEXT\]: (.*)$")
RECV_RE = re.compile(r"\[RECEIVED TEXT\]: (.*)$")
LATENCY_RE = re.compile(r"Response received in ([\d.]+)s \| HTTP Status: (\d+)")

# dark theme colors
BG = "#1e1e1e"
BG_ROW = "#252526"
BG_OPEN = "#2d2d30"
FG = "#d4d4d4"
FG_DIM = "#858585"
ACCENT = "#4ec9b0"
OK = "#4ec9b0"
FAIL = "#f48771"
RUN = "#dcdcaa"


def unquote(raw):
    # the log prints repr(), turn it back into a normal string
    raw = raw.strip()
    try:
        value = ast.literal_eval(raw)
        if isinstance(value, str):
            return value
    except (ValueError, SyntaxError):
        pass
    return raw


def one_line(text, limit=90):
    # squash newlines so a row stays on one line
    text = text.replace("\r\n", "\n").replace("\n", " \u23ce ")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


class Press:
    # one button press and all the log lines that belong to it
    def __init__(self, key, label, stamp):
        self.key = key
        self.label = label
        self.stamp = stamp
        self.mode = ""
        self.sent = ""
        self.received = ""
        self.latency = ""
        self.http = ""
        self.status = "running"
        self.lines = []


class Monitor:
    def __init__(self, root):
        self.root = root
        self.presses = []
        self.current = None
        self.open = set()
        self.pos = 0
        self.stop = threading.Event()

        root.title("K3Y Macropad Monitor")
        root.geometry("980x620")
        root.configure(bg=BG)
        root.minsize(720, 400)

        # fonts
        base = tkfont.nametofont("TkDefaultFont").actual()
        family = base.get("family", "Segoe UI")
        self.f_row = tkfont.Font(family=family, size=10)
        self.f_bold = tkfont.Font(family=family, size=10, weight="bold")
        self.f_mono = tkfont.Font(family="Consolas", size=9)
        self.f_head = tkfont.Font(family=family, size=11, weight="bold")

        self._build()
        self._start_tail()  # load old log lines and watch for new ones
        root.protocol("WM_DELETE_WINDOW", self._close)

    def _build(self):
        # header
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(
            head, text="K3Y Macropad Monitor", bg=BG, fg=FG, font=self.f_head
        ).pack(side="left")

        self.status = tk.Label(
            head, text="waiting for a press\u2026", bg=BG, fg=FG_DIM, font=self.f_row
        )
        self.status.pack(side="right")

        self.counts = tk.Label(
            head, text="0 ok   0 failed", bg=BG, fg=FG_DIM, font=self.f_row
        )
        self.counts.pack(side="right", padx=(0, 16))

        tk.Frame(self.root, bg="#3c3c3c", height=1).pack(fill="x", padx=12)

        # scrollable list of presses
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=12, pady=8)

        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")

        self.inner = tk.Frame(self.canvas, bg=BG)
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.inner.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self.window, width=e.width),
        )
        self.canvas.bind_all("<MouseWheel>", self._wheel)

        self.empty = tk.Label(
            self.inner,
            text="Press a macro on the macropad to see traffic here.",
            bg=BG,
            fg=FG_DIM,
            font=self.f_row,
        )
        self.empty.pack(pady=40)

    def _wheel(self, event):
        # mouse wheel scroll
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def _start_tail(self):
        self._replay()
        # tail the log in a background thread
        threading.Thread(target=self._tail, daemon=True).start()

    def _replay(self):
        # load existing history so the window isn't empty on launch
        try:
            with open(LISTENER_LOG, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.rstrip("\n")
                    if line:
                        self._feed(line, render=False)
                self.pos = handle.tell()
        except OSError:
            self.pos = 0
        self._finish("abandoned")
        self._render()

    def _tail(self):
        # poll the log file for new lines
        while not self.stop.is_set():
            try:
                size = os.path.getsize(LISTENER_LOG)
                if size < self.pos:
                    self.pos = 0
                if size > self.pos:
                    with open(
                        LISTENER_LOG, "r", encoding="utf-8", errors="replace"
                    ) as handle:
                        handle.seek(self.pos)
                        for line in handle:
                            line = line.rstrip("\n")
                            if line:
                                self.root.after(0, self._feed, line)
                        self.pos = handle.tell()
            except OSError:
                pass
            time.sleep(0.2)

    def _feed(self, line, render=True):
        # parse one log line and attach it to the current press
        match = TS_RE.match(line)
        if not match:
            return
        msg = match.group("msg")
        stamp = match.group("ts").split(" ")[1][:8]

        trigger = TRIGGER_RE.search(msg)
        if trigger:
            self._finish("abandoned", render=render)
            press = Press(int(trigger.group(1)), trigger.group(2), stamp)
            press.lines.append(line)
            self.presses.append(press)
            self.current = press
            if render:
                self._render()
            return

        if self.current is None:
            return

        self.current.lines.append(line)

        mode = MODE_RE.search(msg)
        if mode:
            self.current.mode = mode.group(1)
            return

        sent = SENT_RE.search(msg)
        if sent:
            self.current.sent = unquote(sent.group(1))
            return

        latency = LATENCY_RE.search(msg)
        if latency:
            self.current.latency = latency.group(1)
            self.current.http = latency.group(2)
            return

        received = RECV_RE.search(msg)
        if received:
            self.current.received = unquote(received.group(1))
            return

        if "[DONE]" in msg:
            self._finish("ok", render=render)
        elif "FAILED" in msg:
            self._finish("failed", render=render)
        elif "Line is empty" in msg:
            self._finish("empty line", render=render)
        elif "copy did not land" in msg:
            self._finish("no focus", render=render)
        elif "ERROR" in msg:
            self._finish("error", render=render)

    def _finish(self, status, render=True):
        # mark the current press as done
        if self.current is None:
            return
        self.current.status = status
        self.current = None
        if render:
            self._render()

    def _render(self):
        # redraw all rows
        for child in self.inner.winfo_children():
            if child is not self.empty:
                child.destroy()

        if not self.presses:
            self.empty.pack(pady=40)
            return
        self.empty.pack_forget()

        for press in self.presses:
            self._row(press)

        ok = sum(1 for p in self.presses if p.status == "ok")
        bad = sum(1 for p in self.presses if p.status not in ("ok", "running"))
        self.counts.configure(text=f"{ok} ok   {bad} failed")
        self.status.configure(
            text=f"{len(self.presses)} press{'es' if len(self.presses) != 1 else ''}"
        )

        self.root.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(1.0)

    def _row(self, press):
        # build one row widget
        expanded = id(press) in self.open
        colour = {"ok": OK, "running": RUN}.get(press.status, FAIL)

        outer = tk.Frame(self.inner, bg=BG_ROW)
        outer.pack(fill="x", pady=2)

        head = tk.Frame(outer, bg=BG_ROW, cursor="hand2")
        head.pack(fill="x")

        arrow = "\u25be" if expanded else "\u25b8"
        btn = tk.Label(
            head, text=arrow, bg=BG_ROW, fg=ACCENT, font=self.f_head, width=2
        )
        btn.pack(side="left", padx=(6, 0), pady=(6, 0))

        tk.Label(
            head, text=press.stamp, bg=BG_ROW, fg=FG_DIM, font=self.f_mono
        ).pack(side="left", padx=(0, 10), pady=(6, 0))

        tk.Label(
            head, text=f"Key {press.key}", bg=BG_ROW, fg=ACCENT, font=self.f_bold
        ).pack(side="left", padx=(0, 8), pady=(6, 0))

        tk.Label(
            head, text=press.label, bg=BG_ROW, fg=FG, font=self.f_row
        ).pack(side="left", padx=(0, 12), pady=(6, 0))

        tk.Label(
            head, text=press.status, bg=BG_ROW, fg=colour, font=self.f_bold
        ).pack(side="right", padx=(0, 10), pady=(6, 0))

        if press.latency:
            tk.Label(
                head,
                text=f"{float(press.latency):.1f}s",
                bg=BG_ROW,
                fg=FG_DIM,
                font=self.f_mono,
            ).pack(side="right", padx=(0, 12), pady=(6, 0))

        body = tk.Frame(outer, bg=BG_ROW, cursor="hand2")
        body.pack(fill="x", padx=(34, 10), pady=(0, 6))

        if press.sent:
            tk.Label(
                body,
                text="sent  " + one_line(press.sent, 70),
                bg=BG_ROW,
                fg="#9cdcfe",
                font=self.f_mono,
                anchor="w",
            ).pack(fill="x")

        if press.received:
            tk.Label(
                body,
                text="recv  " + one_line(press.received, 70),
                bg=BG_ROW,
                fg="#c586c0",
                font=self.f_mono,
                anchor="w",
            ).pack(fill="x")

        def toggle(_event=None):
            if expanded:
                self.open.discard(id(press))
            else:
                self.open.add(id(press))
            self._render()

        for widget in (head, body, btn):
            widget.bind("<Button-1>", toggle)
        for parent in (head, body):
            for child in parent.winfo_children():
                child.bind("<Button-1>", toggle)

        if expanded:
            detail = tk.Frame(outer, bg=BG_OPEN)
            detail.pack(fill="x", padx=(34, 10), pady=(0, 8))

            for line in press.lines:
                tk.Label(
                    detail,
                    text=line,
                    bg=BG_OPEN,
                    fg=FG_DIM,
                    font=self.f_mono,
                    anchor="w",
                    justify="left",
                    wraplength=860,
                ).pack(fill="x", anchor="w")

    def _close(self):
        # stop the tail thread before closing
        self.stop.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    Monitor(root)
    root.mainloop()


if __name__ == "__main__":
    main()
