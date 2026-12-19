"""The map from the HD Remaster's save record to the PS2 save block (nocturne_save/hdsave_map.json).

The map lists, for every field, where it sits in one HD save record (91,150 bytes) and in the PS2 block (dds3GlobalWork_t, 0x1A510 bytes), how it carries over
("same" bytes, "int" with another width, "text", the unit "struct", "zero" groups, a "const"), or why it has no partner ("hd_only", "ps2_only").

Properties:
  1. the rows cover the HD record and the PS2 block each exactly once (no gap, no overlap), and the unit rows cover one HD unit (270 bytes) and one PS2 unit
     (0xEC) the same way; every row is well formed;
  2. every mapped row cites the decomp; with a checkout of github.com/Megami-Decomps/smt3-decomp (HDSAVE_TEST_DECOMP; skipped otherwise) every cited line
     holds the quoted text, and a cite one line off is caught;
  3. read_record reads back any values written at the map's HD places (hypothesis);
  4. a tiny made-up il2cpp metadata file is read right, and a wrong magic number is refused; with the HD game's global-metadata.dat (HDSAVE_TEST_METADATA;
     skipped otherwise) the game's own type list names the same fields in the same order as the map, and two swapped rows are caught;
  5. a consistent record has no problems; planted record mistakes (a header level that is not the hero's, a skill too big for the PS2, a unit field read 4
     bytes off) are caught; the summary has numbers only, no names;
  6. with your own decrypted save (HDSAVE_TEST_DECRYPTED; skipped otherwise) every save in use fits the PS2;
  7. planted layout mistakes are caught: a PS2 offset moved by 2, a unit field made narrower, a "same" row of unequal sizes, a missing PS2-only row.
"""
import copy
import struct
import unittest

from hypothesis import given, settings, strategies as st

from helpers import clean_record, env_path, hs, row

NUMERIC = ("same", "int", "zero", "hd_only", "const")


class Layout(unittest.TestCase):
	def test_rows_cover_both_sides_once(self):
		self.assertEqual(hs.layout_problems(hs.load_map()), [])

	def test_sizes(self):
		m = hs.load_map()
		self.assertEqual((m["hd_size"], m["ps2_size"]), (91150, 0x1A510))
		u = m["structs"]["unit"]
		self.assertEqual((u["hd_size"], u["ps2_size"]), (270, 0xEC))

	def test_planted_layout_mistakes_are_caught(self):
		m = hs.load_map()
		plants = []
		a = copy.deepcopy(m)
		r = row(a, "maka")
		r["ps2"] = (r["ps2"][0] + 2, r["ps2"][1], r["ps2"][2])
		plants.append(("PS2 offset moved by 2", a))
		b = copy.deepcopy(m)
		r = row(b, "skill", b["structs"]["unit"]["rows"])
		r["hd"] = (r["hd"][0], 2, r["hd"][2])
		plants.append(("unit field narrower", b))
		c = copy.deepcopy(m)
		r = row(c, "item")
		r["ps2"] = (r["ps2"][0], r["ps2"][1], r["ps2"][2] - 1)
		plants.append(("same row of unequal sizes", c))
		d = copy.deepcopy(m)
		d["rows"] = [x for x in d["rows"] if x["name"] != "memHandle"]
		plants.append(("PS2-only row missing", d))
		for what, bad in plants:
			with self.subTest(plant=what):
				self.assertNotEqual(hs.layout_problems(bad), [], what)


class Cites(unittest.TestCase):
	def test_every_mapped_row_cites_the_decomp(self):
		m = hs.load_map()
		for r in m["rows"] + m["structs"]["unit"]["rows"]:
			if r["ps2"] is not None:
				with self.subTest(row=r["name"]):
					self.assertTrue(r.get("cite"), r["name"])

	def test_cites_resolve(self):
		decomp = env_path("HDSAVE_TEST_DECOMP")
		if decomp is None:
			self.skipTest("set HDSAVE_TEST_DECOMP to a checkout of the smt3-decomp to check the cited lines")
		m = hs.load_map()
		self.assertEqual(hs.cite_problems(m, decomp), [])
		bad = copy.deepcopy(m)
		r = row(bad, "maka")
		r["cite"] = [[f, n + 1, t] for f, n, t in r["cite"]]
		self.assertNotEqual(hs.cite_problems(bad, decomp), [], "a cite one line off")


class Reader(unittest.TestCase):
	@settings(max_examples=60, deadline=None)
	@given(st.data())
	def test_values_written_at_the_map_read_back(self, data):
		m = hs.load_map()
		rec = bytearray(m["hd_size"])
		want = {}
		tops = [r for r in m["rows"] if r["hd"] is not None and r["how"] in NUMERIC and r["hd"][1] in (1, 2, 4, 8)]
		units = [r for r in m["structs"]["unit"]["rows"] if r["how"] in NUMERIC and r["hd"][1] in (1, 2, 4, 8)]
		texts = [r for r in m["rows"] if r["how"] == "text"]
		for r in data.draw(st.lists(st.sampled_from(tops), min_size=1, max_size=6, unique_by=lambda r: r["name"])):
			off, w, n = r["hd"]
			i = data.draw(st.integers(0, n - 1))
			v = data.draw(st.integers(-(1 << (8 * w - 1)), (1 << (8 * w - 1)) - 1) if r.get("signed") else st.integers(0, (1 << (8 * w)) - 1))
			rec[off + i * w:off + (i + 1) * w] = v.to_bytes(w, "little", signed=bool(r.get("signed")))
			want[(r["name"], None, i)] = v
		base, size, count = row(m, "unitwork")["hd"]
		k = data.draw(st.integers(0, count - 1))
		r = data.draw(st.sampled_from(units))
		off, w, n = r["hd"]
		i = data.draw(st.integers(0, n - 1))
		v = data.draw(st.integers(0, (1 << (8 * w - 1)) - 1))
		at = base + k * size + off + i * w
		rec[at:at + w] = v.to_bytes(w, "little")
		want[("unitwork", (k, r["name"]), i)] = v
		t = data.draw(st.sampled_from(texts))
		off, w, n = t["hd"]
		slots = n // t.get("strings", 1)
		j = data.draw(st.integers(0, t.get("strings", 1) - 1))
		s = data.draw(st.text(alphabet=st.characters(min_codepoint=0x21, max_codepoint=0x7E), max_size=slots))
		at = off + j * slots * w
		rec[at:at + slots * w] = bytes(slots * w)
		rec[at:at + len(s) * 2] = s.encode("utf-16-le")
		got = hs.read_record(bytes(rec), m)
		for (name, sub, i), v in want.items():
			value = got[name][i] if sub is None else got[name][sub[0]][sub[1]][i]
			self.assertEqual(value, v, (name, sub, i))
		self.assertEqual(got[t["name"]][j], s, t["name"])


def made_up_metadata():
	"""A tiny metadata file: two types (Ab with fields x, y; Cd with field z), in the version 24.2 layout hdsave.metadata_fields reads."""
	strings = b"\0Ab\0Cd\0x\0y\0z\0"
	idx = {s: strings.index(b"\0" + s.encode() + b"\0") + 1 for s in ("Ab", "Cd", "x", "y", "z")}
	head = 8 + 40 * 4
	s_off = head
	f_off = s_off + len(strings)
	fields = b"".join(struct.pack("<IiI", idx[n], 0, 0) for n in ("x", "y", "z"))
	t_off = f_off + len(fields)

	def typedef(name, start, count):
		return struct.pack("<2I6iI8i8H2I", idx[name], 0, 0, 0, -1, -1, -1, -1, 0, start, 0, 0, 0, 0, 0, 0, 0, 0, 0, count, 0, 0, 0, 0, 0, 1, 0)

	types = typedef("Ab", 0, 2) + typedef("Cd", 2, 1)
	pairs = [(0, 0)] * 20
	pairs[2] = (s_off, len(strings))
	pairs[11] = (f_off, len(fields))
	pairs[19] = (t_off, len(types))
	header = struct.pack("<2I", 0xFAB11BAF, 24) + b"".join(struct.pack("<2i", *p) for p in pairs)
	return header + strings + fields + types


class Metadata(unittest.TestCase):
	def test_made_up_metadata(self):
		self.assertEqual(hs.metadata_fields(made_up_metadata(), ["Ab", "Cd"]), {"Ab": ["x", "y"], "Cd": ["z"]})

	def test_wrong_magic_is_refused(self):
		bad = bytearray(made_up_metadata())
		bad[0] ^= 1
		with self.assertRaises(ValueError):
			hs.metadata_fields(bytes(bad), ["Ab"])

	def test_the_hd_games_type_list_matches_the_map(self):
		path = env_path("HDSAVE_TEST_METADATA")
		if path is None:
			self.skipTest("set HDSAVE_TEST_METADATA to the HD game's smt3hd_Data/il2cpp_data/Metadata/global-metadata.dat")
		m = hs.load_map()
		names = hs.metadata_fields(path.read_bytes(), list(hs.METADATA_TYPES.values()))
		self.assertEqual(hs.metadata_problems(m, names), [])
		bad = copy.deepcopy(m)
		i = next(k for k, r in enumerate(bad["rows"]) if r["name"] == "maka")
		bad["rows"][i]["hd_fields"], bad["rows"][i + 1]["hd_fields"] = bad["rows"][i + 1]["hd_fields"], bad["rows"][i]["hd_fields"]
		self.assertNotEqual(hs.metadata_problems(bad, names), [], "two HD rows swapped")


class Records(unittest.TestCase):
	def setUp(self):
		self.m = hs.load_map()

	def test_a_clean_record_has_no_problems(self):
		rec = clean_record(self.m, level=55, macca=777)
		self.assertTrue(hs.record_used(rec, self.m))
		self.assertEqual(hs.record_problems(rec, self.m), [])
		s = hs.summary(rec, self.m)
		self.assertEqual((s["level"], s["macca"], s["demons"]), (55, 777, 0))
		self.assertFalse([k for k, x in s.items() if isinstance(x, (str, bytes))], "the summary must not carry names")

	def test_an_empty_record_is_not_in_use(self):
		rec = bytearray(self.m["hd_size"])
		rec[:4] = hs.MARKER
		self.assertFalse(hs.record_used(bytes(rec), self.m))

	def test_planted_record_mistakes_are_caught(self):
		m, good = self.m, clean_record(self.m)
		rec = bytearray(good)
		rec[row(m, "GameFileInfo.Lv")["hd"][0]] ^= 1
		self.assertNotEqual(hs.record_problems(bytes(rec), m), [], "header level not the hero's")
		rec = bytearray(good)
		base = row(m, "unitwork")["hd"][0]
		urows = m["structs"]["unit"]["rows"]
		struct.pack_into("<I", rec, base + row(m, "skill", urows)["hd"][0], 0x10000)
		struct.pack_into("<I", rec, base + row(m, "skillcnt", urows)["hd"][0], 1)
		self.assertNotEqual(hs.record_problems(bytes(rec), m), [], "skill too big for a PS2 u16")
		rec = bytearray(good)   # the hero with one skill: clean
		struct.pack_into("<I", rec, base + row(m, "skillcnt", urows)["hd"][0], 1)
		struct.pack_into("<I", rec, base + row(m, "skill", urows)["hd"][0], 5)
		self.assertEqual(hs.record_problems(bytes(rec), m), [])
		bad = copy.deepcopy(m)
		r = row(bad, "skillcnt", bad["structs"]["unit"]["rows"])
		r["hd"] = (r["hd"][0] + 4, r["hd"][1], r["hd"][2])
		self.assertNotEqual(hs.record_problems(bytes(rec), bad), [], "unit field read 4 bytes off")


class YourOwnSaves(unittest.TestCase):
	def test_every_save_fits_the_ps2(self):
		path = env_path("HDSAVE_TEST_DECRYPTED")
		if path is None:
			self.skipTest("set HDSAVE_TEST_DECRYPTED to your decrypted SMT3HDDATA.sav")
		m = hs.load_map()
		data = path.read_bytes()
		recs = [data[o:o + m["hd_size"]] for o in hs.record_offsets(data)]
		used = [r for r in recs if len(r) == m["hd_size"] and hs.record_used(r, m)]
		self.assertTrue(used)
		for i, rec in enumerate(used):
			with self.subTest(save=i):
				self.assertEqual(hs.record_problems(rec, m), [])


if __name__ == "__main__":
	unittest.main()
