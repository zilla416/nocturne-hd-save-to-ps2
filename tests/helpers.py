"""Made-up inputs for the tests: nothing here comes from the game. A SaveCrypt.cs-like text with made-up keys, a font and a DDS3.DDT file list in the game's
layout, a tiny ISO 9660 image, a PS2 save folder with placeholder icons, and HD save records (random ones and a consistent one)."""
import base64
import os
import random
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nocturne_save import hdsave as hs  # noqa: E402

KEY = bytes(range(32))
IV = bytes(range(60, 92))   # ASCII, as SaveCrypt.cs's are: key_from_savecrypt passes them through UTF-8 text as SaveCrypt.cs does


def env_path(name):
	"""A path from an environment variable, for the tests that need real files (your own save, disc or the HD game); None when unset or missing."""
	v = os.environ.get(name)
	return Path(v) if v and Path(v).exists() else None


def cs_text(key, iv):
	"""A SaveCrypt.cs-like text with made-up values, split in two halves as the real one is."""
	k, v = base64.b64encode(key).decode(), base64.b64encode(iv).decode()
	return (f'static readonly string sKey = "{k[:22]}";\nstatic readonly string sIV = "{v[:22]}";\nstatic SaveCrypt()\n{{\n'
		f'    sKey += "{k[22:]}";\n    sIV += "{v[22:]}";\n}}\n')


# ---- a made-up font in the game's layout ----

def prefix_tree(values):
	"""Records of 6 bytes (unused u16, child for bit 0, child for bit 1; a leaf has child 0 = 0 and its byte in the low half of child 1); record 0 is the root.
	Returns (records, code) where code[v] is the bit list from the root to v's leaf."""
	values = sorted(set(values)) or [0]
	if len(values) == 1:
		values = values + [(values[0] + 1) & 0xFF]
	recs, code = [], {}

	def build(vals, path):
		i = len(recs)
		recs.append(None)
		if len(vals) == 1:
			recs[i] = (0, 0, vals[0])
			code[vals[0]] = path
			return i
		half = len(vals) // 2
		a = build(vals[:half], path + [0])
		b = build(vals[half:], path + [1])
		recs[i] = (0, a, b)
		return i
	build(values, [])
	return b"".join(struct.pack("<3H", *r) for r in recs), code


def made_up_font(glyphs, extra=False):
	tree, code = prefix_tree([b for g in glyphs for b in g])
	bits, offsets = [], []
	for g in glyphs:
		offsets.append(len(bits))
		for b in g:
			bits += code[b]
	offsets.append(len(bits))
	bits += [0] * (32 - len(bits) % 16)   # the decoder loads the next word after a word's last bit
	words = b"".join(struct.pack("<H", sum(bits[i + k] << k for k in range(16))) for i in range(0, len(bits), 16))
	offs = b"".join(struct.pack("<I", o) for o in offsets)
	res_head = struct.pack("<ii16si", 0x1C, len(tree), b"\0" * 16, len(offs))
	resource = res_head + tree + offs + words
	table_count = 1
	head_size = 0x1C
	header = struct.pack("<I6sB3sHHH2sBBI", head_size, b"\0" * 6, table_count, b"\0" * 3, len(glyphs), 24, 24, b"\0\0", 1 if extra else 0, 0, 0)
	sections = b""
	if extra:
		sections = struct.pack("<i", 5) + b"\1" * 5 + struct.pack("<i", 3) + b"\2" * 3
	trans = b"\0" * (4 * len(glyphs))
	return header + b"\0" * (64 * table_count) + sections + trans + resource


def letter_font():
	"""Glyph i draws letter 0x20 + i: five bytes of i + 1."""
	return made_up_font([bytes([i + 1]) * 5 for i in range(0x5F)])


# ---- a made-up DDS3.DDT file list ----

def build_ddt(tree):
	"""A DDS3.DDT for {name: subtree or (sector, size)}: 12-byte entries (u32 name offset, u32 location, s32 count), the root at entry 0; a folder's
	location is the byte offset of its children's entries and its count minus their number. Children are laid out breadth first."""
	entries = [None]   # entry 0: the root
	names = bytearray(b"\0")
	queue = [(0, tree)]
	while queue:
		parent, children = queue.pop(0)
		first = len(entries)
		items = sorted(children.items())
		entries.extend([None] * len(items))
		loc = (first * 12, -len(items))
		entries[parent] = (entries[parent][0] if entries[parent] else 0, *loc)
		for i, (name, sub) in enumerate(items):
			at = len(names)
			names += name.encode("ascii") + b"\0"
			if isinstance(sub, dict):
				entries[first + i] = (at, 0, 0)
				queue.append((first + i, sub))
			else:
				entries[first + i] = (at, sub[0], sub[1])
	base = 12 * len(entries)
	return b"".join(struct.pack("<IIi", base + n if k else base, loc, cnt) for k, (n, loc, cnt) in enumerate(entries)) + bytes(names)


# ---- a tiny ISO 9660 image ----

SECTOR = 2048


def _dir_record(lba, size, is_dir, name):
	n = len(name)
	rec = bytearray(33 + n + (1 - n % 2))
	rec[0] = len(rec)
	struct.pack_into("<I", rec, 2, lba)
	struct.pack_into(">I", rec, 6, lba)
	struct.pack_into("<I", rec, 10, size)
	struct.pack_into(">I", rec, 14, size)
	rec[25] = 2 if is_dir else 0
	struct.pack_into("<H", rec, 28, 1)
	rec[32] = n
	rec[33:33 + n] = name
	return bytes(rec)


def build_iso(files):
	"""An ISO 9660 image whose root holds files {name: bytes} (names get ";1"). Sector 16 is the primary volume descriptor, 17 the terminator,
	18 the root directory, the files after it."""
	lba = 19
	placed = []
	for name, data in sorted(files.items()):
		placed.append((name, lba, data))
		lba += max(1, -(-len(data) // SECTOR))
	root = _dir_record(18, SECTOR, True, b"\0") + _dir_record(18, SECTOR, True, b"\1")
	for name, at, data in placed:
		root += _dir_record(at, len(data), False, name.encode("ascii") + b";1")
	assert len(root) <= SECTOR
	img = bytearray(lba * SECTOR)
	pvd = bytearray(SECTOR)
	pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
	struct.pack_into("<H", pvd, 128, SECTOR)
	pvd[156:190] = _dir_record(18, SECTOR, True, b"\0")
	img[16 * SECTOR:17 * SECTOR] = pvd
	img[17 * SECTOR:17 * SECTOR + 7] = b"\xffCD001\x01"
	img[18 * SECTOR:18 * SECTOR + len(root)] = root
	for name, at, data in placed:
		img[at * SECTOR:at * SECTOR + len(data)] = data
	return bytes(img)


def disc_with_font(font):
	"""A disc image with DDS3.DDT and DDS3.IMG in its root, the font at font/name_ent.fnt."""
	img = bytes(3 * SECTOR) + font
	ddt = build_ddt({"font": {"name_ent.fnt": (3, len(font))}, "other.bin": (0, 10)})
	return build_iso({"DDS3.DDT": ddt, "DDS3.IMG": img, "SYSTEM.CNF": b"BOOT2 = cdrom0:\\SLUS_209.11;1\r\n"})


# ---- PS2 save folders ----

def make_template(parent, slot=0, block=None, m=None):
	"""A PS2 save folder BASLUS-20911-dds3-<slot> with a block (zeros unless given) and placeholder icon.sys and base.ico."""
	name = f"BASLUS-20911-dds3-{slot}"
	folder = Path(parent) / name
	folder.mkdir(parents=True)
	(folder / name).write_bytes(block if block is not None else bytes(0x1A510))
	(folder / "icon.sys").write_bytes(b"PS2D placeholder icon.sys")
	(folder / "base.ico").write_bytes(b"placeholder icon")
	return folder


# ---- HD save records ----

def row(m, name, rows=None):
	return next(r for r in (rows if rows is not None else m["rows"]) if r["name"] == name)


def fits(r, rng):
	"""A number that fits both its HD box and its PS2 box."""
	w = min(r["hd"][1], r["ps2"][1])
	if r.get("signed"):
		return rng.randint(-(1 << (8 * w - 1)), (1 << (8 * w - 1)) - 1)
	return rng.randint(0, (1 << (8 * w)) - 1)


def put_rows(rec, rows, base, m, rng):
	for r in rows:
		if r["hd"] is None:
			continue
		off, w, n = r["hd"]
		at = base + off
		how = r["how"]
		if how.startswith("struct:"):
			s = m["structs"][how.split(":", 1)[1]]
			for k in range(n):
				put_rows(rec, s["rows"], at + k * w, m, rng)
		elif how == "int":
			for i in range(n):
				rec[at + i * w:at + (i + 1) * w] = fits(r, rng).to_bytes(w, "little", signed=bool(r.get("signed")))
		elif how == "text":
			per = n // r.get("strings", 1)
			slots = min(per, r["ps2"][2] // r.get("strings", 1))
			for j in range(r.get("strings", 1)):
				s = "".join(chr(rng.randint(0x21, 0x7E)) for _ in range(rng.randint(0, slots)))
				rec[at + j * per * 2:at + j * per * 2 + len(s) * 2] = s.encode("utf-16-le")
		elif how in ("same", "hd_only"):
			rec[at:at + w * n] = rng.randbytes(w * n)


def random_record(m, seed):
	"""Random numbers that fit the PS2, random ASCII names, and name lengths that add up to each name."""
	rng = random.Random(seed)
	rec = bytearray(m["hd_size"])
	put_rows(rec, m["rows"], 0, m, rng)
	rec[:len(hs.MARKER)] = hs.MARKER
	names = hs.read_record(bytes(rec), m)["name_code"]
	at = row(m, "name_nums")["hd"][0]
	for t, s in enumerate(names):
		a = rng.randint(0, len(s))
		rec[at + 2 * t], rec[at + 2 * t + 1] = a, len(s) - a
	return bytes(rec), rng


def clean_record(m, level=42, macca=1234):
	"""A record that passes every cross-check: the hero alone (unit 0) at level, the header's level the same, one unit in stock, the Macca, all else zero."""
	rec = bytearray(m["hd_size"])
	rec[:len(hs.MARKER)] = hs.MARKER
	unit = row(m, "unitwork")["hd"][0]
	urows = m["structs"]["unit"]["rows"]
	struct.pack_into("<I", rec, unit + row(m, "flag", urows)["hd"][0], 1)
	struct.pack_into("<H", rec, unit + row(m, "level", urows)["hd"][0], level)
	struct.pack_into("<H", rec, row(m, "GameFileInfo.Lv")["hd"][0], level)
	struct.pack_into("<I", rec, row(m, "stockcnt")["hd"][0], 1)
	struct.pack_into("<I", rec, row(m, "maka")["hd"][0], macca)
	return bytes(rec)


def hd_file(records, head=b"\0\0\0\0"):
	"""A decrypted HD save file: 4 bytes, then the records."""
	return head + b"".join(records)
