"""
Face Guard dashboard window: settings, alarm sound library, intruder photos
and the activity log. Opened from the tray icon.
"""

import os
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import alarm
import face_guard as fg
import osutil

LOG_LINES = 500
MAX_PHOTOS = 60
THUMB = (176, 132)


def photo_caption(path):
    try:
        return datetime.strptime(path.stem[:15], "%Y%m%d_%H%M%S").strftime("%d %b %Y, %H:%M:%S")
    except ValueError:
        return path.stem


class Dashboard:
    def __init__(self, app):
        self.app = app
        self.focus_request = threading.Event()
        self.thumbs = []

        self.root = root = tk.Tk()
        root.title("Face Guard")
        root.geometry("820x600")
        root.minsize(680, 500)
        self._icon = ImageTk.PhotoImage(app.icon_image("idle"))
        root.iconphoto(True, self._icon)
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Status.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Saved.TLabel", foreground="#2e7d32")

        # ----- header
        head = ttk.Frame(root, padding=(14, 12, 14, 6))
        head.pack(fill="x")
        self.status = ttk.Label(head, style="Status.TLabel")
        self.status.pack(side="left")
        self.pause_btn = ttk.Button(head, command=self.toggle_pause, width=10)
        self.pause_btn.pack(side="right")
        ttk.Button(head, text="Check now", command=app.check_now).pack(side="right", padx=6)

        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.build_settings()
        self.build_alarm()
        self.build_photos()
        self.build_log()
        self.tabs.bind("<<NotebookTabChanged>>", self.on_tab)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tick()

    # ------------------------------------------------------------------ common
    def run(self):
        self.root.lift()
        self.root.focus_force()
        self.root.mainloop()

    def close(self):
        alarm.stop()
        self.root.destroy()

    def tick(self):
        status = self.app.status_text()[8:]  # (also refreshes cfg in helper-process mode)
        paused = self.app.cfg["paused"]
        self.status.configure(text=("Paused - not checking" if paused
                                    else status[:1].upper() + status[1:]))
        self.pause_btn.configure(text="Resume" if paused else "Pause")
        if self.focus_request.is_set():
            self.focus_request.clear()
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        self.root.after(1000, self.tick)

    def toggle_pause(self):
        self.app.toggle_pause()
        paused = self.app.cfg["paused"]
        self.pause_btn.configure(text="Resume" if paused else "Pause")

    def on_tab(self, _):
        tab = self.tabs.index("current")
        if tab == 2:
            self.load_photos()
        elif tab == 3:
            self.load_log()

    # ------------------------------------------------------------------ settings
    def build_settings(self):
        f = ttk.Frame(self.tabs, padding=18)
        self.tabs.add(f, text="  Settings  ")
        cfg = self.app.cfg

        self.v_interval = tk.IntVar(value=cfg["interval_minutes"])
        self.v_check = tk.IntVar(value=cfg["check_seconds"])
        self.v_countdown = tk.IntVar(value=cfg["countdown_seconds"])
        self.v_threshold = tk.DoubleVar(value=cfg["threshold"])
        self.v_startup = tk.BooleanVar(value=self.app.startup_enabled())

        rows = [
            ("Check every", self.v_interval, 1, 240, "minutes",
             "How often the camera turns on to check you're there."),
            ("Look for you for", self.v_check, 1, 10, "seconds",
             "How long the camera looks each time (it stops early once it sees you)."),
            ("If nobody is there, lock after", self.v_countdown, 5, 300, "seconds",
             "Silent wait for you to come back. Strangers are locked out immediately."),
        ]
        for r, (label, var, lo, hi, unit, hint) in enumerate(rows):
            ttk.Label(f, text=label).grid(row=r * 2, column=0, sticky="w", pady=(10, 0))
            ttk.Spinbox(f, from_=lo, to=hi, textvariable=var, width=6).grid(
                row=r * 2, column=1, sticky="w", padx=8, pady=(10, 0))
            ttk.Label(f, text=unit).grid(row=r * 2, column=2, sticky="w", pady=(10, 0))
            ttk.Label(f, text=hint, style="Hint.TLabel").grid(
                row=r * 2 + 1, column=0, columnspan=4, sticky="w")

        ttk.Label(f, text="Face match strictness").grid(row=6, column=0, sticky="w", pady=(14, 0))
        sf = ttk.Frame(f)
        sf.grid(row=6, column=1, columnspan=3, sticky="w", padx=8, pady=(14, 0))
        ttk.Label(sf, text="relaxed").pack(side="left")
        ttk.Scale(sf, from_=0.30, to=0.60, variable=self.v_threshold, length=200,
                  command=lambda _: self.thr_lbl.configure(
                      text=f"{self.v_threshold.get():.2f}")).pack(side="left", padx=6)
        ttk.Label(sf, text="strict").pack(side="left")
        self.thr_lbl = ttk.Label(sf, text=f"{cfg['threshold']:.2f}", width=5)
        self.thr_lbl.pack(side="left", padx=8)
        ttk.Label(f, text="Lower it if Face Guard sometimes doesn't recognise you; "
                         "raise it if it ever mistakes someone else for you.",
                  style="Hint.TLabel").grid(row=7, column=0, columnspan=4, sticky="w")

        bf = ttk.Frame(f)
        bf.grid(row=8, column=0, columnspan=4, sticky="w", pady=(18, 0))
        ttk.Button(bf, text="Save settings", command=self.save_settings).pack(side="left")
        self.saved_lbl = ttk.Label(bf, text="", style="Saved.TLabel")
        self.saved_lbl.pack(side="left", padx=10)

        ttk.Separator(f).grid(row=9, column=0, columnspan=4, sticky="ew", pady=18)
        ttk.Checkbutton(f, text=osutil.startup_label(), variable=self.v_startup,
                        command=lambda: self.app.set_startup(self.v_startup.get())).grid(
            row=10, column=0, columnspan=4, sticky="w")
        rf = ttk.Frame(f)
        rf.grid(row=11, column=0, columnspan=4, sticky="w", pady=(12, 0))
        ttk.Button(rf, text="Re-scan my face", command=self.app.start_enroll).pack(side="left")
        ttk.Label(rf, text="  New glasses, haircut or lighting? Scan again.",
                  style="Hint.TLabel").pack(side="left")

    def save_settings(self):
        try:
            values = {
                "interval_minutes": (self.v_interval.get(), 1, 240),
                "check_seconds": (self.v_check.get(), 1, 10),
                "countdown_seconds": (self.v_countdown.get(), 5, 300),
            }
        except tk.TclError:
            messagebox.showerror("Face Guard", "Please enter whole numbers only.", parent=self.root)
            return
        for key, (v, lo, hi) in values.items():
            if not lo <= v <= hi:
                messagebox.showerror("Face Guard", f"Please use a value between {lo} and {hi}.",
                                     parent=self.root)
                return
        self.app.update_settings({k: v for k, (v, _, _) in values.items()} |
                                 {"threshold": round(self.v_threshold.get(), 2)})
        self.saved_lbl.configure(text="Saved")
        self.root.after(2500, lambda: self.saved_lbl.configure(text=""))

    # ------------------------------------------------------------------ alarm
    def build_alarm(self):
        f = ttk.Frame(self.tabs, padding=18)
        self.tabs.add(f, text="  Alarm sounds  ")

        self.v_alarm = tk.BooleanVar(value=self.app.cfg["alarm_enabled"])
        ttk.Checkbutton(f, text="Play an alarm when an intruder is seen", variable=self.v_alarm,
                        command=lambda: self.app.update_settings(
                            {"alarm_enabled": self.v_alarm.get()})).pack(anchor="w")
        ttk.Label(f, text=f"Pick which sound plays, or add your own. {alarm.FORMATS_TEXT}, "
                         f"max {alarm.MAX_BYTES // 1024} KB each.",
                  style="Hint.TLabel").pack(anchor="w", pady=(4, 10))

        body = ttk.Frame(f)
        body.pack(fill="both", expand=True)
        self.sound_list = ttk.Treeview(body, columns=("active", "name", "size"),
                                       show="headings", selectmode="browse", height=10)
        for col, text, w, anchor in (("active", "In use", 60, "center"),
                                     ("name", "Sound", 360, "w"), ("size", "Size", 80, "e")):
            self.sound_list.heading(col, text=text)
            self.sound_list.column(col, width=w, anchor=anchor, stretch=(col == "name"))
        self.sound_list.pack(side="left", fill="both", expand=True)
        self.sound_list.bind("<Double-1>", lambda _: self.use_sound())

        side = ttk.Frame(body, padding=(12, 0, 0, 0))
        side.pack(side="left", fill="y")
        for text, cmd in (("Add my own sound...", self.add_sound), ("Use selected", self.use_sound),
                          ("Play", self.play_sound), ("Stop", alarm.stop),
                          ("Remove", self.remove_sound)):
            ttk.Button(side, text=text, command=cmd, width=20).pack(pady=3)
        self.load_sounds()

    def load_sounds(self, select=None):
        self.sound_list.delete(*self.sound_list.get_children())
        current = alarm.resolve(self.app.cfg["alarm_sound"])
        for p in alarm.list_sounds():
            name = "Built-in siren" if p == alarm.DEFAULT_SOUND else p.name
            self.sound_list.insert("", "end", iid=p.name, values=(
                "✔" if p == current else "", name, f"{p.stat().st_size / 1024:.0f} KB"))
        sel = select or current.name
        if self.sound_list.exists(sel):
            self.sound_list.selection_set(sel)
            self.sound_list.see(sel)

    def selected_sound(self):
        sel = self.sound_list.selection()
        return sel[0] if sel else None

    def add_sound(self):
        path = filedialog.askopenfilename(
            parent=self.root, title=f"Add an alarm sound (max {alarm.MAX_BYTES // 1024} KB)",
            filetypes=[("Audio files", " ".join("*" + e for e in sorted(alarm.ALLOWED))),
                       ("All files", "*.*")])
        if not path:
            return
        try:
            dest = alarm.add_sound(path)
        except Exception as e:
            messagebox.showerror("Can't add that sound", str(e), parent=self.root)
            return
        fg.log(f"alarm sound added: {dest.name}")
        if messagebox.askyesno("Sound added", f"Added \"{dest.name}\".\n\n"
                               "Use it as your alarm now?", parent=self.root):
            self.app.update_settings({"alarm_sound": dest.name})
        self.load_sounds(select=dest.name)

    def use_sound(self):
        name = self.selected_sound()
        if name:
            self.app.update_settings({"alarm_sound": "" if name == alarm.DEFAULT_SOUND.name
                                      else name})
            self.load_sounds(select=name)

    def play_sound(self):
        name = self.selected_sound()
        alarm.play(alarm.SOUNDS / name if name else None)

    def remove_sound(self):
        name = self.selected_sound()
        if not name:
            return
        if name == alarm.DEFAULT_SOUND.name:
            messagebox.showinfo("Face Guard", "The built-in siren can't be removed.",
                                parent=self.root)
            return
        if not messagebox.askyesno("Remove sound", f"Remove \"{name}\" from Face Guard?\n\n"
                                   "(Your original file is not touched.)", parent=self.root):
            return
        alarm.stop()
        try:
            alarm.remove_sound(name)
        except Exception as e:
            messagebox.showerror("Face Guard", str(e), parent=self.root)
            return
        if Path(self.app.cfg["alarm_sound"]).name == name:
            self.app.update_settings({"alarm_sound": ""})
        self.load_sounds()

    # ------------------------------------------------------------------ photos
    def build_photos(self):
        f = ttk.Frame(self.tabs, padding=(12, 12, 12, 6))
        self.tabs.add(f, text="  Intruder photos  ")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 8))
        self.photo_count = ttk.Label(bar)
        self.photo_count.pack(side="left")
        ttk.Button(bar, text="Delete all", command=self.delete_all_photos).pack(side="right")
        ttk.Button(bar, text="Open folder", command=self.open_photo_folder).pack(side="right", padx=6)
        ttk.Button(bar, text="Refresh", command=self.load_photos).pack(side="right")

        wrap = ttk.Frame(f)
        wrap.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, highlightthickness=0, background="#f3f3f3")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.canvas, background="#f3f3f3")
        self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda _: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda _: self.layout_photos())
        self.canvas.bind("<Enter>", lambda _: self.canvas.bind_all(
            "<MouseWheel>", lambda e: self.canvas.yview_scroll(
                -e.delta if osutil.IS_MAC else -e.delta // 120, "units")))
        self.canvas.bind("<Leave>", lambda _: self.canvas.unbind_all("<MouseWheel>"))
        self.photo_cells = []

    def photo_files(self):
        if not fg.INTRUDERS.exists():
            return []
        return sorted(fg.INTRUDERS.glob("*.jpg"), reverse=True)

    def load_photos(self):
        for w in self.grid.winfo_children():
            w.destroy()
        self.thumbs.clear()
        self.photo_cells = []
        files = self.photo_files()
        shown = files[:MAX_PHOTOS]
        self.photo_count.configure(
            text=("No intruders caught yet." if not files else
                  f"{len(files)} photo{'s' if len(files) != 1 else ''}"
                  + (f" (showing newest {MAX_PHOTOS})" if len(files) > MAX_PHOTOS else "")))
        for p in shown:
            try:
                img = Image.open(p)
                img.thumbnail(THUMB)
                tkimg = ImageTk.PhotoImage(img)
            except Exception:
                continue
            self.thumbs.append(tkimg)
            cell = tk.Frame(self.grid, background="white", padx=6, pady=6)
            lbl = tk.Label(cell, image=tkimg, cursor="hand2", background="white")
            lbl.pack()
            lbl.bind("<Button-1>", lambda _, p=p: osutil.open_path(p))
            tk.Label(cell, text=photo_caption(p), background="white",
                     font=("Segoe UI", 9)).pack(pady=(4, 0))
            ttk.Button(cell, text="Delete", width=8,
                       command=lambda p=p: self.delete_photo(p)).pack(pady=(4, 0))
            self.photo_cells.append(cell)
        self.layout_photos()

    def layout_photos(self):
        cols = max(1, self.canvas.winfo_width() // (THUMB[0] + 24))
        for i, cell in enumerate(self.photo_cells):
            cell.grid(row=i // cols, column=i % cols, padx=6, pady=6, sticky="n")

    def delete_photo(self, p):
        try:
            p.unlink()
        except OSError:
            pass
        self.load_photos()

    def delete_all_photos(self):
        files = self.photo_files()
        if not files:
            return
        if messagebox.askyesno("Delete all photos",
                               f"Permanently delete all {len(files)} intruder photos?",
                               parent=self.root):
            for p in files:
                try:
                    p.unlink()
                except OSError:
                    pass
            self.load_photos()

    def open_photo_folder(self):
        fg.INTRUDERS.mkdir(exist_ok=True)
        osutil.open_path(fg.INTRUDERS)

    # ------------------------------------------------------------------ log
    def build_log(self):
        f = ttk.Frame(self.tabs, padding=(12, 12, 12, 6))
        self.tabs.add(f, text="  Activity log  ")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="Every check, lock and unlock, newest at the bottom.",
                  style="Hint.TLabel").pack(side="left")
        ttk.Button(bar, text="Clear log", command=self.clear_log).pack(side="right")
        ttk.Button(bar, text="Open log file", command=lambda: osutil.open_path(self.app.log_file)
                   ).pack(side="right", padx=6)
        ttk.Button(bar, text="Refresh", command=self.load_log).pack(side="right")
        wrap = ttk.Frame(f)
        wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(wrap, wrap="none", font=("Consolas", 10), state="disabled",
                                background="#1e1e1e", foreground="#d4d4d4", padx=8, pady=6)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    def load_log(self):
        try:
            lines = Path(self.app.log_file).read_text(encoding="utf-8",
                                                     errors="replace").splitlines()
        except OSError:
            lines = []
        text = "\n".join(lines[-LOG_LINES:]) or "(nothing logged yet)"
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", text)
        self.log_text.configure(state="disabled")
        self.log_text.see("end")

    def clear_log(self):
        if messagebox.askyesno("Clear log", "Clear the activity log?", parent=self.root):
            self.app.clear_log()
            self.load_log()
