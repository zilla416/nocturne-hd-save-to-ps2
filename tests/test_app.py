"""The steps behind the window (nocturne_save/app.py), without the window.

Properties:
  1. steam_saves finds every <APPDATA>/Sega/smt3hd/<account>/SMT3HDDATA.sav, and nothing else;
  2. settings: what is saved is loaded back; a missing or broken settings file gives empty settings; only known text settings are kept;
  3. read_hd_save: an encrypted file with a made-up key lists only the save slots in use, each with its number, summary and problems; an already decrypted
     file needs no key; an encrypted one without a key, or with the wrong key, is refused with a ValueError; progress is reported;
  4. find_template accepts the BASLUS-20911-dds3-N folder or the save file inside it, and refuses a wrong name, a wrong size and a missing icon;
  5. free_slots lists the card slots 0 to 4 that have no folder yet;
  6. convert_save writes the card folder, equal to hdsave.convert of the same record; it refuses a save with problems, an empty save slot and a card slot in use.
"""
import struct
import tempfile
import unittest
from pathlib import Path

from helpers import IV, KEY, clean_record, cs_text, disc_with_font, hd_file, hs, letter_font, make_template, row
from nocturne_save import app


def empty_record(m):
	rec = bytearray(m["hd_size"])
	rec[:4] = hs.MARKER
	return bytes(rec)


class Steam(unittest.TestCase):
	def test_steam_saves(self):
		with tempfile.TemporaryDirectory() as d:
			d = Path(d)
			self.assertEqual(app.steam_saves(d), [])
			want = []
			for acct in ("7656119", "1234"):
				p = d / "Sega" / "smt3hd" / acct / "SMT3HDDATA.sav"
				p.parent.mkdir(parents=True)
				p.write_bytes(b"x")
				want.append(p)
			(d / "Sega" / "smt3hd" / "other.txt").write_bytes(b"x")
			(d / "Sega" / "smt3hd" / "empty").mkdir()
			self.assertEqual(sorted(app.steam_saves(d)), sorted(want))
		self.assertIsInstance(app.steam_saves(None), list)   # the real APPDATA, or none: no crash either way


class Settings(unittest.TestCase):
	def test_round_trip_and_bad_files(self):
		with tempfile.TemporaryDirectory() as d:
			p = app.settings_file(Path(d))
			self.assertEqual(app.load_settings(p), {})
			s = {"savecrypt": "C:/x/SaveCrypt.cs", "template": "D:/card/BASLUS-20911-dds3-0", "iso": "D:/disc.iso", "out": "D:/out", "save": "D:/a.sav"}
			app.save_settings(p, s)
			self.assertEqual(app.load_settings(p), s)
			app.save_settings(p, dict(s, junk="x", iso=5))
			self.assertEqual(app.load_settings(p), {k: v for k, v in s.items() if k != "iso"})
			p.write_text('{"iso": 5, "out": ["x"], "junk": "x", "save": "D:/a.sav"}', encoding="utf-8")   # written by hand, not by save_settings
			self.assertEqual(app.load_settings(p), {"save": "D:/a.sav"})
			p.write_text("{not json", encoding="utf-8")
			self.assertEqual(app.load_settings(p), {})
			p.write_text("[1, 2]", encoding="utf-8")
			self.assertEqual(app.load_settings(p), {})


class ReadSave(unittest.TestCase):
	def setUp(self):
		self.m = hs.load_map()
		self.tmp = tempfile.TemporaryDirectory()
		self.d = Path(self.tmp.name)
		self.cs = self.d / "SaveCrypt.cs"
		self.cs.write_text(cs_text(KEY, IV), encoding="utf-8")
		self.plain = hd_file([empty_record(self.m), clean_record(self.m, level=12), empty_record(self.m), clean_record(self.m, level=99, macca=5)])
		self.enc = self.d / "SMT3HDDATA.sav"
		self.enc.write_bytes(hs.cbc_encrypt(KEY, IV, self.plain))

	def tearDown(self):
		self.tmp.cleanup()

	def test_lists_the_saves_in_use(self):
		seen = []
		data, slots = app.read_hd_save(self.enc, self.cs, progress=lambda a, b: seen.append((a, b)))
		self.assertEqual(data, self.plain)
		self.assertEqual([s.number for s in slots], [1, 3])
		self.assertEqual([s.summary["level"] for s in slots], [12, 99])
		self.assertEqual(slots[1].summary["macca"], 5)
		self.assertEqual([s.problems for s in slots], [[], []])
		self.assertTrue(seen and seen[-1][0] == seen[-1][1])

	def test_decrypted_file_needs_no_key(self):
		p = self.d / "dec.sav"
		p.write_bytes(self.plain)
		data, slots = app.read_hd_save(p, None)
		self.assertEqual([s.number for s in slots], [1, 3])

	def test_refusals(self):
		with self.assertRaises(ValueError):
			app.read_hd_save(self.enc, None)
		wrong = self.d / "wrong.cs"
		wrong.write_text(cs_text(bytes(32), IV), encoding="utf-8")
		with self.assertRaises(ValueError):
			app.read_hd_save(self.enc, wrong)
		junk = self.d / "junk.sav"
		junk.write_bytes(b"\1" * 100)
		with self.assertRaises(ValueError):
			app.read_hd_save(junk, self.cs)


class Template(unittest.TestCase):
	def test_find_template(self):
		with tempfile.TemporaryDirectory() as d:
			f = make_template(Path(d) / "card", 2)
			self.assertEqual(app.find_template(f), f)
			self.assertEqual(app.find_template(f / f.name), f)
			bad = make_template(Path(d) / "short", 1, block=bytes(100))
			with self.assertRaises(ValueError):
				app.find_template(bad)
			noicon = make_template(Path(d) / "noicon", 1)
			(noicon / "base.ico").unlink()
			with self.assertRaises(ValueError):
				app.find_template(noicon)
			other = Path(d) / "BASLUS-20000-other"
			other.mkdir()
			with self.assertRaises(ValueError):
				app.find_template(other)
			with self.assertRaises(ValueError):
				app.find_template(Path(d) / "nothere")

	def test_free_slots(self):
		with tempfile.TemporaryDirectory() as d:
			self.assertEqual(app.free_slots(Path(d) / "new"), [0, 1, 2, 3, 4])
			make_template(Path(d), 0)
			make_template(Path(d), 3)
			self.assertEqual(app.free_slots(Path(d)), [1, 2, 4])


class ConvertSave(unittest.TestCase):
	def test_convert_save(self):
		m = hs.load_map()
		font = letter_font()
		with tempfile.TemporaryDirectory() as d:
			d = Path(d)
			iso = d / "disc.iso"
			iso.write_bytes(disc_with_font(font))
			card = d / "card"
			tpl = make_template(card, 0, block=bytes(range(256)) * (0x1A510 // 256) + bytes(0x1A510 % 256))
			bad = bytearray(clean_record(m))
			bad[row(m, "GameFileInfo.Lv")["hd"][0]] ^= 1   # the header's level is not the hero's
			data = hd_file([clean_record(m, level=30), bytes(bad), empty_record(m)])
			slots = app.list_slots(data)
			self.assertEqual([(s.number, bool(s.problems)) for s in slots], [(0, False), (1, True)])
			out = app.convert_save(data, 0, tpl, iso, card, 2)
			self.assertEqual(out, card / "BASLUS-20911-dds3-2")
			want = hs.convert(data[4:4 + m["hd_size"]], m, (tpl / tpl.name).read_bytes(), font)
			self.assertEqual((out / out.name).read_bytes(), want)
			self.assertEqual((out / "icon.sys").read_bytes(), (tpl / "icon.sys").read_bytes())
			self.assertEqual(app.free_slots(card), [1, 3, 4])
			with self.assertRaises(ValueError):
				app.convert_save(data, 1, tpl, iso, card, 3)   # problems
			with self.assertRaises(ValueError):
				app.convert_save(data, 2, tpl, iso, card, 3)   # empty save slot
			with self.assertRaises(ValueError):
				app.convert_save(data, 0, tpl, iso, card, 2)   # card slot in use
			self.assertEqual(app.free_slots(card), [1, 3, 4], "nothing written by a refusal")
			self.assertEqual(struct.unpack_from("<I", (out / out.name).read_bytes(), 0)[0], int.from_bytes(b"VER\x05", "little"))


if __name__ == "__main__":
	unittest.main()
