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
from .scanner import SAFE, default_roots, scan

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
        self.title("CleanFinder")
        self.geometry("1100x650")
        self.roots = default_roots()
        self.rclone = None       # rclone 'nome:percorso' when scanning cloud/NAS
        self.serial = None       # ADB serial when scanning an Android phone
        self.items = []          # list[Item]
        self.checked = {}        # path -> bool (False = excluded from deletion)
        self.node_item = {}      # tree iid -> Item (leaves only)
        self.mode = tk.StringVar(value="quarantine")
        self.view = tk.StringVar(value="category")

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=6)
        self.lbl = ttk.Label(top, text=self._roots_text(), wraplength=700)
        self.lbl.pack(side="left")
        ttk.Button(top, text="Analizza", command=self.start_scan).pack(side="right")
        ttk.Button(top, text="Cloud/NAS (rclone)", command=self.pick_remote).pack(side="right", padx=6)
        ttk.Button(top, text="Android (ADB)", command=self.pick_android).pack(side="right", padx=6)
        ttk.Button(top, text="Aggiungi cartella…", command=self.add_root).pack(side="right", padx=6)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        ttk.Label(bar, text="Raggruppa per:").pack(side="left")
        for t, v in (("Categoria", "category"), ("Cartella", "folder")):
            ttk.Radiobutton(bar, text=t, value=v, variable=self.view, command=self.render).pack(side="left", padx=4)
        if not is_admin():
            ttk.Button(bar, text="🔒 Riavvia come amministratore", command=self.elevate).pack(side="left", padx=12)
        ttk.Button(bar, text="Seleziona solo 'safe'", command=lambda: self.preset(True)).pack(side="right")
        ttk.Button(bar, text="Escludi tutto", command=lambda: self.preset(False)).pack(side="right", padx=6)

        cols = ("size", "score", "used", "reason", "path")
        self.tree = ttk.Treeview(self, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="Elemento  (clic sulla casella per includere/escludere)")
        for c, t, w in (("size", "Dimensione", 90), ("score", "Cancellabilità", 90), ("used", "Ultimo uso", 150),
                        ("reason", "Motivo", 200), ("path", "Posizione", 400)):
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
        self.status = ttk.Label(bot, text="Pronto.")
        self.status.pack(side="left")
        self.del_btn = ttk.Button(bot, text="Cancella selezionati", command=self.delete)
        self.del_btn.pack(side="right")
        for t, v in (("Definitivo", "permanent"), ("Cestino OS", "trash"), ("Quarantena (annullabile)", "quarantine")):
            ttk.Radiobutton(bot, text=t, value=v, variable=self.mode).pack(side="right", padx=4)
        ttk.Button(bot, text="Ripristina…", command=self.restore_dialog).pack(side="right", padx=10)

    def elevate(self):
        if relaunch_elevated(["--gui"]):
            self.destroy()
        else:
            messagebox.showerror("Errore", "Impossibile ottenere i privilegi di amministratore.")

    @staticmethod
    def used_text(i):
        if not i.last_used:
            return ""
        return time.strftime("%Y-%m-%d", time.localtime(i.last_used)) + (f" · {i.last_app}" if i.last_app else "")

    def on_select(self, _):
        sel = self.tree.selection()
        if sel and sel[0] in self.node_item:
            i = self.node_item[sel[0]]
            self.status.config(text=f"Perché {i.score}/100: " + ("; ".join(i.hints) or i.reason))

    def restore_dialog(self):
        from . import quarantine as q
        win = tk.Toplevel(self)
        win.title("Quarantena — ripristina")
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
                    messagebox.showerror("Errore", str(ex), parent=win)
            load()

        def do_purge():
            self.status.config(text=f"Liberati {human(q.purge())} dalla quarantena scaduta.")
            load()

        row = ttk.Frame(win)
        row.pack(pady=6)
        ttk.Button(row, text="Ripristina selezionati", command=do_restore).pack(side="left", padx=6)
        ttk.Button(row, text="Svuota scaduti (>30 gg)", command=do_purge).pack(side="left", padx=6)
        load()

    def pick_remote(self):
        r = simpledialog.askstring("Storage remoto", "Remote rclone (nome:percorso), es. nas:condiviso/progetti")
        if r:
            self.rclone, self.serial = r.strip(), None
            self.lbl.config(text=f"Storage remoto: {self.rclone}")
            self.start_scan()

    def pick_android(self):
        self.rclone = None
        try:
            self.serial = android.resolve_serial(None)
        except android.AdbError as e:
            self.serial = None
            messagebox.showerror("Android", str(e))
            return
        self.lbl.config(text=f"Dispositivo Android {self.serial}: {', '.join(android.DEFAULT_ROOTS)}")
        self.start_scan()

    def _roots_text(self):
        if self.rclone:
            return f"Storage remoto: {self.rclone}"
        if self.serial:
            return f"Dispositivo Android {self.serial}"
        return "Cartelle analizzate: " + ", ".join(self.roots)

    def add_root(self):
        self.serial = self.rclone = None
        d = filedialog.askdirectory()
        if d and d not in self.roots:
            self.roots.append(d)
            self.lbl.config(text=self._roots_text())

    # ---- scan ----
    def start_scan(self):
        self.status.config(text="Analisi in corso…")
        self.tree.delete(*self.tree.get_children())
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        try:
            if self.rclone:
                items = remote.scan(self.rclone)
            elif self.serial:
                items = android.scan(self.serial)
            else:
                items = scan(self.roots, progress=lambda p: self.after(0, self.status.config, {"text": "Analisi: " + p[-90:]}))
        except (android.AdbError, remote.RcloneError) as e:
            self.after(0, messagebox.showerror, "Errore", str(e))
            return
        self.after(0, self.status.config, {"text": "Raccolta informazioni su utilizzo e provenienza…"})
        enrich(items)
        self.after(0, self._done, items)

    def _done(self, items):
        self.items = items
        self.checked = {i.path: i.safety == SAFE for i in items}
        self.render()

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
                                       values=(human(i.size), f"{i.score}/100", self.used_text(i), i.reason + (" 🔒 richiede admin" if i.needs_admin else ""), i.path))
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
        self.status.config(text=f"Trovati {len(self.items)} elementi ({human(total)}) — "
                                f"selezionati per l'eliminazione: {len(sel)} ({human(sum(i.size for i in sel))})")
        self.del_btn.config(text=f"Cancella selezionati ({len(sel)})")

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
        self.menu.add_command(label="Apri cartella contenitore", command=lambda: self.reveal(i.path))
        self.menu.add_command(label="Escludi dall'eliminazione" if self.checked[i.path] else "Includi nell'eliminazione",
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
            messagebox.showerror("Errore", str(e))

    # ---- delete ----
    def delete(self):
        sel = self.selected()
        if not sel:
            messagebox.showinfo("CleanFinder", "Nessun elemento selezionato.")
            return
        mode = self.mode.get()
        perm = mode == "permanent"
        msg = f"Cancellare {len(sel)} elementi ({human(sum(i.size for i in sel))}) " + \
              {"permanent": "DEFINITIVAMENTE?\nNon sarà recuperabile.", "trash": "spostandoli nel cestino?",
                "quarantine": "spostandoli in quarantena (ripristinabili per 30 giorni)?"}[mode]
        if any(i.safety != SAFE for i in sel):
            msg += "\n\nAttenzione: la selezione include elementi da rivedere (non 'safe')."
        if not messagebox.askyesno("Conferma", msg, icon="warning"):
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
            messagebox.showerror("CleanFinder", str(e))
            return
        done = set(r.deleted)
        self.items = [i for i in self.items if i.path not in done]
        self.render()
        text = f"Liberati {human(r.freed)}."
        if r.errors:
            messagebox.showwarning("Errori", "\n".join(f"{p}: {e}" for p, e in r.errors[:15]))
            if r.denied and not is_admin() and messagebox.askyesno(
                    "Privilegi", f"{len(r.denied)} elementi richiedono i diritti di amministratore.\nRiavviare come amministratore?"):
                self.elevate()
            text += f" Errori: {len(r.errors)}."
        self.status.config(text=text + " " + self.status.cget("text"))


def run():
    App().mainloop()
