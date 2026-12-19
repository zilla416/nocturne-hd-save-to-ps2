"""Reading the HD Remaster's PC save: Rijndael with a 256-bit block and key, CBC, PKCS7 (as in SaveCrypt.cs of github.com/zarroboogs/smt3hdpc.saveutil).

Properties:
  1. the S-box has FIPS-197's entries (5.1.1: {00} -> {63}, {01} -> {7c}, {53} -> {ed}) and the inverse S-box undoes it for every byte;
  2. known answers: AES-256 (a 128-bit block) of FIPS-197 C.3, and Rijndael with a 256-bit block and keys of 16 to 32 bytes from BouncyCastle's own tests
     (github.com/bcgit/bc-csharp, crypto/test/src/crypto/test/RijndaelTest.cs, vectors 17 to 21);
  3. CBC with PKCS7: decrypt(encrypt(x)) is x; the ciphertext is x's length rounded up to the next whole block; a change at byte i changes the ciphertext
     from i's block on and nothing before it; bad lengths and bad padding are refused;
  4. decryption reports its progress: rising counts that end at the number of blocks;
  5. the key and IV are read from a SaveCrypt.cs text (two base64 halves each, joined); a text without them is refused;
  6. record_offsets finds the records of a decrypted file: from byte 4, one every stride bytes, each starting "VER\\x07";
  7. an output in the HD game's own save folder (.../Sega/smt3hd/...) is refused: the Steam save is never written;
  8. planted mistakes (Rijndael-256's row shifts as AES's, the key schedule's extra SubWord left out, a padding byte of 0 accepted) are each caught;
  9. with your own files (HDSAVE_TEST_SAVE, HDSAVE_TEST_SAVECRYPT; skipped otherwise): the save decrypts to "VER\\x07" at bytes 4 to 8 and encrypts back to the same bytes.
"""
import tempfile
import unittest
from pathlib import Path

from hypothesis import given, settings, strategies as st

from helpers import IV, KEY, cs_text, env_path, hs

AES256 = ("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f", "00112233445566778899aabbccddeeff", "8ea2b7ca516745bfeafc49904b496089")
BC_PLAIN = "3243f6a8885a308d313198a2e03707344a4093822299f31d0082efa98ec4e6c8"
BC_256 = [   # (key, ciphertext), block 256 bits, BouncyCastle RijndaelTest.cs vectors 17 to 21
	("2b7e151628aed2a6abf7158809cf4f3c", "7d15479076b69a46ffb3b3beae97ad8313f622f67fedb487de9f06b9ed9c8f19"),
	("2b7e151628aed2a6abf7158809cf4f3c762e7160", "514f93fb296b5ad16aa7df8b577abcbd484decacccc7fb1f18dc567309ceeffd"),
	("2b7e151628aed2a6abf7158809cf4f3c762e7160f38b4da5", "5d7101727bb25781bf6715b0e6955282b9610e23a43c2eb062699f0ebf5887b2"),
	("2b7e151628aed2a6abf7158809cf4f3c762e7160f38b4da56a784d90", "d56c5a63627432579e1dd308b2c8f157b40a4bfb56fea1377b25d3ed3d6dbf80"),
	("2b7e151628aed2a6abf7158809cf4f3c762e7160f38b4da56a784d9045190cfe", "a49406115dfb30a40418aafa4869b7c6a886ff31602a7dd19c889dc64f7e4e7a"),
]


def known_answer_problems():
	out = []
	k, p, c = (bytes.fromhex(x) for x in AES256)
	r = hs.Rijndael(k, 16)
	if r.encrypt_block(p) != c or r.decrypt_block(c) != p:
		out.append("AES-256 FIPS-197 C.3")
	for i, (k, c) in enumerate(BC_256):
		r = hs.Rijndael(bytes.fromhex(k), 32)
		p, c = bytes.fromhex(BC_PLAIN), bytes.fromhex(c)
		if r.encrypt_block(p) != c or r.decrypt_block(c) != p:
			out.append(f"BouncyCastle vector {17 + i} ({len(k) // 2}-byte key)")
	return out


class Cipher(unittest.TestCase):
	def test_sbox(self):
		self.assertEqual((hs.SBOX[0x00], hs.SBOX[0x01], hs.SBOX[0x53]), (0x63, 0x7C, 0xED))
		self.assertEqual([hs.INV_SBOX[hs.SBOX[x]] for x in range(256)], list(range(256)))

	def test_known_answers(self):
		self.assertEqual(known_answer_problems(), [])

	@settings(max_examples=40, deadline=None)
	@given(st.binary(max_size=200))
	def test_round_trip_and_length(self, x):
		c = hs.cbc_encrypt(KEY, IV, x)
		self.assertEqual(len(c), (len(x) // 32 + 1) * 32)
		self.assertEqual(hs.cbc_decrypt(KEY, IV, c), x)

	@settings(max_examples=30, deadline=None)
	@given(st.binary(min_size=1, max_size=160), st.data())
	def test_a_change_moves_only_later_blocks(self, x, data):
		i = data.draw(st.integers(0, len(x) - 1))
		y = bytearray(x)
		y[i] ^= data.draw(st.integers(1, 255))
		a, b = hs.cbc_encrypt(KEY, IV, x), hs.cbc_encrypt(KEY, IV, bytes(y))
		blk = i // 32
		self.assertEqual(a[:blk * 32], b[:blk * 32])
		for j in range(blk, len(a) // 32):
			self.assertNotEqual(a[j * 32:(j + 1) * 32], b[j * 32:(j + 1) * 32], j)

	def test_bad_input_refused(self):
		c = hs.cbc_encrypt(KEY, IV, b"some save bytes")
		with self.assertRaises(ValueError):
			hs.cbc_decrypt(KEY, IV, c[:-1])
		for last in (0, 33, 255):   # a block whose last plain byte is no PKCS7 padding
			raw = hs.cbc_encrypt_raw(KEY, IV, bytes(31) + bytes([last]))
			with self.assertRaises(ValueError, msg=last):
				hs.cbc_decrypt(KEY, IV, raw)
		raw = hs.cbc_encrypt_raw(KEY, IV, bytes(30) + bytes([1, 2]))   # 2, but the byte before is not 2
		with self.assertRaises(ValueError):
			hs.cbc_decrypt(KEY, IV, raw)

	@settings(max_examples=15, deadline=None)
	@given(st.binary(min_size=0, max_size=3000))
	def test_progress(self, x):
		c = hs.cbc_encrypt(KEY, IV, x)
		seen = []
		self.assertEqual(hs.cbc_decrypt(KEY, IV, c, progress=lambda done, total: seen.append((done, total))), x)
		self.assertTrue(seen)
		self.assertEqual(seen[-1], (len(c) // 32, len(c) // 32))
		self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))
		self.assertTrue(all(t == len(c) // 32 for _, t in seen))


class SaveFile(unittest.TestCase):
	def test_key_from_savecrypt(self):
		key, iv = bytes(range(1, 33)), bytes(range(40, 72))
		self.assertEqual(hs.key_from_savecrypt(cs_text(key, iv)), (key, iv))
		for broken in ("", cs_text(key, iv).replace("sKey +=", "sKeyX +="), cs_text(key, iv).replace("sIV = ", "sIVX = ")):
			with self.assertRaises(ValueError):
				hs.key_from_savecrypt(broken)

	@settings(max_examples=40, deadline=None)
	@given(st.integers(1, 6), st.integers(40, 400), st.binary(min_size=4, max_size=4), st.integers(0, 300))
	def test_record_offsets(self, n, stride, head, tail):
		filler = bytes((x * 7 + 1) % 251 + 1 for x in range(stride - 4))   # no "VER" inside
		self.assertNotIn(b"VER", filler)
		data = head + b"".join(b"VER\x07" + filler for _ in range(n)) + bytes(tail)
		self.assertEqual(hs.record_offsets(data), [4 + k * stride for k in range(n)])
		with self.assertRaises(ValueError):
			hs.record_offsets(b"\x00" * 4 + filler)

	def test_output_in_the_games_save_folder_refused(self):
		with tempfile.TemporaryDirectory() as d:
			hs.check_out(Path(d) / "x.sav")
			for p in (Path(d) / "Sega" / "smt3hd" / "123" / "SMT3HDDATA.sav", Path(d) / "sega" / "SMT3HD" / "x.sav"):   # any case
				with self.assertRaises(ValueError, msg=str(p)):
					hs.check_out(p)

	def test_planted_mistakes_are_caught(self):
		with self.subTest(plant="Rijndael-256's row shifts as AES's"):
			old = hs.SHIFTS[8]
			hs.SHIFTS[8] = (0, 1, 2, 3)
			try:
				self.assertTrue(any("BouncyCastle" in p for p in known_answer_problems()))
			finally:
				hs.SHIFTS[8] = old
		with self.subTest(plant="no extra SubWord in the key schedule"):
			old = hs.EXTRA_SUBWORD_ABOVE
			hs.EXTRA_SUBWORD_ABOVE = 8
			try:
				probs = known_answer_problems()
				self.assertIn("AES-256 FIPS-197 C.3", probs)
				self.assertTrue(any("32-byte key" in p for p in probs))
			finally:
				hs.EXTRA_SUBWORD_ABOVE = old
		with self.subTest(plant="a padding byte of 0 accepted"):
			old = hs.MIN_PAD
			hs.MIN_PAD = 0
			try:
				raw = hs.cbc_encrypt_raw(KEY, IV, bytes(32))
				with self.assertRaises(AssertionError):
					with self.assertRaises(ValueError):
						hs.cbc_decrypt(KEY, IV, raw)
			finally:
				hs.MIN_PAD = old


class YourOwnSave(unittest.TestCase):
	def test_decrypts_and_encrypts_back(self):
		sav, cs = env_path("HDSAVE_TEST_SAVE"), env_path("HDSAVE_TEST_SAVECRYPT")
		if not (sav and cs):
			self.skipTest("set HDSAVE_TEST_SAVE and HDSAVE_TEST_SAVECRYPT to run this with your own save")
		key, iv = hs.key_from_savecrypt(cs.read_text(encoding="utf-8-sig"))
		enc = sav.read_bytes()
		dec = hs.cbc_decrypt(key, iv, enc)
		self.assertEqual(dec[4:8], b"VER\x07")
		self.assertEqual(hs.record_offsets(dec)[0], 4)
		self.assertEqual(hs.cbc_encrypt(key, iv, dec), enc)


if __name__ == "__main__":
	unittest.main()
