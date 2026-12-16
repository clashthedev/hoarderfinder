from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .cli import human
from .deleter import delete_paths
from . import android, remote
from .insights import enrich
from .privileges import is_admin, relaunch_elevated
from .config import Config, ConfigError, load_config
from .control import ScanControl
from .gui_core import diff_lines, history_line, local_scan
from .scanner import SAFE, default_roots, scan
from .state import StateStore

ON, OFF = "☑", "☐"


def open_location(path: str) -> None:
    """Open the folder containing path in the OS file manager."""
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if sys.platform == "win32":
        os.startfile(folder)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("HoarderFinder")
        self.geometry("1100x650")
        self.roots = default_roots()
        self.rclone = None       # rclone 'name:path' when scanning cloud/NAS
        self.serial = None       # ADB serial when scanning an Android phone
        self.items = []          # list[Item]
        self.checked = {}        # path -> bool (False = excluded from deletion)
        self.node_item = {}      # tree iid -> Item (leaves only)
        self.mode = tk.StringVar(value="quarantine")
        self.view = tk.StringVar(value="category")
        self.cfg = Config()
        self.cfg_path = None
        self.record = tk.BooleanVar(value=False)
        self.control = None      # ScanControl of the running local scan
        self.resume_id = None
        self.partial = False     # last scan was cancelled: deletion disabled

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=6)
        self.lbl = ttk.Label(top, text=self._roots_text(), wraplength=700)
        self.lbl.pack(side="left")
        ttk.Button(top, text="Scan", command=self.start_scan).pack(side="right")
        self.cancel_btn = ttk.Button(top, text="Cancel", command=self.cancel_scan, state="disabled")
        self.cancel_btn.pack(side="right", padx=6)
        ttk.Button(top, text="Cloud/NAS (rclone)", command=self.pick_remote).pack(side="right", padx=6)
        ttk.Button(top, text="Android (ADB)", command=self.pick_android).pack(side="right", padx=6)
        ttk.Button(top, text="Add folder…", command=self.add_root).pack(side="right", padx=6)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        ttk.Label(bar, text="Group by:").pack(side="left")
        for t, v in (("Category", "category"), ("Folder", "folder")):
            ttk.Radiobutton(bar, text=t, value=v, variable=self.view, command=self.render).pack(side="left", padx=4)
        if not is_admin():
            ttk.Button(bar, text="🔒 Restart as administrator", command=self.elevate).pack(side="left", padx=12)
        ttk.Checkbutton(bar, text="Record scan", variable=self.record).pack(side="left", padx=12)
        ttk.Button(bar, text="History…", command=self.history_dialog).pack(side="left")
        ttk.Button(bar, text="Load config…", command=self.load_config_dialog).pack(side="left", padx=6)
        ttk.Button(bar, text="Select only 'safe'", command=lambda: self.preset(True)).pack(side="right")
        ttk.Button(bar, text="Exclude all", command=lambda: self.preset(False)).pack(side="right", padx=6)

        cols = ("size", "score", "used", "reason", "path")
        self.tree = ttk.Treeview(self, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="Item (click the checkbox to include/exclude)")
        for c, t, w in (("size", "Size", 90), ("score", "Deletion safety", 90), ("used", "Last used", 150),
                        ("reason", "Reason", 200), ("path", "Location", 400)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="e" if c == "size" else "w")
        self.tree.column("#0", width=300)
        sb = ttk.Scrollbar(self, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", pady=6)
        self.tree.pack(fill="both", expand=True, padx=(8, 0), pady=6)
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.bind("<Button-3>", self.on_menu)
        self.tree.bind("<Button-2>", self.on_menu)
        self.menu = tk.Menu(self, tearoff=0)

        bot = ttk.Frame(self)
        bot.pack(fill="x", side="bottom", padx=8, pady=6)
        self.status = ttk.Label(bot, text="Ready.")
        self.status.pack(side="left")
        self.del_btn = ttk.Button(bot, text="Delete selected", command=self.delete)
        self.del_btn.pack(side="right")
        for t, v in (("Permanent", "permanent"), ("OS trash", "trash"), ("Quarantine (undoable)", "quarantine")):
            ttk.Radiobutton(bot, text=t, value=v, variable=self.mode).pack(side="right", padx=4)
        ttk.Button(bot, text="Restore…", command=self.restore_dialog).pack(side="right", padx=10)

    def elevate(self):
        if relaunch_elevated(["--gui"]):
            self.destroy()
        else:
            messagebox.showerror("Error", "Unable to obtain administrator privileges.")

    @staticmethod
    def used_text(i):
        if not i.last_used:
            return ""
        return time.strftime("%Y-%m-%d", time.localtime(i.last_used)) + (f" · {i.last_app}" if i.last_app else "")

    def on_select(self, _):
        sel = self.tree.selection()
        if sel and sel[0] in self.node_item:
            i = self.node_item[sel[0]]
            self.status.config(text=f"Why {i.score}/100: " + ("; ".join(i.hints) or i.reason))

    def restore_dialog(self):
        from . import quarantine as q
        win = tk.Toplevel(self)
        win.title("Quarantine — restore")
        lb = tk.Listbox(win, width=110, height=15, selectmode="extended")
        lb.pack(fill="both", expand=True, padx=8, pady=8)
        entries = []

        def load():
            entries[:] = q.read_journal()
            lb.delete(0, "end")
            for e in entries:
                lb.insert("end", f"{time.strftime('%Y-%m-%d', time.localtime(e['ts']))}  {human(e['size']):>9}  {e['orig']}")

        def do_restore():
            for idx in lb.curselection():
                try:
                    q.restore(entries[idx]["id"])
                except Exception as ex:
                    messagebox.showerror("Error", str(ex), parent=win)
            load()

        def do_purge():
            self.status.config(text=f"Freed {human(q.purge())} from expired quarantine items.")
            load()

        row = ttk.Frame(win)
        row.pack(pady=6)
        ttk.Button(row, text="Restore selected", command=do_restore).pack(side="left", padx=6)
        ttk.Button(row, text="Purge expired (>30 days)", command=do_purge).pack(side="left", padx=6)
        load()

    def pick_remote(self):
        r = simpledialog.askstring("Remote storage", "rclone remote (name:path), e.g. nas:shared/projects")
        if r:
            self.rclone, self.serial = r.strip(), None
            self.lbl.config(text=f"Remote storage: {self.rclone}")
            self.start_scan()

    def pick_android(self):
        self.rclone = None
        try:
            self.serial = android.resolve_serial(None)
        except android.AdbError as e:
            self.serial = None
            messagebox.showerror("Android", str(e))
            return
        self.lbl.config(text=f"Android device {self.serial}: {', '.join(android.DEFAULT_ROOTS)}")
        self.start_scan()

    def _roots_text(self):
        if self.rclone:
            return f"Remote storage: {self.rclone}"
        if self.serial:
            return f"Android device {self.serial}"
        return "Folders to scan: " + ", ".join(self.roots)

    def add_root(self):
        self.serial = self.rclone = None
        d = filedialog.askdirectory()
        if d and d not in self.roots:
            self.roots.append(d)
            self.lbl.config(text=self._roots_text())

    # ---- config / history ----
    def load_config_dialog(self):
        path = filedialog.askopenfilename(title="Load config (TOML)", filetypes=[("TOML", "*.toml"), ("All", "*")])
        if not path:
            return
        try:
            self.cfg = load_config(path)
        except ConfigError as e:
            messagebox.showerror("Config error", str(e))
            return
        self.cfg_path = path
        if self.cfg.roots:
            self.serial = self.rclone = None
            self.roots = list(self.cfg.roots)
        self.lbl.config(text=self._roots_text())
        self.status.config(text=f"Loaded config {os.path.basename(path)}.")

    def cancel_scan(self):
        if self.control:
            self.control.cancel()
            self.status.config(text="Cancelling…")

    def history_dialog(self):
        win = tk.Toplevel(self)
        win.title("Scan history")
        lb = tk.Listbox(win, width=120, height=12, selectmode="extended")
        lb.pack(fill="x", padx=8, pady=8)
        out = tk.Text(win, width=120, height=18)
        out.pack(fill="both", expand=True, padx=8)
        scans = []

        def load():
            with StateStore() as st:
                scans[:] = st.list_scans(50)
            lb.delete(0, "end")
            for s in scans:
                lb.insert("end", history_line(s))

        def do_diff():
            sel = [scans[i] for i in lb.curselection()]
            if len(sel) != 2:
                messagebox.showinfo("Diff", "Select exactly two scans.", parent=win)
                return
            old, new = sorted(sel, key=lambda s: s.id)
            with StateStore() as st:
                lines = diff_lines(st.diff(old.id, new.id))
            out.delete("1.0", "end")
            out.insert("end", f"Diff #{old.id} -> #{new.id}\n" + "\n".join(lines))

        def do_resume():
            sel = [scans[i] for i in lb.curselection()]
            if len(sel) != 1 or sel[0].status == "complete":
                messagebox.showinfo("Resume", "Select one cancelled/interrupted scan.", parent=win)
                return
            self.resume_id = sel[0].id
            self.roots = list(sel[0].roots)
            self.serial = self.rclone = None
            self.lbl.config(text=self._roots_text())
            win.destroy()
            self.start_scan()

        row = ttk.Frame(win)
        row.pack(pady=6)
        ttk.Button(row, text="Diff selected two", command=do_diff).pack(side="left", padx=6)
        ttk.Button(row, text="Resume selected", command=do_resume).pack(side="left", padx=6)
        ttk.Button(row, text="Refresh", command=load).pack(side="left", padx=6)
        load()

    # ---- scan ----
    def start_scan(self):
        self.status.config(text="Scanning…")
        self.tree.delete(*self.tree.get_children())
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        note = None
        try:
            if self.rclone:
                items = remote.scan(self.rclone)
            elif self.serial:
                items = android.scan(self.serial)
            else:
                self.control = ScanControl(self.cfg.max_files_per_sec, self.cfg.max_mb_per_sec)
                self.after(0, self.cancel_btn.config, {"state": "normal"})
                resume, self.resume_id = self.resume_id, None
                items, result = local_scan(
                    self.roots, self.cfg, control=self.control, record=self.record.get(), resume=resume,
                    progress=lambda p: self.after(0, self.status.config, {"text": "Scanning: " + p[-90:]}))
                if result.status == "cancelled":
                    note = "Scan cancelled; results are partial; deletion disabled."
                    if result.scan_id:
                        note += f" Resume from History (#{result.scan_id})."
                elif result.scan_id:
                    note = f"Scan recorded as #{result.scan_id}."
        except (android.AdbError, remote.RcloneError) as e:
            self.after(0, messagebox.showerror, "Error", str(e))
            return
        except Exception as e:
            self.after(0, messagebox.showerror, "Error", str(e))
            return
        finally:
            self.control = None
            self.after(0, self.cancel_btn.config, {"state": "disabled"})
        self.after(0, self.status.config, {"text": "Collecting usage and provenance information…"})
        enrich(items)
        self.after(0, self._done, items, note)

    def _done(self, items, note=None):
        self.items = items
        partial = bool(note and "cancelled" in note)
        self.partial = partial
        self.checked = {i.path: (i.safety == SAFE and not partial) for i in items}
        self.render()
        if note:
            self.status.config(text=note + " " + self.status.cget("text"))

    def preset(self, safe_only: bool):
        self.checked = {i.path: (i.safety == SAFE if safe_only else False) for i in self.items}
        self.render()

    # ---- rendering ----
    def render(self):
        self.tree.delete(*self.tree.get_children())
        self.node_item = {}
        groups = {}
        for i in self.items:
            key = i.category if self.view.get() == "category" else (os.path.dirname(i.path) or i.path)
            groups.setdefault(key, []).append(i)
        for key, its in sorted(groups.items(), key=lambda kv: -sum(x.size for x in kv[1])):
            label = key if self.view.get() == "category" else os.path.basename(key) or key
            where = "" if self.view.get() == "category" else key
            g = self.tree.insert("", "end", text=f"{OFF} {label}  ({len(its)})",
                                 values=(human(sum(x.size for x in its)), "", "", "", where), open=False)
            for i in its:
                iid = self.tree.insert(g, "end", text=f"{OFF} {os.path.basename(i.path)}",
                                       values=(human(i.size), f"{i.score}/100", self.used_text(i), i.reason + (" 🔒 requires admin" if i.needs_admin else ""), i.path))
                self.node_item[iid] = i
            self.refresh_group(g)
        self.update_status()

    def refresh_leaf(self, iid):
        i = self.node_item[iid]
        self.tree.item(iid, text=f"{ON if self.checked[i.path] else OFF} {os.path.basename(i.path)}")

    def refresh_group(self, g):
        kids = self.tree.get_children(g)
        for k in kids:
            self.refresh_leaf(k)
        n = sum(self.checked[self.node_item[k].path] for k in kids)
        mark = ON if n == len(kids) else (OFF if n == 0 else "◩")
        txt = self.tree.item(g, "text")[2:]
        self.tree.item(g, text=f"{mark} {txt}")

    def selected(self):
        return [i for i in self.items if self.checked.get(i.path)]

    def update_status(self):
        sel = self.selected()
        total = sum(i.size for i in self.items)
        self.status.config(text=f"Found {len(self.items)} items ({human(total)}) — "
                                f"selected for deletion: {len(sel)} ({human(sum(i.size for i in sel))})")
        self.del_btn.config(text=f"Delete selected ({len(sel)})")

    # ---- interaction ----
    def on_click(self, ev):
        iid = self.tree.identify_row(ev.y)
        if not iid or self.tree.identify_region(ev.x, ev.y) != "tree" \
                or "indicator" in self.tree.identify_element(ev.x, ev.y):
            return
        if iid in self.node_item:
            p = self.node_item[iid].path
            self.checked[p] = not self.checked[p]
            self.refresh_group(self.tree.parent(iid))
        else:
            kids = self.tree.get_children(iid)
            new = not all(self.checked[self.node_item[k].path] for k in kids)
            for k in kids:
                self.checked[self.node_item[k].path] = new
            self.refresh_group(iid)
        self.update_status()
        return "break"

    def on_double(self, ev):
        iid = self.tree.identify_row(ev.y)
        if iid in self.node_item:
            self.reveal(self.node_item[iid].path)
            return "break"

    def on_menu(self, ev):
        iid = self.tree.identify_row(ev.y)
        if iid not in self.node_item:
            return
        self.tree.selection_set(iid)
        i = self.node_item[iid]
        self.menu.delete(0, "end")
        self.menu.add_command(label="Open containing folder", command=lambda: self.reveal(i.path))
        self.menu.add_command(label="Exclude from deletion" if self.checked[i.path] else "Include in deletion",
                              command=lambda: self.toggle(iid))
        self.menu.tk_popup(ev.x_root, ev.y_root)

    def toggle(self, iid):
        p = self.node_item[iid].path
        self.checked[p] = not self.checked[p]
        self.refresh_group(self.tree.parent(iid))
        self.update_status()

    def reveal(self, path):
        try:
            open_location(path)
        except Exception as e:
            messagebox.showerror("Error", str(e))

    # ---- delete ----
    def delete(self):
        if self.partial:
            messagebox.showinfo("HoarderFinder", "The last scan was cancelled; rescan or resume before deleting.")
            return
        sel = self.selected()
        if not sel:
            messagebox.showinfo("HoarderFinder", "No items selected.")
            return
        mode = self.mode.get()
        perm = mode == "permanent"
        msg = f"Delete {len(sel)} items ({human(sum(i.size for i in sel))}) " + \
              {"permanent": "PERMANENTLY?\nThis cannot be undone.", "trash": "by moving them to the trash?",
                "quarantine": "by moving them to quarantine (restorable for 30 days)?"}[mode]
        if any(i.safety != SAFE for i in sel):
            msg += "\n\nWarning: your selection includes items that need review (not 'safe')."
        if not messagebox.askyesno("Confirm", msg, icon="warning"):
            return
        m = "permanent" if mode == "permanent" else "quarantine"
        try:
            if self.rclone:
                r = remote.delete(sel, self.rclone, mode=m)
            elif self.serial:
                r = android.delete(sel, self.serial, mode=m)
            else:
                r = delete_paths([i.path for i in sel], mode=mode)
        except PermissionError as e:  # read-only policy
            messagebox.showerror("HoarderFinder", str(e))
            return
        done = set(r.deleted)
        self.items = [i for i in self.items if i.path not in done]
        self.render()
        text = f"Freed {human(r.freed)}."
        if r.errors:
            messagebox.showwarning("Errors", "\n".join(f"{p}: {e}" for p, e in r.errors[:15]))
            if r.denied and not is_admin() and messagebox.askyesno(
                    "Privileges", f"{len(r.denied)} items require administrator privileges.\nRestart as administrator?"):
                self.elevate()
            text += f" Errors: {len(r.errors)}."
        self.status.config(text=text + " " + self.status.cget("text"))


def run():
    App().mainloop()
