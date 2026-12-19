"""A small reader for a cooked ISO 9660 disc image (2048-byte sectors): the primary volume descriptor at sector 16 and the root folder's files.
Only what the converter needs: it reads DDS3.DDT and DDS3.IMG from the root of a Nocturne disc image. Layout: ECMA-119 8.4 (the primary volume descriptor)
and 9.1 (directory records)."""
import struct
from pathlib import Path

SECTOR = 2048
PVD_SECTOR = 16
ROOT_RECORD = slice(156, 190)   # ECMA-119 8.4.18: the root folder's directory record in the primary volume descriptor
MIN_RECORD = 34


def parse_record(rec):
	"""(lba, size, is_folder, name) of one directory record; the name without its ";1" version."""
	lba, = struct.unpack_from("<I", rec, 2)
	size, = struct.unpack_from("<I", rec, 10)
	n = rec[32]
	raw = bytes(rec[33:33 + n])
	name = "." if raw == b"\0" else ".." if raw == b"\1" else raw.decode("ascii", "replace").split(";")[0]
	return lba, size, bool(rec[25] & 2), name


class Iso:
	def __init__(self, path):
		self.path = Path(path)
		self.fp = open(self.path, "rb")
		try:
			pvd = self.read(PVD_SECTOR * SECTOR, SECTOR)
			if len(pvd) < SECTOR or pvd[0] != 1 or pvd[1:6] != b"CD001":
				raise ValueError(f"{self.path.name} is not an ISO 9660 disc image (a .bin/.cue, .chd or compressed image is not supported)")
			if struct.unpack_from("<H", pvd, 128)[0] != SECTOR:
				raise ValueError(f"{self.path.name}: the sector size is not {SECTOR}")
			self.root = parse_record(pvd[ROOT_RECORD])
		except Exception:
			self.fp.close()
			raise

	def close(self):
		self.fp.close()

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.close()

	def read(self, offset, size):
		self.fp.seek(offset)
		return self.fp.read(size)

	def root_files(self):
		"""(lba, size, is_folder, name) of each entry of the root folder, without "." and ".."."""
		lba, size = self.root[0], self.root[1]
		data, out, pos = self.read(lba * SECTOR, size), [], 0
		while pos < len(data):
			length = data[pos]
			if length == 0:   # records never cross a sector: a zero length skips to the next sector
				pos = (pos // SECTOR + 1) * SECTOR
				continue
			rec = data[pos:pos + length]
			if len(rec) < MIN_RECORD:
				break
			entry = parse_record(rec)
			if entry[3] not in (".", ".."):
				out.append(entry)
			pos += length
		return out
