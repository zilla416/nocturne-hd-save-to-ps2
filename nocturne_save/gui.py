"""The window: four steps, one button each. The slow parts (decrypting, converting) run in a worker thread; the window only reads their results from a
queue, so it stays responsive (tests: tests/test_gui.py)."""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import app

SAVEUTIL_URL = "https://github.com/zarroboogs/smt3hdpc.saveutil"
POLL_MS = 50
COLUMNS = (("slot", "Slot", 50), ("level", "Level", 60), ("hours", "Play time (h, approx.)", 140), ("macca", "Macca", 90),
	("demons", "Demons", 70), ("magatama", "Magatama", 80), ("compendium", "Compendium", 90), ("status", "Status", 220))


def _default_notify(kind, text):
	(messagebox.showerror if kind == "error" else messagebox.showinfo)("Nocturne HD save to PS2", text)


class App:
	def __init__(self, root, appdata=None, notify=None):
		self.root = root
		self.appdata = Path(appdata) if appdata else app.appdata_dir()
		self.settings_path = app.settings_file(self.appdata) if self.appdata else None
		self.notify = notify or _default_notify
		self.busy = False
		self.data, self.slots, self.last_card = None, {}, None
		self.jobs = queue.Queue()
		s = app.load_settings(self.settings_path) if self.settings_path else {}
		found = app.steam_saves(self.appdata)
		self.vars = {k: tk.StringVar(root, s.get(k, "")) for k in app.SETTING_KEYS}
		if not self.vars["save"].get() and found:
			self.vars["save"].set(str(found[0]))
		self.vars["slot"] = tk.StringVar(root, "")
		self.status = tk.StringVar(root, "Step 1: read your HD save.")
		self.progress = tk.DoubleVar(root, 0)
		self._build()
		self.refresh_slots()

	# ---- layout ----

	def _row(self, parent, r, label, key, browse):
		ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=2)
		ttk.Entry(parent, textvariable=self.vars[key], width=70).grid(row=r, column=1, sticky="ew", pady=2)
		ttk.Button(parent, text="Browse...", command=browse).grid(row=r, column=2, padx=(8, 0), pady=2)

	def _build(self):
		root = self.root
		root.title("Nocturne HD save to PS2")
		f = ttk.Frame(root, padding=12)
		f.grid(sticky="nsew")
		root.columnconfigure(0, weight=1)
		root.rowconfigure(0, weight=1)
		f.columnconfigure(0, weight=1)

		s1 = ttk.LabelFrame(f, text="1. Your HD Remaster save (Steam)", padding=8)
		s1.grid(row=0, column=0, sticky="ew")
		s1.columnconfigure(1, weight=1)
		self._row(s1, 0, "SMT3HDDATA.sav", "save", self.browse_save)
		self._row(s1, 1, "SaveCrypt.cs", "savecrypt", self.browse_savecrypt)
		ttk.Button(s1, text="Where do I get SaveCrypt.cs?", command=lambda: webbrowser.open(SAVEUTIL_URL)).grid(row=2, column=1, sticky="w", pady=2)
		ttk.Button(s1, text="Read saves", command=self.read_saves).grid(row=3, column=0, sticky="w", pady=(6, 2))
		ttk.Progressbar(s1, variable=self.progress, maximum=1.0).grid(row=3, column=1, columnspan=2, sticky="ew", pady=(6, 2))

		lst = ttk.Frame(f)
		lst.grid(row=1, column=0, sticky="nsew", pady=8)
		lst.columnconfigure(0, weight=1)
		f.rowconfigure(1, weight=1)
		self.tree = ttk.Treeview(lst, columns=[c for c, _, _ in COLUMNS], show="headings", height=6, selectmode="browse")
		for c, title, width in COLUMNS:
			self.tree.heading(c, text=title)
			self.tree.column(c, width=width, anchor="w" if c == "status" else "center")
		self.tree.grid(row=0, column=0, sticky="nsew")

		s2 = ttk.LabelFrame(f, text="2. Your own PS2 save of Nocturne (its icon and settings are reused)", padding=8)
		s2.grid(row=2, column=0, sticky="ew")
		s2.columnconfigure(1, weight=1)
		self._row(s2, 0, "BASLUS-20911-dds3-N", "template", self.browse_template)

		s3 = ttk.LabelFrame(f, text="3. Your Nocturne (USA) disc image (only its name font is read)", padding=8)
		s3.grid(row=3, column=0, sticky="ew", pady=8)
		s3.columnconfigure(1, weight=1)
		self._row(s3, 0, "Disc image (.iso)", "iso", self.browse_iso)

		s4 = ttk.LabelFrame(f, text="4. Where to write the new save", padding=8)
		s4.grid(row=4, column=0, sticky="ew")
		s4.columnconfigure(1, weight=1)
		self._row(s4, 0, "Folder", "out", self.browse_out)
		ttk.Label(s4, text="Card slot").grid(row=1, column=0, sticky="w", pady=2)
		self.slot_box = ttk.Combobox(s4, textvariable=self.vars["slot"], width=5, state="readonly")
		self.slot_box.grid(row=1, column=1, sticky="w", pady=2)

		bar = ttk.Frame(f)
		bar.grid(row=5, column=0, sticky="ew", pady=(10, 0))
		bar.columnconfigure(2, weight=1)
		ttk.Button(bar, text="Convert", command=self.convert).grid(row=0, column=0)
		self.open_button = ttk.Button(bar, text="Open folder", command=self.open_out, state="disabled")
		self.open_button.grid(row=0, column=1, padx=8)
		ttk.Label(bar, textvariable=self.status).grid(row=0, column=2, sticky="w")
		self.vars["out"].trace_add("write", lambda *_: self.refresh_slots())

	# ---- file choosers ----

	def _pick(self, key, **kw):
		cur = self.vars[key].get()
		if cur:
			kw.setdefault("initialdir", str(Path(cur).parent))
		p = filedialog.askopenfilename(parent=self.root, **kw)
		if p:
			self.vars[key].set(p)

	def browse_save(self):
		found = app.steam_saves(self.appdata)
		kw = {"initialdir": str(found[0].parent)} if found and not self.vars["save"].get() else {}
		self._pick("save", title="Your SMT3HDDATA.sav", filetypes=[("HD Remaster save", "*.sav"), ("All files", "*.*")], **kw)

	def browse_savecrypt(self):
		self._pick("savecrypt", title="SaveCrypt.cs from smt3hdpc.saveutil", filetypes=[("SaveCrypt.cs", "*.cs"), ("All files", "*.*")])

	def browse_template(self):
		p = filedialog.askdirectory(parent=self.root, title="Your PS2 save folder BASLUS-20911-dds3-N", mustexist=True)
		if p:
			self.vars["template"].set(p)
			if not self.vars["out"].get():
				self.vars["out"].set(str(Path(p).parent))

	def browse_iso(self):
		self._pick("iso", title="Your Nocturne (USA) disc image", filetypes=[("Disc image", "*.iso"), ("All files", "*.*")])

	def browse_out(self):
		p = filedialog.askdirectory(parent=self.root, title="Where to write the new save folder")
		if p:
			self.vars["out"].set(p)

	# ---- actions ----

	def refresh_slots(self):
		out = self.vars["out"].get()
		free = app.free_slots(out) if out else list(range(5))
		self.slot_box["values"] = [str(k) for k in free]
		self.vars["slot"].set(str(free[0]) if free else "")

	def _remember(self):
		if self.settings_path:
			try:
				app.save_settings(self.settings_path, {k: self.vars[k].get() for k in app.SETTING_KEYS})
			except OSError:
				pass   # remembering is a convenience only

	def _run(self, work, done):
		self.busy = True

		def worker():
			try:
				self.jobs.put(("done", done, work()))
			except (OSError, ValueError) as e:
				self.jobs.put(("error", None, str(e)))
		threading.Thread(target=worker, daemon=True).start()
		self.root.after(POLL_MS, self._poll)

	def _poll(self):
		try:
			while True:
				kind, done, value = self.jobs.get_nowait()
				if kind == "progress":
					self.progress.set(value)
					continue
				self.busy = False
				if kind == "error":
					self.status.set("")
					self.notify("error", value)
				else:
					done(value)
				return
		except queue.Empty:
			self.root.after(POLL_MS, self._poll)

	def read_saves(self):
		save, cs = self.vars["save"].get().strip(), self.vars["savecrypt"].get().strip()
		if not save or not Path(save).is_file():
			self.notify("error", "Choose your SMT3HDDATA.sav first.")
			return
		self.tree.delete(*self.tree.get_children())
		self.data, self.slots = None, {}
		self.status.set("Reading the save (this takes a few seconds)...")
		self.progress.set(0)

		def progress(a, b):
			self.jobs.put(("progress", None, a / b))
		self._run(lambda: app.read_hd_save(save, cs or None, progress), self._loaded)

	def _loaded(self, result):
		self.data, slots = result
		self.slots = {}
		for s in slots:
			v = s.summary
			status = "ready" if not s.problems else "cannot convert: " + s.problems[0]
			iid = self.tree.insert("", "end", values=(s.number, v["level"], v["play_hours_at_30"], v["macca"], v["demons"], v["magatama"], v["compendium"], status))
			self.slots[iid] = s
		kids = self.tree.get_children()
		if kids:
			self.tree.selection_set(kids[0])
		self.status.set(f"{len(slots)} save(s) found. Pick one, then fill in steps 2 to 4." if slots else "No saves in use in this file.")
		self._remember()

	def convert(self):
		sel = self.tree.selection()
		if self.data is None or not sel:
			self.notify("error", "Read your HD save and pick one of its saves first.")
			return
		s = self.slots[sel[0]]
		if s.problems:
			self.notify("error", "This save would not carry over cleanly:\n" + "\n".join(s.problems[:5]))
			return
		missing = [name for key, name in (("template", "your PS2 save folder"), ("iso", "your disc image"), ("out", "a folder to write to")) if not self.vars[key].get().strip()]
		if missing or not self.vars["slot"].get():
			self.notify("error", "Still needed: " + (", ".join(missing) if missing else "a free card slot (all 5 are in use in that folder)") + ".")
			return
		data, number = self.data, s.number
		tpl, iso, out, card = (self.vars[k].get().strip() for k in ("template", "iso", "out", "slot"))
		self.status.set("Converting...")
		self._run(lambda: app.convert_save(data, number, tpl, iso, out, int(card)), self._converted)

	def _converted(self, folder):
		self.last_card = folder
		self.open_button["state"] = "normal"
		self.refresh_slots()
		self._remember()
		self.status.set(f"Written: {folder.name}")
		self.notify("info", f"Done. The new save is in\n{folder}\n\nCopy this folder into the memory card folder your game or emulator uses.")

	def open_out(self):
		if not self.last_card:
			return
		target = str(self.last_card.parent)
		if sys.platform.startswith("win"):
			os.startfile(target)   # noqa: S606 (opens Explorer)
		else:
			subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target])


def main():
	root = tk.Tk()
	App(root)
	root.minsize(760, 560)
	root.mainloop()
