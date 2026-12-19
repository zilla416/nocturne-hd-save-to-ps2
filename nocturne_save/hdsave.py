"""Nocturne HD Remaster's PC save to a PS2 save of Shin Megami Tensei III: Nocturne (USA), for PCSX2, a real PS2 or a port that reads PS2 saves.

The PC save (%APPDATA%/Sega/smt3hd/<account>/SMT3HDDATA.sav) is Rijndael with a 256-bit block and a 256-bit key, CBC, PKCS7: the public tool
github.com/zarroboogs/smt3hdpc.saveutil, src/smt3hdpc.saveutil/SaveCrypt.cs. Its key and IV are two base64 halves each in that file; this tool reads them from
your copy of it (--savecrypt), so no key is in this repo. Python's libraries have no 256-bit-block Rijndael, hence the plain one below (checked by FIPS-197's
AES-256 vector and BouncyCastle's 256-bit-block vectors in the tests).
A decrypted file: 4 bytes, then records of the same length (91,150 bytes), each starting "VER\\x07" (SaveCrypt.cs IsEncrypted reads bytes 4 to 8).

The Steam save is only read: an output in the game's own save folder is refused.

Usage:
  python -m nocturne_save.hdsave decrypt <SMT3HDDATA.sav> <out> --savecrypt <SaveCrypt.cs>
  python -m nocturne_save.hdsave encrypt <decrypted file> <out> --savecrypt <SaveCrypt.cs>
  python -m nocturne_save.hdsave records <decrypted file>
  python -m nocturne_save.hdsave show <decrypted file>      (the saves in use, numbers only, and what would not carry over to the PS2)
  python -m nocturne_save.hdsave convert <decrypted file> --record <n> --template <your PS2 save file> --iso <your disc image> --out <folder> --slot <k>
      (a PS2 card folder BASLUS-20911-dds3-<k> made from record n; the name letters drawn with the disc's own font)
"""
import argparse
import base64
import json
import re
import struct
import sys
from pathlib import Path

try:
	from .iso9660 import Iso
except ImportError:   # run as a plain script
	from iso9660 import Iso

HERE = Path(__file__).resolve().parent
BLOCK = 32   # SaveCrypt.cs: new RijndaelEngine(256), a 256-bit block
MARKER = b"VER\x07"   # SaveCrypt.cs IsEncrypted: a decrypted save has it at bytes 4 to 8
HEAD = 4
SHIFTS = {4: (0, 1, 2, 3), 6: (0, 1, 2, 3), 8: (0, 1, 3, 4)}   # Rijndael's row shifts by block words; the 8-word row is checked by BouncyCastle's vectors (tests)
EXTRA_SUBWORD_ABOVE = 6   # FIPS-197 5.2: keys of more than 6 words get an extra SubWord at i mod Nk = 4 (checked by the AES-256 vector)
MIN_PAD = 1   # PKCS7: a padding byte is 1 to the block's length


def _xtime(a):
	a <<= 1
	return (a ^ 0x11B) & 0xFF if a & 0x100 else a


def _gmul(a, b):
	r = 0
	while b:
		if b & 1:
			r ^= a
		a = _xtime(a)
		b >>= 1
	return r


def _sboxes():
	"""FIPS-197 5.1.1: the multiplicative inverse in GF(2^8), then the affine map with 0x63."""
	inv = [0] * 256
	for a in range(1, 256):
		for b in range(1, 256):
			if _gmul(a, b) == 1:
				inv[a] = b
				break
	s = []
	for a in range(256):
		b = inv[a]
		r = b
		for k in range(1, 5):
			r ^= ((b << k) | (b >> (8 - k))) & 0xFF
		s.append(r ^ 0x63)
	i = [0] * 256
	for x, v in enumerate(s):
		i[v] = x
	return s, i


SBOX, INV_SBOX = _sboxes()
M2, M3, M9, M11, M13, M14 = ([_gmul(x, m) for x in range(256)] for m in (2, 3, 9, 11, 13, 14))


class Rijndael:
	"""One key, one block size (16, 24 or 32 bytes); keys of 16 to 32 bytes in steps of 4."""

	def __init__(self, key, block=BLOCK):
		if block not in (16, 24, 32) or len(key) not in (16, 20, 24, 28, 32):
			raise ValueError(f"Rijndael: block {block} bytes, key {len(key)} bytes")
		nb, nk = block // 4, len(key) // 4
		self.nb, self.nr = nb, max(nb, nk) + 6
		w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
		rcon = 1
		for i in range(nk, nb * (self.nr + 1)):
			t = list(w[i - 1])
			if i % nk == 0:
				t = [SBOX[b] for b in t[1:] + t[:1]]
				t[0] ^= rcon
				rcon = _xtime(rcon)
			elif nk > EXTRA_SUBWORD_ABOVE and i % nk == 4:
				t = [SBOX[b] for b in t]
			w.append([a ^ b for a, b in zip(w[i - nk], t)])
		self.rk = [[w[r * nb + c] for c in range(nb)] for r in range(self.nr + 1)]

	def _add(self, s, rnd):
		for c in range(self.nb):
			k = self.rk[rnd][c]
			for r in range(4):
				s[r][c] ^= k[r]

	def encrypt_block(self, blk):
		nb, sh = self.nb, SHIFTS[self.nb]
		s = [[blk[r + 4 * c] for c in range(nb)] for r in range(4)]
		self._add(s, 0)
		for rnd in range(1, self.nr + 1):
			s = [[SBOX[b] for b in row] for row in s]
			s = [s[r][sh[r]:] + s[r][:sh[r]] for r in range(4)]
			if rnd != self.nr:
				for c in range(nb):
					a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
					s[0][c] = M2[a0] ^ M3[a1] ^ a2 ^ a3
					s[1][c] = a0 ^ M2[a1] ^ M3[a2] ^ a3
					s[2][c] = a0 ^ a1 ^ M2[a2] ^ M3[a3]
					s[3][c] = M3[a0] ^ a1 ^ a2 ^ M2[a3]
			self._add(s, rnd)
		return bytes(s[r][c] for c in range(nb) for r in range(4))

	def decrypt_block(self, blk):
		nb, sh = self.nb, SHIFTS[self.nb]
		s = [[blk[r + 4 * c] for c in range(nb)] for r in range(4)]
		self._add(s, self.nr)
		for rnd in range(self.nr - 1, -1, -1):
			s = [s[r][nb - sh[r]:] + s[r][:nb - sh[r]] for r in range(4)]
			s = [[INV_SBOX[b] for b in row] for row in s]
			self._add(s, rnd)
			if rnd:
				for c in range(nb):
					a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
					s[0][c] = M14[a0] ^ M11[a1] ^ M13[a2] ^ M9[a3]
					s[1][c] = M9[a0] ^ M14[a1] ^ M11[a2] ^ M13[a3]
					s[2][c] = M13[a0] ^ M9[a1] ^ M14[a2] ^ M11[a3]
					s[3][c] = M11[a0] ^ M13[a1] ^ M9[a2] ^ M14[a3]
		return bytes(s[r][c] for c in range(nb) for r in range(4))


def _iv(iv):
	if len(iv) < BLOCK:
		raise ValueError(f"the IV has {len(iv)} bytes, a block is {BLOCK}")
	return bytes(iv[:BLOCK])   # SaveCrypt.cs: ParametersWithIV(key, iv, 0, 32)


def cbc_encrypt_raw(key, iv, data):
	"""CBC over whole blocks, no padding."""
	if len(data) % BLOCK:
		raise ValueError(f"{len(data)} bytes are not whole {BLOCK}-byte blocks")
	r, prev, out = Rijndael(key), _iv(iv), bytearray()
	for i in range(0, len(data), BLOCK):
		prev = r.encrypt_block(bytes(a ^ b for a, b in zip(data[i:i + BLOCK], prev)))
		out += prev
	return bytes(out)


def cbc_encrypt(key, iv, data):
	pad = BLOCK - len(data) % BLOCK
	return cbc_encrypt_raw(key, iv, bytes(data) + bytes([pad]) * pad)


PROGRESS_EVERY = 1024   # blocks between progress reports


def cbc_decrypt(key, iv, data, progress=None):
	"""progress(done, total) is called with block counts now and then, and once at the end."""
	if not data or len(data) % BLOCK:
		raise ValueError(f"{len(data)} bytes are not whole {BLOCK}-byte blocks")
	r, prev, out = Rijndael(key), _iv(iv), bytearray()
	total = len(data) // BLOCK
	for k, i in enumerate(range(0, len(data), BLOCK)):
		c = bytes(data[i:i + BLOCK])
		out += bytes(a ^ b for a, b in zip(r.decrypt_block(c), prev))
		prev = c
		if progress and (k + 1) % PROGRESS_EVERY == 0 and k + 1 < total:
			progress(k + 1, total)
	if progress:
		progress(total, total)
	pad = out[-1]
	if pad < MIN_PAD or pad > BLOCK or out[len(out) - pad:] != bytes([pad]) * pad:
		raise ValueError("no PKCS7 padding at the end: a wrong key, or not an SMT3HD PC save")
	return bytes(out[:len(out) - pad])


def key_from_savecrypt(text):
	"""The key and IV of SaveCrypt.cs: each a base64 string set once and appended to once, decoded, then (as SaveCrypt.cs does) taken as UTF-8 text and its bytes."""
	def joined(name):
		a = re.search(r"\b" + name + r'\s*=\s*"([A-Za-z0-9+/=_-]*)"', text)
		b = re.search(r"\b" + name + r'\s*\+=\s*"([A-Za-z0-9+/=_-]*)"', text)
		if not a or not b:
			raise ValueError(f"no {name} in the SaveCrypt.cs text")
		return base64.b64decode(a.group(1) + b.group(1)).decode("utf-8", errors="replace").encode("utf-8")
	key, iv = joined("sKey"), joined("sIV")
	if len(key) != 32:
		raise ValueError(f"the key has {len(key)} bytes, not 32")
	return key, _iv(iv)


def record_offsets(data):
	"""Where the records of a decrypted save start: the first at byte 4, then one every stride bytes while each starts with the marker."""
	if data[HEAD:HEAD + len(MARKER)] != MARKER:
		raise ValueError("no VER marker at byte 4: not a decrypted SMT3HD PC save")
	nxt = data.find(MARKER, HEAD + len(MARKER))
	if nxt < 0:
		return [HEAD]
	stride, out, o = nxt - HEAD, [], HEAD
	while o + stride <= len(data) and data[o:o + len(MARKER)] == MARKER:
		out.append(o)
		o += stride
	return out


def check_out(path):
	"""Refuses an output in the HD game's own save folder: the Steam save is only read."""
	p = Path(path).resolve()
	low = [part.lower() for part in p.parts]
	if any(low[i] == "sega" and low[i + 1] == "smt3hd" for i in range(len(low) - 1)):
		raise ValueError(f"{p} is in the game's own save folder: the Steam save is never written")
	return p


# The map from an HD record to the PS2 block (tests: tests/test_map.py).
MAP = HERE / "hdsave_map.json"
HOWS = {"same", "int", "text", "zero", "const", "hd_only", "ps2_only", "struct:unit"}
FILLS = {"template", "zero", "load_sets", "glyphs"}
# The HD game's own types for each part of the map ("" = the record, "unit" = structs.unit): names from its global-metadata.dat.
METADATA_TYPES = {"": "dds3GlobalWork_tag", "GameFileInfo": "GameFileInfo_tag", "Moon": "evtMoon_tag", "fldSave": "fldSave_tag", "unit": "datUnitWork_tag"}
METADATA_MAGIC = 0xFAB11BAF   # Il2CppDumper v6.7.46 Il2Cpp/Metadata.cs: the sanity word of a global-metadata.dat
# Version 24.2 records (Il2CppDumper v6.7.46 Il2Cpp/MetadataClass.cs, members kept for 24.2): Il2CppTypeDefinition is 92 bytes (fieldStart at word 9,
# field_count the third u16), Il2CppFieldDefinition 12 (nameIndex, typeIndex, token). The header's table pairs follow sanity and version, in that file's order.
TYPEDEF = struct.Struct("<2I6iI8i8H2I")
FIELDDEF = struct.Struct("<IiI")
HEADER_PAIRS = {"string": 2, "fields": 11, "typeDefinitions": 19}
TICKS_PER_SECOND = 30   # the PS2 shows play time as hours of 108000 ticks (decomp src/smt3/mc/slMain.c:2540); the HD rate is not checked
# The compendium (encyc_record, the PS2's mselSaveData_t): s32 count and 12 spare bytes, then records of fclencyceelem_t (decomp include/facility.h:198-225),
# 176 bytes each: its fields add up to 176, and 16 + 184 * 176 fills 0x11E80..0x19D10 (include/newdata.h:205-217).
ENCYC_HEAD = 16
ENCYC_RECORD = 176


def _triple(x):
	return None if x is None else (int(x[0], 0) if isinstance(x[0], str) else int(x[0]), int(x[1]), int(x[2]))


def load_map(path=None):
	"""The map, with every [offset, width, count] as a tuple of ints."""
	m = json.loads(Path(path or MAP).read_text(encoding="utf-8"))
	for rows in [m["rows"]] + [s["rows"] for s in m["structs"].values()]:
		for r in rows:
			r["hd"], r["ps2"] = _triple(r.get("hd")), _triple(r.get("ps2"))
	return m


def expand_fields(names):
	"""'boss_press00..39' becomes boss_press00 to boss_press39; other names stay."""
	out = []
	for n in names:
		mm = re.fullmatch(r"(.*?)(\d+)\.\.(\d+)", n)
		if mm:
			w = len(mm.group(2))
			out += [f"{mm.group(1)}{i:0{w}d}" for i in range(int(mm.group(2)), int(mm.group(3)) + 1)]
		else:
			out.append(n)
	return out


def _size(t):
	return t[1] * t[2]


def _row_problems(r, m):
	name, how, hd, ps2 = r["name"], r["how"], r["hd"], r["ps2"]
	if how not in HOWS:
		return [f"{name}: unknown how {how!r}"]
	if how == "ps2_only":
		return [] if hd is None and ps2 is not None and r.get("fill") in FILLS else [f"{name}: a ps2_only row needs only a PS2 side and a known fill"]
	if how == "hd_only":
		return [] if hd is not None and ps2 is None else [f"{name}: an hd_only row needs only an HD side"]
	if hd is None or ps2 is None:
		return [f"{name}: needs both sides"]
	p = []
	if how == "same" and _size(hd) != _size(ps2):
		p.append(f"{name}: same, but {_size(hd)} HD bytes against {_size(ps2)} PS2 bytes")
	if how == "int" and (hd[2] != ps2[2] or hd[1] not in (1, 2, 4, 8) or ps2[1] not in (1, 2, 4, 8)):
		p.append(f"{name}: int needs equal counts of 1, 2, 4 or 8-byte values")
	if how == "text" and (hd[1] != 2 or ps2[1] != 2 or hd[2] % r.get("strings", 1) or ps2[2] % r.get("strings", 1)):
		p.append(f"{name}: text needs 2-byte characters split evenly into its strings")
	if how == "const" and "value" not in r:
		p.append(f"{name}: const needs a value")
	if how.startswith("struct:"):
		s = m["structs"].get(how.split(":", 1)[1])
		if s is None or hd[2] != ps2[2] or hd[1] != s["hd_size"] or ps2[1] != s["ps2_size"]:
			p.append(f"{name}: struct elements must be the struct's sizes, in equal counts")
	return p


def _coverage(rows, side, size, what):
	spans = sorted((r[side][0], r[side][0] + _size(r[side]), r["name"]) for r in rows if r[side] is not None)
	p, at = [], 0
	for a, b, n in spans:
		if a > at:
			p.append(f"{what} {side}: nothing covers {at:#x}..{a:#x} (before {n})")
		elif a < at:
			p.append(f"{what} {side}: {n} at {a:#x} overlaps the row before (it ends at {at:#x})")
		at = max(at, b)
	if at != size:
		p.append(f"{what} {side}: the rows end at {at:#x}, not {size:#x}")
	return p


def layout_problems(m):
	"""Every row well formed, and the rows cover the HD record and the PS2 block (and each struct on both sides) exactly once."""
	p = []
	parts = [("record", m["rows"], m["hd_size"], m["ps2_size"])] + [(k, s["rows"], s["hd_size"], s["ps2_size"]) for k, s in m["structs"].items()]
	for what, rows, hd_size, ps2_size in parts:
		names = [r["name"] for r in rows]
		p += [f"{what}: row name {n} twice" for n in sorted(set(n for n in names if names.count(n) > 1))]
		for r in rows:
			p += _row_problems(r, m)
		p += _coverage(rows, "hd", hd_size, what) + _coverage(rows, "ps2", ps2_size, what)
	return p


def _all_rows(m):
	return m["rows"] + [r for s in m["structs"].values() for r in s["rows"]]


def cite_problems(m, decomp):
	"""Each cite [decomp/<file>, line, text] names a file of a checkout of the public smt3-decomp (at decomp) whose line holds the text."""
	p = []
	for r in _all_rows(m):
		for f, n, text in r.get("cite", []):
			path = Path(decomp) / (f[len("decomp/"):] if f.startswith("decomp/") else f)
			if not path.is_file():
				p.append(f"{r['name']}: {f} does not exist")
				continue
			lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
			if not 1 <= n <= len(lines) or text not in lines[n - 1]:
				p.append(f"{r['name']}: {f}:{n} does not hold {text!r}")
	return p


def _text(b, strings):
	per, out = len(b) // strings, []
	for k in range(strings):
		chars = []
		for i in range(k * per, (k + 1) * per, 2):
			c = b[i] | b[i + 1] << 8
			if c == 0:
				break
			chars.append(chr(c))
		out.append("".join(chars))
	return out


def _read_rows(rec, rows, base, m):
	out = {}
	for r in rows:
		if r["hd"] is None:
			continue
		off, w, n = r["hd"]
		b = rec[base + off:base + off + w * n]
		if r["how"].startswith("struct:"):
			s = m["structs"][r["how"].split(":", 1)[1]]
			out[r["name"]] = [_read_rows(rec, s["rows"], base + off + k * w, m) for k in range(n)]
		elif r["how"] == "text":
			out[r["name"]] = _text(b, r.get("strings", 1))
		elif w in (1, 2, 4, 8):
			out[r["name"]] = [int.from_bytes(b[i:i + w], "little", signed=bool(r.get("signed"))) for i in range(0, len(b), w)]
		else:
			out[r["name"]] = bytes(b)
	return out


def read_record(rec, m):
	"""The HD side of every row: a list of numbers, a list of strings (text), raw bytes (wide elements) or a list of per-unit dicts (struct)."""
	if len(rec) != m["hd_size"]:
		raise ValueError(f"a record has {m['hd_size']} bytes, not {len(rec)}")
	return _read_rows(rec, m["rows"], 0, m)


def record_used(rec, m):
	"""A save slot in use has a hero (unit 0's flag is set)."""
	return read_record(rec, m)["unitwork"][0]["flag"][0] != 0


def _fit(name, r, vals):
	w = r["ps2"][1]
	lo, hi = (-(1 << (8 * w - 1)), (1 << (8 * w - 1)) - 1) if r.get("signed") else (0, (1 << (8 * w)) - 1)
	bad = [x for x in vals if not lo <= x <= hi]
	return [f"{name}: {len(bad)} value(s) do not fit {w} PS2 byte(s), the first {bad[0]}"] if bad else []


def record_problems(rec, m):
	"""What would not carry over cleanly from this HD record, and cross-checks that fail (the map read at a wrong place). Texts are never printed."""
	v, p = read_record(rec, m), []
	unit_rows = m["structs"]["unit"]["rows"]
	for r in m["rows"]:
		if r["hd"] is None:
			continue
		val, how = v[r["name"]], r["how"]
		if how == "int":
			p += _fit(r["name"], r, val)
		elif how == "zero" and any(val):
			p.append(f"{r['name']}: not zero")
		elif how == "const" and "hd_expect" in r and val != [r["hd_expect"]]:
			p.append(f"{r['name']}: {val} where the HD writes {r['hd_expect']}")
		elif how == "text":
			slots = r["ps2"][2] // r.get("strings", 1)
			p += [f"{r['name']}: text {k} is not plain ASCII or longer than {slots}" for k, s in enumerate(val) if len(s) > slots or any(not 0x20 <= ord(c) < 0x7F for c in s)]
		elif how.startswith("struct:"):
			for k, u in enumerate(val):
				for ur in unit_rows:
					if ur["how"] == "int":
						p += _fit(f"unit {k} {ur['name']}", ur, u[ur["name"]])
					elif ur["how"] == "zero" and any(u[ur["name"]]):
						p.append(f"unit {k} {ur['name']}: not zero")

	def g(n):
		return v[n][0]

	units = v["unitwork"]
	used = [(k, u) for k, u in enumerate(units) if u["flag"][0]]
	if not units[0]["flag"][0]:
		p.append("no hero in unit 0")
	elif g("GameFileInfo.Lv") != units[0]["level"][0]:
		p.append("the header's level is not the hero's")
	if (g("GameFileInfo.TmnlMode"), g("GameFileInfo.TmnlId")) != (g("fldSave.tmnltype"), g("fldSave.tmnlid")):
		p.append("the header's terminal is not fldSave's")
	if not 0 <= g("playtime") - g("GameFileInfo.PlayTime") <= 60:
		p.append("the header's play time is not just below playtime")
	cname = v["GameFileInfo.cname_code"][0]
	if cname != v["cname_code00"][0] or len(cname) != g("GameFileInfo.cname_nums") or g("cname_nums0") != g("GameFileInfo.cname_nums"):
		p.append("the header's short name or its length differs from cname_code00 or cname_nums")
	nums = v["name_nums"]
	p += [f"name {t}: its length is not name_nums' sum" for t, s in enumerate(v["name_code"]) if len(s) != nums[2 * t] + nums[2 * t + 1]]
	hearts, hc, eq = v["hearts"], g("heartscnt"), g("heartsequip")
	if not all(hearts[:hc]) or any(hearts[hc:]):
		p.append("hearts does not hold exactly heartscnt Magatama")
	if eq and eq not in hearts[:hc]:
		p.append("the worn Magatama is not in hearts")
	sk, skc = v["hearts_sk"], v["heartsskcnt"]
	p += [f"Magatama {h}: heartsskcnt says {skc[h] & 0x7F} skills, hearts_sk has {sum(1 for x in sk[h * 12:(h + 1) * 12] if x)}"
		for h in range(32) if skc[h] & 0x7F != sum(1 for x in sk[h * 12:(h + 1) * 12] if x)]
	for k, u in used:
		n, skills = u["skillcnt"][0], u["skill"]
		if u["hp"][0] > u["maxhp"][0] or u["mp"][0] > u["maxmp"][0] or not 1 <= u["level"][0] <= 255:
			p.append(f"unit {k}: HP, MP or level out of range")
		if n > len(skills) or not all(skills[:n]) or any(skills[n:]):
			p.append(f"unit {k}: skillcnt {n} is not its count of skills at the front")
	if g("stockcnt") != len(used):
		p.append(f"stockcnt {g('stockcnt')} is not the {len(used)} units in use")
	enc = bytes(v["encyc_record"])
	num, size = int.from_bytes(enc[:4], "little"), ENCYC_RECORD
	ids = [int.from_bytes(enc[ENCYC_HEAD + i * size:ENCYC_HEAD + 2 + i * size], "little") for i in range((len(enc) - ENCYC_HEAD) // size)]
	if num > len(ids) or not all(ids[:num]) or any(enc[ENCYC_HEAD + num * size:]):
		p.append("the compendium's count is not its records in use")
	return p


def summary(rec, m):
	"""Numbers only (no names) for choosing a save: level, play time, Macca, demons, Magatama, compendium entries."""
	v = read_record(rec, m)
	ticks = v["playtime"][0]
	return {"level": v["unitwork"][0]["level"][0], "play_ticks": ticks, "play_hours_at_30": round(ticks / TICKS_PER_SECOND / 3600, 1), "macca": v["maka"][0],
		"demons": sum(1 for u in v["unitwork"][1:] if u["flag"][0]), "magatama": v["heartscnt"][0], "compendium": int.from_bytes(bytes(v["encyc_record"][:4]), "little")}


def metadata_fields(blob, names):
	"""Field names, in declaration order, of the named types in an il2cpp global-metadata.dat of version 24 (24.2 records, above)."""
	magic, version = struct.unpack_from("<2I", blob, 0)
	if magic != METADATA_MAGIC or version != 24:
		raise ValueError(f"not a version-24 il2cpp metadata file (sanity {magic:#x}, version {version})")
	h = struct.unpack_from("<40i", blob, 8)
	s_off = h[2 * HEADER_PAIRS["string"]]
	f_off, f_size = h[2 * HEADER_PAIRS["fields"]], h[2 * HEADER_PAIRS["fields"] + 1]
	t_off, t_size = h[2 * HEADER_PAIRS["typeDefinitions"]], h[2 * HEADER_PAIRS["typeDefinitions"] + 1]
	if t_size % TYPEDEF.size or f_size % FIELDDEF.size:
		raise ValueError("the table sizes do not fit version 24.2 records")

	def string(i):
		o = s_off + i
		return blob[o:blob.index(b"\0", o)].decode("utf-8", "replace")

	want, out = set(names), {}
	for k in range(t_size // TYPEDEF.size):
		t = TYPEDEF.unpack_from(blob, t_off + k * TYPEDEF.size)
		name = string(t[0])
		if name not in want:
			continue
		if name in out:
			raise ValueError(f"two types are named {name}")
		start, count = t[9], t[19]
		if start < 0 or (start + count) * FIELDDEF.size > f_size:
			raise ValueError(f"{name}'s fields lie outside the field table")
		out[name] = [string(FIELDDEF.unpack_from(blob, f_off + (start + j) * FIELDDEF.size)[0]) for j in range(count)]
	return out


def metadata_problems(m, names):
	"""The map's HD field names, in order, against the HD game's own type list (names from metadata_fields)."""
	def dedupe(seq):
		out = []
		for x in seq:
			if not out or out[-1] != x:
				out.append(x)
		return out

	top, sub = [], {}
	for r in m["rows"]:
		for f in expand_fields(r["hd_fields"]):
			head, _, rest = f.partition(".")
			top.append(head)
			if rest:
				sub.setdefault(head, []).append(rest)
	got = {"": dedupe(top), "unit": dedupe(f for r in m["structs"]["unit"]["rows"] for f in expand_fields(r["hd_fields"]))}
	got.update({k: dedupe(x) for k, x in sub.items()})
	p = []
	for key, typ in METADATA_TYPES.items():
		want, have = names.get(typ), got.get(key, [])
		if want is None:
			p.append(f"{typ}: not in the metadata")
		elif have != want:
			i = next((i for i, (a, b) in enumerate(zip(have, want)) if a != b), min(len(have), len(want)))
			p.append(f"{typ}: the map has {have[i:i + 3]} at field {i}, the game {want[i:i + 3]} ({len(have)} against {len(want)} fields)")
	return p


# The PS2 save (tests: tests/test_convert.py).
PS2_BLOCK = 0x1A510   # dds3GlobalWork_t (decomp include/newdata.h:219 SIZE_CHECK)
NAME_CODE_BYTES = 0xDC   # nameCode: name lengths, names and the short name (include/newdata.h:191)
FONT_PATH = "font/name_ent.fnt"   # the name entry's font, style 4, in the disc's DDS3.DDT (src/smt3/nme/Nme_Init.c:526 nmeFontPath, :52 frLoadFontData(4, ...))
GLYPH_BYTES = 0x120   # one letter picture, u32 packedRows[24][3] (Nme_Init.c:321), the decoder's clone buffer (src/smt3/interface/frFont.c:218)
NAME_SLOTS = 16   # letter pictures a name (Nme_Init.c:324 nmeNameGlyphImages_t[16]); 4 names of 16 fill nameData's 0x4800 bytes
NAMES = 4
FIRST_LETTER = 0x20   # a letter below 0x80 is font entry letter - 0x20 (Nme_Init.c:363-365)
SAVE_DIR = "BASLUS-{:05d}-dds3-{}"   # src/smt3/mc/slMain.c:2375 slSaveDirFmt "BASLUS-%05d-dds3-%d", filled with 0x51AF (slMain.c:577)
SAVE_DIR_ID = 0x51AF
SAVE_SLOTS = 5   # the save list walks slots 0 to 4 (slMain.c:1770-1773 slChooseData_getCardInfoNext stops at index 5)
SECTOR = 2048
FONT_TABLE_SHIFT = 6   # frFont.c:134 FR_FONT_TABLE_ENTRY_SHIFT: the header's table entries are 64 bytes
FONT_HEADER = struct.Struct("<I6sB3sHHH2sBBI")   # frFontHeader_t: tableOffset, tableCount at 0xA, widthCount at 0xE, hasExtra at 0x16 (include/frFontSystemStorage.h:15-27)


def ddt_lookup(ddt, path):
	"""(location, count) of path in a DDS3.DDT image, or None. 12-byte entries (u32 name offset, u32 location, s32 count): a folder's count is minus its
	number of children and its location the byte offset of their array; a file's location is its sector in DDS3.IMG and its count its size; the root is
	entry 0."""
	n, at = len(ddt), 0
	for part in [p for p in path.split("/") if p]:
		if at + 12 > n:
			return None
		children, cnt = struct.unpack_from("<Ii", ddt, at + 4)
		if cnt >= 0:
			return None
		want, found = part.encode("ascii"), None
		for i in range(-cnt):
			e = children + 12 * i
			if e + 12 > n:
				return None
			name = struct.unpack_from("<I", ddt, e)[0]
			end = ddt.find(b"\0", name) if name < n else -1
			if end < 0:
				return None
			if ddt[name:end] == want:
				found = e
				break
		if found is None:
			return None
		at = found
	return None if at == 0 else struct.unpack_from("<Ii", ddt, at + 4)


def disc_file(iso_path, path):
	"""One file of the game's archive (DDS3.DDT and DDS3.IMG in the disc image's root), read only. Only the name font is read, to draw the name letters
	into the converted save; nothing of the disc is written anywhere else."""
	with Iso(Path(iso_path)) as iso:
		root = {name.upper(): (lba, size) for lba, size, is_dir, name in iso.root_files()}
		if "DDS3.DDT" not in root or "DDS3.IMG" not in root:
			raise ValueError("no DDS3.DDT and DDS3.IMG in the disc image's root")
		hit = ddt_lookup(iso.read(root["DDS3.DDT"][0] * SECTOR, root["DDS3.DDT"][1]), path)
		if hit is None or hit[1] <= 0:
			raise ValueError(f"{path} is not a file of the disc's archive")
		loc, size = hit
		if (loc * SECTOR) + size > root["DDS3.IMG"][1]:
			raise ValueError(f"{path} lies past the end of DDS3.IMG")
		return iso.read((root["DDS3.IMG"][0] + loc) * SECTOR, size)


def _font_parts(font):
	"""(entry count, tree, bit offsets, words) of a font file: the header, its table, two sized sections when hasExtra, the trans words, then a resource
	whose words 0, 1 and 6 lead to the prefix tree, the bit offsets and the 16-bit words (frFont.c:643-690 frAddFontStyle, frWrap.c:385-394)."""
	h = FONT_HEADER.unpack_from(font, 0)
	table_off, table_count, width_count, has_extra = h[0], h[2], h[4], h[8]
	at = table_off + (table_count << FONT_TABLE_SHIFT)
	if has_extra:
		for _ in range(2):
			at += 4 + struct.unpack_from("<i", font, at)[0]
	at += 4 * width_count
	first, second = struct.unpack_from("<ii", font, at)
	third = struct.unpack_from("<i", font, at + 0x18)[0]
	tree = at + first
	return width_count, tree, tree + second, tree + second + third


def font_glyph(font, index):
	"""Font entry index decoded as the game does (frWrap.c:403-441 frDecodeFontRow): its bits run from offsets[index] to offsets[index + 1], read low bit
	first from 16-bit words; each bit picks a child of 6-byte tree records (record 0 is the root); a record whose first child is 0 is a leaf whose byte
	is the low half of its second child. Padded with zeros to GLYPH_BYTES; more is refused (the game's buffer holds GLYPH_BYTES)."""
	count, tree, offsets, words = _font_parts(font)
	if not 0 <= index < count:
		raise ValueError(f"font entry {index} of {count}")
	start, end = struct.unpack_from("<II", font, offsets + 4 * index)
	if end < start:
		raise ValueError(f"font entry {index}: its bits end before they start")
	out, w = bytearray(), start >> 4
	state = (struct.unpack_from("<H", font, words + 2 * w)[0] | 0x10000) >> (start & 15)
	root = node = tree + 2
	for _ in range(end - start):
		if state == 1:   # the game loads the next word right after a word's last bit; loading it when the next bit is needed gives the same bytes
			w += 1
			state = struct.unpack_from("<H", font, words + 2 * w)[0] | 0x10000
		node = tree + 6 * struct.unpack_from("<H", font, node + 2 * (state & 1))[0] + 2
		if struct.unpack_from("<H", font, node)[0] == 0:
			out.append(font[node + 2])
			if len(out) > GLYPH_BYTES:
				raise ValueError(f"font entry {index} is longer than {GLYPH_BYTES} bytes")
			node = root
		state >>= 1
	return bytes(out).ljust(GLYPH_BYTES, b"\0")


def name_glyphs(code, font):
	"""nameData from nameCode: for each of the 4 names, the pictures of its letters in slots 0 on (surname then given name, as nmeBuildNameFont:
	Nme_Init.c:333-376), zeros after. Plain ASCII letters only."""
	out = bytearray(NAMES * NAME_SLOTS * GLYPH_BYTES)
	for t in range(NAMES):
		count = code[2 * t] + code[2 * t + 1]
		if count > NAME_SLOTS:
			raise ValueError(f"name {t} has {count} letters, more than {NAME_SLOTS}")
		for i in range(count):
			c = struct.unpack_from(">H", code, 8 + t * 0x20 + 2 * i)[0]
			if not FIRST_LETTER <= c < 0x7F:
				raise ValueError(f"name {t}: letter code {c:#x} is not plain ASCII")
			at = (t * NAME_SLOTS + i) * GLYPH_BYTES
			out[at:at + GLYPH_BYTES] = font_glyph(font, c - FIRST_LETTER)
	return bytes(out)


def _codes(b, strings):
	per, out = len(b) // strings, []
	for k in range(strings):
		chars = []
		for i in range(k * per, (k + 1) * per, 2):
			c = b[i] << 8 | b[i + 1]
			if c == 0:
				break
			chars.append(chr(c))
		out.append("".join(chars))
	return out


def _read_ps2_rows(block, rows, base, m):
	out = {}
	for r in rows:
		if r["ps2"] is None:
			continue
		off, w, n = r["ps2"]
		b = block[base + off:base + off + w * n]
		if r["how"].startswith("struct:"):
			s = m["structs"][r["how"].split(":", 1)[1]]
			out[r["name"]] = [_read_ps2_rows(block, s["rows"], base + off + k * w, m) for k in range(n)]
		elif r["how"] == "text":
			out[r["name"]] = _codes(b, r.get("strings", 1))
		elif w in (1, 2, 4, 8):
			out[r["name"]] = [int.from_bytes(b[i:i + w], "little", signed=bool(r.get("signed"))) for i in range(0, len(b), w)]
		else:
			out[r["name"]] = bytes(b)
	return out


def read_ps2(block, m):
	"""The PS2 side of every row, read like read_record (texts are big-endian letter codes)."""
	if len(block) != m["ps2_size"]:
		raise ValueError(f"a PS2 block has {m['ps2_size']} bytes, not {len(block)}")
	return _read_ps2_rows(block, m["rows"], 0, m)


def _convert_rows(rec, out, rows, hd_base, ps2_base, m):
	for r in rows:
		name, how, hd, ps2 = r["name"], r["how"], r["hd"], r["ps2"]
		if how == "hd_only":
			continue
		if how == "ps2_only":
			if r["fill"] in ("zero", "load_sets"):
				out[ps2_base + ps2[0]:ps2_base + ps2[0] + _size(ps2)] = bytes(_size(ps2))
			continue   # template: the template's bytes stay; glyphs: drawn once the names are in
		(ho, hw, hn), (po, pw, pn) = hd, ps2
		src, dst = rec[hd_base + ho:hd_base + ho + hw * hn], ps2_base + po
		if how == "same":
			out[dst:dst + len(src)] = src
		elif how == "zero":
			if any(src):
				raise ValueError(f"{name}: not zero, and where its bytes go is not known")
			out[dst:dst + pw * pn] = bytes(pw * pn)
		elif how == "const":
			out[dst:dst + pw * pn] = int(r["value"]).to_bytes(pw * pn, "little")
		elif how == "int":
			signed = bool(r.get("signed"))
			for i in range(hn):
				v = int.from_bytes(src[i * hw:(i + 1) * hw], "little", signed=signed)
				try:
					out[dst + i * pw:dst + (i + 1) * pw] = v.to_bytes(pw, "little", signed=signed)
				except OverflowError:
					raise ValueError(f"{name}: {v} does not fit {pw} PS2 byte(s)") from None
		elif how == "text":
			k = r.get("strings", 1)
			per = pn // k
			for j, s in enumerate(_text(src, k)):
				if len(s) > per or any(not FIRST_LETTER <= ord(c) < 0x7F for c in s):
					raise ValueError(f"{name}: text {j} is not plain ASCII or longer than {per}")
				cell = bytearray(2 * per)
				for i, c in enumerate(s):
					struct.pack_into(">H", cell, 2 * i, ord(c))
				out[dst + 2 * j * per:dst + 2 * (j + 1) * per] = cell
		elif how.startswith("struct:"):
			s = m["structs"][how.split(":", 1)[1]]
			for k in range(hn):
				_convert_rows(rec, out, s["rows"], hd_base + ho + k * hw, dst + k * pw, m)


def convert(rec, m, template, font=None):
	"""The PS2 block for an HD record: the template (your own PS2 save) with every mapped field written from the record, and the name pictures drawn
	from font (the disc's FONT_PATH; None keeps the template's). Refuses a number that does not fit, a non-zero "zero" group and a name that is not ASCII."""
	if len(rec) != m["hd_size"] or len(template) != m["ps2_size"]:
		raise ValueError("an HD record and a PS2 template of the map's sizes are needed")
	out = bytearray(template)
	_convert_rows(rec, out, m["rows"], 0, 0, m)
	if font is not None:
		code = next(r for r in m["rows"] if r["name"] == "name_nums")["ps2"][0]
		for r in m["rows"]:
			if r["how"] == "ps2_only" and r["fill"] == "glyphs":
				out[r["ps2"][0]:r["ps2"][0] + _size(r["ps2"])] = name_glyphs(bytes(out[code:code + NAME_CODE_BYTES]), font)
	return bytes(out)


def write_card(block, template_dir, out_root, slot):
	"""A card folder out_root/BASLUS-20911-dds3-<slot> holding the block under the folder's name and the template folder's icon.sys and base.ico.
	Never overwrites; refuses the repo and the HD game's save folder (check_out)."""
	if len(block) != PS2_BLOCK:
		raise ValueError(f"a PS2 save has {PS2_BLOCK} bytes, not {len(block)}")
	if not 0 <= int(slot) < SAVE_SLOTS:
		raise ValueError(f"slot {slot}: the game lists slots 0 to {SAVE_SLOTS - 1}")
	name = SAVE_DIR.format(SAVE_DIR_ID, int(slot))
	folder = check_out(Path(out_root)) / name
	if folder.exists():
		raise ValueError(f"{folder} exists: never overwritten")
	folder.mkdir(parents=True)
	(folder / name).write_bytes(block)
	for f in ("icon.sys", "base.ico"):
		(folder / f).write_bytes((Path(template_dir) / f).read_bytes())
	return folder


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
	sub = ap.add_subparsers(dest="cmd", required=True)
	for cmd in ("decrypt", "encrypt"):
		s = sub.add_parser(cmd)
		s.add_argument("input")
		s.add_argument("output")
		s.add_argument("--savecrypt", required=True, help="SaveCrypt.cs of github.com/zarroboogs/smt3hdpc.saveutil")
	s = sub.add_parser("records")
	s.add_argument("input")
	s = sub.add_parser("show")
	s.add_argument("input")
	s = sub.add_parser("convert")
	s.add_argument("input")
	s.add_argument("--record", type=int, required=True)
	s.add_argument("--template", required=True, help="your own PS2 save file; its folder holds icon.sys and base.ico")
	s.add_argument("--iso", required=True, help="your Nocturne (USA) disc image (read only: the name font)")
	s.add_argument("--out", required=True)
	s.add_argument("--slot", type=int, required=True)
	a = ap.parse_args(argv)
	data = Path(a.input).read_bytes()
	if a.cmd == "convert":
		m = load_map()
		offs = record_offsets(data)
		if not 0 <= a.record < len(offs):
			ap.error(f"record {a.record}: the file has {len(offs)}")
		rec = data[offs[a.record]:offs[a.record] + m["hd_size"]]
		if len(rec) != m["hd_size"] or not record_used(rec, m):
			ap.error(f"record {a.record} holds no save")
		problems = record_problems(rec, m)
		if problems:
			ap.error(f"record {a.record} would not carry over cleanly: " + "; ".join(problems[:5]))
		template = Path(a.template)
		folder = Path(a.out) / SAVE_DIR.format(SAVE_DIR_ID, a.slot)
		if folder.exists():
			ap.error(f"{folder} exists: never overwritten")
		try:
			block = convert(rec, m, template.read_bytes(), disc_file(a.iso, FONT_PATH))
			card = write_card(block, template.parent, a.out, a.slot)
		except ValueError as e:
			ap.error(str(e))
		s = summary(rec, m)
		print(f"record {a.record} (level {s['level']}, {s['demons']} demons, {s['macca']} Macca) written as {card}")
		return 0
	if a.cmd == "show":
		m = load_map()
		for k, o in enumerate(record_offsets(data)):
			rec = data[o:o + m["hd_size"]]
			if len(rec) == m["hd_size"] and record_used(rec, m):
				s = summary(rec, m)
				print(f"record {k}: " + ", ".join(f"{n} {x}" for n, x in s.items()) + f"; {len(record_problems(rec, m))} problem(s) for the PS2")
		return 0
	if a.cmd == "records":
		offs = record_offsets(data)
		stride = offs[1] - offs[0] if len(offs) > 1 else len(data) - HEAD
		for k, o in enumerate(offs):
			print(f"record {k:2d} at {o:#08x}, {stride} bytes: {sum(1 for x in data[o:o + stride] if x)} non-zero")
		return 0
	out = check_out(a.output)
	if out == Path(a.input).resolve():
		ap.error("the output is the input")
	key, iv = key_from_savecrypt(Path(a.savecrypt).read_text(encoding="utf-8-sig"))
	if a.cmd == "decrypt":
		if data[HEAD:HEAD + len(MARKER)] == MARKER:
			ap.error("the input is already decrypted")
		res = cbc_decrypt(key, iv, data)
		record_offsets(res)
	else:
		record_offsets(data)
		res = cbc_encrypt(key, iv, data)
	out.write_bytes(res)
	print(f"{a.cmd}ed {len(data)} bytes into {len(res)}: {out}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
