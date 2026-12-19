"""The steps behind the window: find the Steam save, read its save slots, check your PS2 save folder, convert one slot into a new card folder.
No window code here (tests: tests/test_app.py)."""
import json
import os
import re
from pathlib import Path
from typing import NamedTuple

from . import hdsave as hs

APP_NAME = "nocturne-hd-save-to-ps2"
SETTING_KEYS = ("save", "savecrypt", "template", "iso", "out")
TEMPLATE_NAME = re.compile(r"BASLUS-20911-dds3-(\d)")


class Slot(NamedTuple):
	number: int     # the record's place in the HD file (0 on)
	offset: int     # its byte offset in the decrypted file
	summary: dict   # numbers only: level, play time, Macca, demons, Magatama, compendium
	problems: list  # what would not carry over; empty when the slot converts


def appdata_dir():
	v = os.environ.get("APPDATA")
	return Path(v) if v else None


def steam_saves(appdata):
	"""Every <appdata>/Sega/smt3hd/<account>/SMT3HDDATA.sav (the HD Remaster's save on Steam, one folder per account)."""
	if appdata is None:
		return []
	base = Path(appdata) / "Sega" / "smt3hd"
	return sorted(p for p in base.glob("*/SMT3HDDATA.sav") if p.is_file()) if base.is_dir() else []


def settings_file(appdata):
	return Path(appdata) / APP_NAME / "settings.json"


def load_settings(path):
	"""The remembered paths; empty when the file is missing or broken."""
	try:
		d = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, ValueError):
		return {}
	if not isinstance(d, dict):
		return {}
	return {k: v for k, v in d.items() if k in SETTING_KEYS and isinstance(v, str)}


def save_settings(path, settings):
	p = Path(path)
	p.parent.mkdir(parents=True, exist_ok=True)
	p.write_text(json.dumps({k: v for k, v in settings.items() if k in SETTING_KEYS and isinstance(v, str)}, indent=1), encoding="utf-8")


def list_slots(data):
	"""The save slots in use in a decrypted HD file."""
	m = hs.load_map()
	out = []
	for k, o in enumerate(hs.record_offsets(data)):
		rec = data[o:o + m["hd_size"]]
		if len(rec) == m["hd_size"] and hs.record_used(rec, m):
			out.append(Slot(k, o, hs.summary(rec, m), hs.record_problems(rec, m)))
	return out


def read_hd_save(save_path, savecrypt_path, progress=None):
	"""(decrypted bytes, slots in use) of an HD save. An encrypted save needs SaveCrypt.cs; an already decrypted one does not."""
	data = Path(save_path).read_bytes()
	if data[hs.HEAD:hs.HEAD + len(hs.MARKER)] != hs.MARKER:
		if not savecrypt_path:
			raise ValueError("This save is encrypted: choose SaveCrypt.cs from smt3hdpc.saveutil first.")
		key, iv = hs.key_from_savecrypt(Path(savecrypt_path).read_text(encoding="utf-8-sig"))
		try:
			data = hs.cbc_decrypt(key, iv, data, progress)
		except ValueError:
			raise ValueError("This file does not decrypt: it is not an SMT3HDDATA.sav, or the SaveCrypt.cs is not the right one.") from None
	try:
		return data, list_slots(data)
	except ValueError:
		raise ValueError("This file is not a Nocturne HD Remaster save.") from None


def find_template(path):
	"""The PS2 save folder BASLUS-20911-dds3-N, given the folder or the save file in it; it must hold the save (107,792 bytes), icon.sys and base.ico."""
	p = Path(path)
	folder = p.parent if p.is_file() else p
	if not folder.is_dir():
		raise ValueError(f"{p} does not exist.")
	if not TEMPLATE_NAME.fullmatch(folder.name):
		raise ValueError(f"{folder.name} is not a Nocturne PS2 save folder (BASLUS-20911-dds3-0 to -4).")
	block = folder / folder.name
	if not block.is_file() or block.stat().st_size != hs.PS2_BLOCK:
		raise ValueError(f"{folder.name} has no save file of {hs.PS2_BLOCK:,} bytes in it.")
	for f in ("icon.sys", "base.ico"):
		if not (folder / f).is_file():
			raise ValueError(f"{folder.name} has no {f}.")
	return folder


def free_slots(out_dir):
	"""Card slots 0 to 4 with no BASLUS-20911-dds3-N folder in out_dir yet."""
	return [k for k in range(hs.SAVE_SLOTS) if not (Path(out_dir) / hs.SAVE_DIR.format(hs.SAVE_DIR_ID, k)).exists()]


def convert_save(data, number, template, iso, out_dir, card_slot):
	"""Writes HD save slot number of the decrypted data as out_dir/BASLUS-20911-dds3-<card_slot>; returns that folder."""
	m = hs.load_map()
	slot = next((s for s in list_slots(data) if s.number == number), None)
	if slot is None:
		raise ValueError(f"Save slot {number} of the HD file is empty.")
	if slot.problems:
		raise ValueError("This save would not carry over cleanly: " + "; ".join(slot.problems[:5]))
	folder = find_template(template)
	if card_slot not in free_slots(out_dir):
		raise ValueError(f"{hs.SAVE_DIR.format(hs.SAVE_DIR_ID, card_slot)} already exists in {out_dir}: choose another slot.")
	rec = data[slot.offset:slot.offset + m["hd_size"]]
	block = hs.convert(rec, m, (folder / folder.name).read_bytes(), hs.disc_file(iso, hs.FONT_PATH))
	return hs.write_card(block, folder, out_dir, card_slot)
