"""The window (nocturne_save/gui.py), driven by code. Skipped where Tk cannot open a window.

Properties:
  1. the window opens with the remembered settings filled in, and the Steam save found under APPDATA;
  2. reading a save fills the list with the saves in use (level and Macca shown, no names); a save with problems is marked and cannot be converted;
  3. converting writes the card folder, remembers the chosen files, and offers the next free card slot; a missing input gives a message, not a crash.
"""
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from helpers import IV, KEY, clean_record, cs_text, disc_with_font, hd_file, hs, letter_font, make_template, row
from nocturne_save import app, gui


def pump(root, until, timeout=30):
	end = time.time() + timeout
	while not until():
		if time.time() > end:
			raise AssertionError("the window did not finish in time")
		root.update()
		time.sleep(0.01)


class Window(unittest.TestCase):
	def setUp(self):
		try:
			self.root = tk.Tk()
		except tk.TclError as e:
			self.skipTest(f"no window possible here: {e}")
		self.root.withdraw()
		self.tmp = tempfile.TemporaryDirectory()
		d = self.d = Path(self.tmp.name)
		m = self.m = hs.load_map()
		self.appdata = d / "appdata"
		save = self.appdata / "Sega" / "smt3hd" / "123" / "SMT3HDDATA.sav"
		save.parent.mkdir(parents=True)
		bad = bytearray(clean_record(m))
		bad[row(m, "GameFileInfo.Lv")["hd"][0]] ^= 1
		self.plain = hd_file([clean_record(m, level=40, macca=900), bytes(bad)])
		save.write_bytes(hs.cbc_encrypt(KEY, IV, self.plain))
		self.save = save
		self.cs = d / "SaveCrypt.cs"
		self.cs.write_text(cs_text(KEY, IV), encoding="utf-8")
		self.iso = d / "disc.iso"
		self.iso.write_bytes(disc_with_font(letter_font()))
		self.card = d / "card"
		self.tpl = make_template(self.card, 0)
		self.messages = []

	def tearDown(self):
		if hasattr(self, "root"):
			self.root.destroy()
			self.tmp.cleanup()

	def window(self):
		return gui.App(self.root, appdata=self.appdata, notify=lambda kind, text: self.messages.append((kind, text)))

	def test_prefill(self):
		app.save_settings(app.settings_file(self.appdata), {"savecrypt": str(self.cs), "iso": str(self.iso)})
		w = self.window()
		self.assertEqual(w.vars["save"].get(), str(self.save))
		self.assertEqual(w.vars["savecrypt"].get(), str(self.cs))
		self.assertEqual(w.vars["iso"].get(), str(self.iso))

	def test_read_and_convert(self):
		w = self.window()
		w.vars["savecrypt"].set(str(self.cs))
		w.read_saves()
		pump(self.root, lambda: not w.busy)
		self.assertEqual(self.messages, [])
		items = w.tree.get_children()
		self.assertEqual(len(items), 2)
		first = w.tree.item(items[0], "values")
		self.assertIn("40", [str(x) for x in first])
		self.assertIn("900", [str(x) for x in first])
		w.tree.selection_set(items[1])
		w.vars["template"].set(str(self.tpl))
		w.vars["iso"].set(str(self.iso))
		w.vars["out"].set(str(self.card))
		w.refresh_slots()
		self.assertEqual(w.vars["slot"].get(), "1")
		w.convert()
		self.assertEqual(self.messages[-1][0], "error", "a save with problems is not converted")
		self.assertFalse((self.card / "BASLUS-20911-dds3-1").exists())
		w.tree.selection_set(items[0])
		w.convert()
		pump(self.root, lambda: not w.busy)
		self.assertEqual(self.messages[-1][0], "info", self.messages[-1])
		self.assertTrue((self.card / "BASLUS-20911-dds3-1" / "BASLUS-20911-dds3-1").is_file())
		self.assertEqual(w.vars["slot"].get(), "2", "the next free slot is offered")
		s = app.load_settings(app.settings_file(self.appdata))
		self.assertEqual((s["savecrypt"], s["iso"], s["out"]), (str(self.cs), str(self.iso), str(self.card)))

	def test_missing_inputs(self):
		w = self.window()
		w.vars["save"].set("")
		w.read_saves()
		pump(self.root, lambda: not w.busy)
		self.assertEqual(self.messages[-1][0], "error")
		w.convert()
		self.assertEqual(self.messages[-1][0], "error")


if __name__ == "__main__":
	unittest.main()
