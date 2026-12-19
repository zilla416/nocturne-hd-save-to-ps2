# Nocturne HD save to PS2

Turns a save of **Shin Megami Tensei III: Nocturne HD Remaster** (Steam, PC) into a PS2 save of **Shin Megami Tensei III: Nocturne** (USA, SLUS-20911). Your level, demons, Magatama, items, Macca, compendium and story progress carry over.

It is a small window: pick your files, press **Read saves**, pick a save, press **Convert**.

## What you need

- **Python 3.12 or newer** for Windows, from python.org (tested with 3.12 and 3.14). The tool uses only Python's own libraries; nothing else to install.
- **Your HD Remaster save**: `%APPDATA%\Sega\smt3hd\<number>\SMT3HDDATA.sav`. The tool finds it by itself and only reads it: it never writes to the game's save folder.
- **`SaveCrypt.cs`** from [smt3hdpc.saveutil](https://github.com/zarroboogs/smt3hdpc.saveutil) (in `src/smt3hdpc.saveutil/`). The HD save is encrypted, and this public file holds the key. Download it once; the tool remembers where it is. No key is stored in this repo.
- **Your own PS2 save of Nocturne**, as a folder named `BASLUS-20911-dds3-0` (to `-4`) holding a file of the same name, `icon.sys` and `base.ico`. Save once in the PS2 version to get one. The converter reuses its icon and its game settings.
- **Your own Nocturne (USA) disc image** (`.iso`). Only the font of the name entry screen is read, to draw your character's name in the PS2 save.

## Use

1. Download this repo (green **Code** button, **Download ZIP**) and unzip it.
2. Double-click **`Convert HD save.pyw`**.
3. **Step 1**: check the save path, choose `SaveCrypt.cs`, press **Read saves** (about 15 seconds). Your saves appear with their level, play time and Macca.
4. Pick a save in the list.
5. **Step 2**: choose your PS2 save folder. **Step 3**: choose your disc image. **Step 4**: choose where to write, and a free card slot (0 to 4).
6. Press **Convert**. A new folder `BASLUS-20911-dds3-<slot>` appears. **Open folder** shows it.
7. Copy that folder to your memory card:
   - **Ports that keep PS2 saves as folders** (for example the PS Vita port: `ux0:data/smt3/cards/mc0_0/`): copy the folder there.
   - **PCSX2 or a real PS2**: put the folder into your card image with a memory card manager such as [mymcplus](https://pypi.org/project/mymcplus/).

Keep a backup of your memory card before you add saves to it. The converter never overwrites a folder that already exists.

## What carries over, and what does not

- Everything the PS2 save has a place for. The fields were mapped one by one: see `nocturne_save/hdsave_map.json`, where each row cites the public [smt3-decomp](https://github.com/Megami-Decomps/smt3-decomp).
- HD-only data (PC settings and a few HD-only map entries) is dropped.
- Names must be plain English letters (ASCII). A save that would not fit the PS2 (a number too large, for example) is marked in the list and is not converted.

## Command line

The same steps without the window:

```sh
python -m nocturne_save.hdsave decrypt SMT3HDDATA.sav decrypted.sav --savecrypt SaveCrypt.cs
python -m nocturne_save.hdsave show decrypted.sav
python -m nocturne_save.hdsave convert decrypted.sav --record 0 --template BASLUS-20911-dds3-0/BASLUS-20911-dds3-0 --iso Nocturne.iso --out out --slot 1
```

## Tests

```sh
pip install -r requirements-dev.txt
python -m unittest discover -s tests
```

Tests that need real files run only when you point them at yours: `HDSAVE_TEST_SAVE`, `HDSAVE_TEST_SAVECRYPT`, `HDSAVE_TEST_DECRYPTED`, `HDSAVE_TEST_TEMPLATE` (a save folder), `HDSAVE_TEST_ISO`, `HDSAVE_TEST_METADATA` (the HD game's `smt3hd_Data/il2cpp_data/Metadata/global-metadata.dat`) and `HDSAVE_TEST_DECOMP` (a checkout of smt3-decomp).

## Credits

- The save encryption is described by [smt3hdpc.saveutil](https://github.com/zarroboogs/smt3hdpc.saveutil).
- The PS2 save layout comes from the [smt3-decomp](https://github.com/Megami-Decomps/smt3-decomp) project.

This repo holds no game data, no keys and no save files. Shin Megami Tensei and Nocturne belong to ATLUS and SEGA; this is an unofficial fan tool.

## Licence

MIT, see `LICENSE`.
