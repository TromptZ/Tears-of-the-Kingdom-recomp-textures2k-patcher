# Changelog

All notable changes to **Textures2K Patcher** are documented in this file.

## - 2026-12-08

### Fixed
- **Non-power-of-two GOB deswizzling:** mip 0 is read from the full padded `Gob` surface instead of `Linear`. This removes the opaque black blocks in the bottom-right corner of 4K textures such as `2867x1434` and `717x2867`.
- **33 textures restored:** the rock, moss, wood, castle and dragonblood textures that were skipped in 1.0.x are converted again at full 2K. Only `Rock_LargeCliffWide_A` (`alb` and `nrm`) remains on the precaution list.

### Added
- **Incremental upgrade:** re-running 2.0.0 over an existing 2K folder rebuilds only the affected files (`Gob > Linear`) and logs them as `reconverted-gob`.
- **Native Windows folder browser:** `B` opens the Windows folder dialog during pack selection.

### Build Verification
- **Archive:** `Textures2K_Patcher_2.0.0.zip`
- **SHA-256:** `f10bd932912e016ed971ab1be5907a1eb403fb8b824139ec70a5d93c6490198a`

---

## - 2026-12-01

### Fixed
- **Giant Dragon's Blood Trees Visual Artifacts (Hyrule Ridge / Seres Scablands):** Automatically skips two corrupted textures from the source 4K pack (`Plant_TreeDragonblood_Bark_C_Alb.txtg` and `Plant_TreeDragonblood_Bark_C_Nrm.txtg`) during conversion via `SKIP_DEFECTIVE_BC1`. This allows the game to fall back cleanly to Nintendo's original textures on those giant trunks while keeping all other 2K textures intact.

### Improved
- **Alpha Channel & Transparency Preservation:** Downscales alpha channels separately (`-sepalpha`) with coverage preservation (`--keep-coverage`) so foliage, moss, and decals stay sharp without transparency loss.

### Migration Note (from v1.0.1)
- Users who already converted their pack on `v1.0.1` do not need to re-run the patcher—simply delete `Plant_TreeDragonblood_Bark_C_Alb.txtg` and `Plant_TreeDragonblood_Bark_C_Nrm.txtg` from your generated `romfs\TexToGo` folder.

### Build Verification
- **Archive:** `Textures2K_Patcher_1.0.3.zip`
- **SHA-256:** `3680b3d3cb2aa5dd0a86a6a27bef522e99f47b649b9bfabe121f2cd27ce0093d`

---

## - 2026-11-30

### Added
- Initial standalone Windows release converting oversized 4K `.txtg` textures down to 2K (`2048px`) while keeping existing 2K textures untouched.
- Automatic VRAM memory limit adjustment presets for **6 GB** and **8 GB** GPUs.
