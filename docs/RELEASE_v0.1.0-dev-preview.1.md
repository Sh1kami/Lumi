# Lumi v0.1.0-dev-preview.1 — proposed private prerelease

Early development checkpoint, source-only Linux prototype. Do not present as a Windows installer or playable Minecraft launcher.

## Included
- Russian-language local app shell with persistent local profile, draft library and read-only .mrpack preview.
- App-owned SQLite state and one-time local confirmation/transactional staging backend (CLI only, synthetic tests).
- Bounded Modrinth archive validation and offline verified-cache staging, hashes, no overwrite of existing instances.
- Synthetic Vanilla metadata and Java requirement planning, Fabric/Quilt compatibility planning and explicit incomplete verification statuses.
- Authenticated loopback preview app, exact Host/Origin and short session, native picker-only selection; no launch/install HTTP endpoint.
- A separate static Lumi landing is prepared for the website branch; it is not an installer or release asset.

## Tested baseline
- Previous exact remote checkpoints: 14 pack-planner, 6 JS draft-state, 27 staging, 27 metadata, 28 loader metadata and 26 backend tests independently verified (128 total). Stage 6: all 20 synthetic loopback tests passed independently (148 total). Actual native Windows and visual browser acceptance remain pending.
- No user PC, real game/mod/account/paid service. No real Minecraft binary or user-private content on website.
- Not verified: native Windows build/installer, Minecraft Services authorization/entitlement, actual provider downloads, game start/offline world, CurseForge approval, skin editor, motion performance.

## Source preview usage
Linux Python prototype only (Tk display for native picker). Create an empty app-owned directory with permissions 0700, run `python loopback.py --root <directory>`, open the private loopback URL. It expires; never publish/share. Browser UI creates drafts and previews archives only; installation/play unavailable. Public landing has no installer link until one exists and is verified.

Proposed tag `v0.1.0-dev-preview.1`, prerelease. Root must bind exact tested commit/tree and artifact/checksum before publication. No signed binary, no invented download links. Never package secrets, DB, snapshots, test user data or private bootstrap URLs.
