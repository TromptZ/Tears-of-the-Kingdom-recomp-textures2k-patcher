# Textures2K Patcher (`totk-pc-recomp`)

A lightweight standalone tool that converts the **HDPacks 4K Texture Pack** for *Tears of the Kingdom* into an optimized **2K** version that runs smoothly on **6 GB and 8 GB GPUs** without VRAM overflows or stutters.

> **Note:** No game files, textures, or Nintendo assets are included. You need the original 4K pack already extracted on your PC.

**Current version: 2.0.0**

## What's New in 2.0.0
* **Non-power-of-two GOB fix:** mip 0 is now read from the full padded GOB surface instead of `Linear`. Textures such as `2867x1434` and `717x2867` (rock, moss, wood, castle) no longer get opaque black blocks in the bottom-right corner and keep their real 2K detail.
* **33 textures restored:** previously skipped textures are back at full 2048 px. Only `Rock_LargeCliffWide_A` (`alb` and `nrm`) remains on the precaution list.
* **Incremental upgrade:** running 2.0.0 over an existing 2K folder rebuilds only the affected files (`reconverted-gob`) and skips the rest.
* **Native folder picker:** type `B` to choose the pack with the Windows folder dialog.

## Download
Grab the latest standalone `.zip` (includes Portable Python, `texconv`, and `txtg-cli` — no setup required) from the **[Releases](../../releases)** page.

GameBanana: https://gamebanana.com/tools/25209

Nexusmods: https://www.nexusmods.com/legendofzeldatearsofthekingdom/mods/208

## How to Use
1. Extract the downloaded `.zip` anywhere on your PC.
2. Double-click **`run.bat`**.
3. Drag and drop your extracted **4K texture pack folder** (the one containing `romfs`) into the window and press **Enter** (or type `B` to browse).
4. Choose your VRAM preset (**`6`** for 6 GB GPUs or **`8`** for 8 GB GPUs) and confirm the output folder.
5. Wait **20–40 minutes** for conversion (single-threaded on purpose so your PC stays responsive and won't freeze).
6. Move the generated `_2K` folder into your `<game>\mods\` directory, enable it in the game's Mods menu, and **disable the 4K pack**.

*(Interrupted? Just run `run.bat` again and point it to the same output folder — already converted files are automatically skipped.)*

## What It Does
* Downscales textures larger than 2048px down to **2K**, keeping original BC compression and mipmaps.
* Patches `System/HeapSize/Product.Nin_NX_NVN.HeapDef.byml.zs` to cap the texture heap at **1,800,000 KiB** (6 GB preset) or **2,600,000 KiB** (8 GB preset).
* Tested on a **GTX 1660 Super (6 GB)** for 6.5+ hours with ~4.0–4.2 GB dedicated VRAM usage and zero memory leaks.

## Texturas problemáticas do HDPacks

A versão 2.0.0 corrigiu o deswizzle do bloco GOB em texturas cujo lado não é potência de 2 (por exemplo 2867x1434 e 717x2867). O mip 0 agora é lido da superfície GOB completa com padding, e não mais cortado em `Linear`, o que elimina as faixas pretas no canto inferior direito.

Permanecem fora do pacote gerado apenas `rock_largecliffwide_a_alb` e `rock_largecliffwide_a_nrm`, por precaução, até o defeito original dessas duas ser explicado. Nessas duas o jogo usa a textura da Nintendo.

Ao rodar a 2.0.0 sobre uma pasta 2K criada por versões antigas, as texturas afetadas são reconvertidas a partir do pack 4K automaticamente, sem precisar apagar o mod.

## Credits & License
* Created by **Trompt** (`@TromptZ`).
* Original 4K textures by **HDPacks** (not included).
* Bundles `texconv.exe` (MIT), `txtg-cli.exe` (AGPL-3.0), and Python 3.14 (PSF). See `THIRD_PARTY_NOTICES.txt`.
* Licensed under **GNU AGPL v3.0** (see `LICENSE.txt`). Parts of the code were written with AI assistance and tested on real hardware.
