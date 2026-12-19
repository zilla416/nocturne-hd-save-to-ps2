"""The PS2 save written from an HD save record.

Properties:
  1. the disc's file list: for a made-up DDS3.DDT, ddt_lookup finds every file's sector and size, and nothing for a path that is not there or runs through a file;
  2. the disc image: the ISO 9660 reader lists a made-up image's root files with their sizes and contents; a file that is not ISO 9660 is refused; disc_file
     finds font/name_ent.fnt through DDS3.DDT and DDS3.IMG, and refuses a disc without them;
  3. the font: a made-up font in the game's layout (decomp src/smt3/interface/frFont.c frAddFontStyle, frWrap.c frDecodeFontRow) gives back each glyph's bytes,
     padded with zeros to 288; a glyph longer than 288 bytes is refused;
  4. the name pictures: name_glyphs puts the glyph of each name letter (letter - 0x20) into the name's next slot, 16 slots a name, zeros after;
  5. convert: for random HD records whose numbers fit, the PS2 block has 0x1A510 bytes, "VER" and version 5; read_ps2 of it gives read_record's values for
     every same, int and text row and every unit; PS2-only rows hold the template's bytes (template), zeros (zero, load_sets) or the name pictures (glyphs);
  6. convert refuses a number too big for its PS2 place, a non-zero "zero" group and a name that is not plain ASCII;
  7. the card folder is BASLUS-20911-dds3-<slot> (decomp src/smt3/mc/slMain.c slSaveDirFmt) with the block under the same name and the template's icon.sys
     and base.ico; an existing folder, one in the HD game's save folder and a slot the game does not list (outside 0 to 4) are refused;
  8. with your own files (HDSAVE_TEST_DECRYPTED, HDSAVE_TEST_TEMPLATE, HDSAVE_TEST_ISO; skipped otherwise): each save in use converts, the command line
     writes the card, and the font read from your disc draws exactly the letters the real game drew into your own PS2 save.
"""
import struct
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

from helpers import build_ddt, build_iso, disc_with_font, env_path, hs, letter_font, made_up_font, random_record, row
from nocturne_save import iso9660


class Disc(unittest.TestCase):
	@settings(max_examples=40, deadline=None)
	@given(st.dictionaries(st.text(alphabet="ABCDEFGHIJ_0123", min_size=1, max_size=6),
		st.one_of(st.tuples(st.integers(0, 1 << 20), st.integers(1, 1 << 20)),
			st.dictionaries(st.text(alphabet="abcdef", min_size=1, max_size=4), st.tuples(st.integers(0, 1 << 20), st.integers(1, 1 << 20)), min_size=1, max_size=4)),
		min_size=1, max_size=6))
	def test_every_file_is_found(self, tree):
		ddt = build_ddt(tree)
		for name, sub in tree.items():
			if isinstance(sub, dict):
				for leaf, (loc, size) in sub.items():
					self.assertEqual(hs.ddt_lookup(ddt, f"{name}/{leaf}"), (loc, size))
				self.assertIsNone(hs.ddt_lookup(ddt, f"{name}/zzzzzzz"))
			else:
				self.assertEqual(hs.ddt_lookup(ddt, name), sub)
				self.assertIsNone(hs.ddt_lookup(ddt, f"{name}/x"), "a path through a file")
		self.assertIsNone(hs.ddt_lookup(ddt, "nothere_9"))

	@settings(max_examples=20, deadline=None)
	@given(st.dictionaries(st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_", min_size=1, max_size=8).map(lambda s: s + ".BIN"),
		st.binary(max_size=5000), min_size=1, max_size=5))
	def test_iso_root_files(self, files):
		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "disc.iso"
			p.write_bytes(build_iso(files))
			with iso9660.Iso(p) as iso:
				got = {name: iso.read(lba * iso9660.SECTOR, size) for lba, size, is_dir, name in iso.root_files()}
		self.assertEqual(got, files)

	def test_not_an_iso_is_refused(self):
		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "x.iso"
			p.write_bytes(bytes(40000))
			with self.assertRaises(ValueError):
				iso9660.Iso(p)

	def test_disc_file(self):
		font = letter_font()
		with tempfile.TemporaryDirectory() as d:
			p = Path(d) / "disc.iso"
			p.write_bytes(disc_with_font(font))
			self.assertEqual(hs.disc_file(p, hs.FONT_PATH), font)
			with self.assertRaises(ValueError):
				hs.disc_file(p, "font/nothere.fnt")
			q = Path(d) / "other.iso"
			q.write_bytes(build_iso({"SYSTEM.CNF": b"x"}))
			with self.assertRaises(ValueError):
				hs.disc_file(q, hs.FONT_PATH)


class Font(unittest.TestCase):
	@settings(max_examples=60, deadline=None)
	@given(st.lists(st.binary(min_size=1, max_size=hs.GLYPH_BYTES), min_size=1, max_size=8), st.booleans())
	def test_each_glyph_comes_back(self, glyphs, extra):
		font = made_up_font(glyphs, extra)
		for i, g in enumerate(glyphs):
			self.assertEqual(hs.font_glyph(font, i), g.ljust(hs.GLYPH_BYTES, b"\0"), i)

	def test_a_glyph_too_long_is_refused(self):
		font = made_up_font([b"\1" * (hs.GLYPH_BYTES + 1)])
		with self.assertRaises(ValueError):
			hs.font_glyph(font, 0)

	def test_name_glyphs_put_each_letter_in_its_slot(self):
		glyphs = [bytes([i + 1]) * 3 for i in range(0x5F)]   # glyph i draws letter 0x20 + i
		font = made_up_font(glyphs)
		code = bytearray(0xDC)
		names = [("Ab", "c"), ("", ""), ("XYZ", "q r"), ("~", "")]
		for t, (a, b) in enumerate(names):
			code[2 * t], code[2 * t + 1] = len(a), len(b)
			for i, ch in enumerate(a + b):
				struct.pack_into(">H", code, 8 + t * 0x20 + i * 2, ord(ch))
		data = hs.name_glyphs(bytes(code), font)
		self.assertEqual(len(data), 4 * hs.NAME_SLOTS * hs.GLYPH_BYTES)
		for t, (a, b) in enumerate(names):
			for slot in range(hs.NAME_SLOTS):
				at = (t * hs.NAME_SLOTS + slot) * hs.GLYPH_BYTES
				want = glyphs[ord((a + b)[slot]) - 0x20].ljust(hs.GLYPH_BYTES, b"\0") if slot < len(a + b) else bytes(hs.GLYPH_BYTES)
				self.assertEqual(data[at:at + hs.GLYPH_BYTES], want, (t, slot))


class Convert(unittest.TestCase):
	def setUp(self):
		self.m = hs.load_map()
		self.font = letter_font()

	@settings(max_examples=12, deadline=None)
	@given(st.integers(0, 2 ** 32 - 1))
	def test_fitting_records_carry_over(self, seed):
		m = self.m
		rec, rng = random_record(m, seed)
		template = rng.randbytes(m["ps2_size"])
		block = hs.convert(rec, m, template, self.font)
		self.assertEqual(len(block), 0x1A510)
		self.assertEqual(block[:4], b"VER\x05")
		hd, ps2 = hs.read_record(rec, m), hs.read_ps2(block, m)
		for r in m["rows"]:
			if r["hd"] is None or r["ps2"] is None or r["how"] in ("zero", "const"):
				continue
			with self.subTest(row=r["name"]):
				if r["how"].startswith("struct:"):
					for k, (a, b) in enumerate(zip(hd[r["name"]], ps2[r["name"]])):
						for ur in m["structs"]["unit"]["rows"]:
							if ur["how"] != "zero":
								self.assertEqual(a[ur["name"]], b[ur["name"]], (k, ur["name"]))
				else:
					self.assertEqual(hd[r["name"]], ps2[r["name"]])
		for r in m["rows"]:
			if r["ps2"] is None or r["how"] not in ("ps2_only", "zero"):
				continue
			off, w, n = r["ps2"]
			got = block[off:off + w * n]
			with self.subTest(row=r["name"]):
				if r["how"] == "zero" or r.get("fill") in ("zero", "load_sets"):
					self.assertFalse(any(got))
				elif r["fill"] == "template":
					self.assertEqual(got, template[off:off + w * n])
				elif r["fill"] == "glyphs":
					code = row(m, "name_nums")["ps2"][0]
					self.assertEqual(got, hs.name_glyphs(block[code:code + 0xDC], self.font))

	def test_refusals(self):
		m = self.m
		rec, rng = random_record(m, 7)
		base = bytearray(rec)
		self.assertEqual(len(hs.convert(rec, m, bytes(m["ps2_size"]), self.font)), m["ps2_size"], "the clean record converts")
		cases = []
		r = row(m, "boss_press")
		bad = bytearray(base)
		struct.pack_into("<i", bad, r["hd"][0], 40000)
		cases.append(("boss_press too big for s16", bad))
		r = row(m, "GameFileInfo.pad3..end_list")
		bad = bytearray(base)
		bad[r["hd"][0] + 5] = 1
		cases.append(("zero group not zero", bad))
		r = row(m, "cname_code00")
		bad = bytearray(base)
		bad[r["hd"][0]:r["hd"][0] + 2] = "é".encode("utf-16-le")
		cases.append(("a name that is not ASCII", bad))
		for what, b in cases:
			with self.subTest(case=what):
				with self.assertRaises(ValueError):
					hs.convert(bytes(b), m, bytes(m["ps2_size"]), self.font)


class Card(unittest.TestCase):
	def test_card_folder(self):
		with tempfile.TemporaryDirectory() as tmp:
			src = Path(tmp) / "mine"
			src.mkdir()
			(src / "icon.sys").write_bytes(b"PS2D-icon")
			(src / "base.ico").write_bytes(b"ico")
			block = bytes(range(256)) * (0x1A510 // 256) + bytes(0x1A510 % 256)
			out = hs.write_card(block, src, Path(tmp) / "out", 3)
			self.assertEqual(out.name, "BASLUS-20911-dds3-3")
			self.assertEqual((out / "BASLUS-20911-dds3-3").read_bytes(), block)
			self.assertEqual((out / "icon.sys").read_bytes(), b"PS2D-icon")
			self.assertEqual((out / "base.ico").read_bytes(), b"ico")
			with self.assertRaises(ValueError):
				hs.write_card(block, src, Path(tmp) / "out", 3)
			with self.assertRaises(ValueError):
				hs.write_card(block, src, Path(tmp) / "Sega" / "smt3hd" / "1", 1)
			with self.assertRaises(ValueError):
				hs.write_card(block[:-1], src, Path(tmp) / "out2", 1)
			for slot in (-1, 5):   # the game lists slots 0 to 4 (decomp src/smt3/mc/slMain.c:1773)
				with self.assertRaises(ValueError):
					hs.write_card(block, src, Path(tmp) / "out3", slot)
			self.assertFalse((Path(tmp) / "out3").exists(), "nothing written for a refused slot")


def own_files():
	return env_path("HDSAVE_TEST_DECRYPTED"), env_path("HDSAVE_TEST_TEMPLATE"), env_path("HDSAVE_TEST_ISO")


class YourOwnFiles(unittest.TestCase):
	def test_each_save_converts(self):
		dec, tpl, disc = own_files()
		if not (dec and tpl and disc):
			self.skipTest("set HDSAVE_TEST_DECRYPTED, HDSAVE_TEST_TEMPLATE (a BASLUS-20911-dds3-N folder) and HDSAVE_TEST_ISO")
		m = hs.load_map()
		data = dec.read_bytes()
		font = hs.disc_file(disc, hs.FONT_PATH)
		template = (tpl / tpl.name).read_bytes()
		n = 0
		for o in hs.record_offsets(data):
			rec = data[o:o + m["hd_size"]]
			if len(rec) != m["hd_size"] or not hs.record_used(rec, m):
				continue
			n += 1
			block = hs.convert(rec, m, template, font)
			hd, ps2 = hs.read_record(rec, m), hs.read_ps2(block, m)
			self.assertEqual(ps2["unitwork"][0]["level"], hd["unitwork"][0]["level"])
			self.assertEqual(ps2["maka"], hd["maka"])
			self.assertEqual(ps2["encyc_record"], hd["encyc_record"])
		self.assertTrue(n)

	def test_the_command_writes_the_card(self):
		dec, tpl, disc = own_files()
		if not (dec and tpl and disc):
			self.skipTest("set HDSAVE_TEST_DECRYPTED, HDSAVE_TEST_TEMPLATE and HDSAVE_TEST_ISO")
		m = hs.load_map()
		data = dec.read_bytes()
		k = next(k for k, o in enumerate(hs.record_offsets(data)) if hs.record_used(data[o:o + m["hd_size"]], m))
		rec = data[hs.record_offsets(data)[k]:][:m["hd_size"]]
		want = hs.convert(rec, m, (tpl / tpl.name).read_bytes(), hs.disc_file(disc, hs.FONT_PATH))
		with tempfile.TemporaryDirectory() as tmp:
			args = ["convert", str(dec), "--record", str(k), "--template", str(tpl / tpl.name), "--iso", str(disc), "--out", tmp, "--slot", "4"]
			self.assertEqual(hs.main(args), 0)
			card = Path(tmp) / "BASLUS-20911-dds3-4"
			self.assertEqual((card / card.name).read_bytes(), want)
			self.assertEqual((card / "icon.sys").read_bytes(), (tpl / "icon.sys").read_bytes())
			with self.assertRaises(SystemExit):
				hs.main(args)   # the folder exists now: refused

	def test_the_disc_font_draws_the_real_games_letters(self):
		_, tpl, disc = own_files()
		if not (tpl and disc):
			self.skipTest("set HDSAVE_TEST_TEMPLATE and HDSAVE_TEST_ISO")
		m = hs.load_map()
		block = (tpl / tpl.name).read_bytes()
		code_at = row(m, "name_nums")["ps2"][0]
		data_at = row(m, "nameData")["ps2"][0]
		code = block[code_at:code_at + 0xDC]
		mine = hs.name_glyphs(code, hs.disc_file(disc, hs.FONT_PATH))
		for t in range(4):
			for slot in range(code[2 * t] + code[2 * t + 1]):
				at = (t * hs.NAME_SLOTS + slot) * hs.GLYPH_BYTES
				with self.subTest(name=t, slot=slot):
					self.assertEqual(mine[at:at + hs.GLYPH_BYTES], block[data_at + at:data_at + at + hs.GLYPH_BYTES])


if __name__ == "__main__":
	unittest.main()
