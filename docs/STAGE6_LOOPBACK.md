# Lumi — checkpoint 6: local authenticated loopback interface

Linux-only source preview connects existing visual kit to real stage5 SQLite backend. No native Windows package, real game download, account login, launch, real mod installation or network access outside loopback.

- Binds only 127.0.0.1 random port, one request at a time so SQLite stays in owning thread. Exact Host, strict Origin/Fetch Metadata, no CORS/cookies, 15-minute random bearer session; token only private local URL fragment, cleared immediately, never stored in localStorage. Reload requires new bootstrap URL.
- Explicit static whitelist, bounded assets, no local file route, no CDN/trackers. Cache-Control no-store, CSP, frame blocking, nosniff, no referrer, same-origin policy. JSON body 8192 bytes, duplicate fields/security-header refusal, content-type and transfer encoding. Unsupported methods/routes fail closed. Local hostile process with same privileges outside security boundary; not Internet-facing.
- Actual UI reads profile, drafts and job state from persistent backend; creates real local drafts, updates local nickname, displays statuses. No fake Play/live list. No game process or entitlement. Original CSS retained; dynamic text via textContent.
- Import preview opens explicit native .mrpack dialog (Tk); HTTP body must be empty object, never path. Backend snapshot analyzed; optional paths/count visible. No confirmation token sent to browser, no HTTP confirm/install/download/launch/account route. Cancel or missing GUI explicit. Session rechecked after picker; no read if expired.
- App-owned Linux root and lock. Test uses injected synthetic picker; real Tk dialog requires display, not independently tested in cloud. No actual installation via UI.
- Run from repository: explicitly selected empty private Linux directory 0700, then `python loopback.py --root <path>`. Open private localhost URL printed once. Never share/store token or expose service externally. Ctrl+C terminates.
- 20 synthetic loopback tests in `test_loopback.py`: real local backend state/drafts/profile, synthetic picker preview, cancellation/expiry, token/Host/Origin/Fetch Metadata, duplicate headers/JSON, size/type/target boundaries, no CORS, no install/launch routes. Subagent Python AST+Node syntax passed; root actual runtime/browser evidence required before commit. No real pack/game. 
- Pending native Tauri/Rust and Windows reparse safety, async worker, actual auth/game runtime/provider downloads, installer/Windows QA. Basic socket timeout not Internet-scale DoS protection.

## Website and prerelease
Standalone static `website/` authored from kit using original hand-coded SVG voxel scene and bunny, not reference screenshot or external images. UI example labeled illustration with empty draft state; no fake release link, private data or account claims. Keyboard tabs, responsive FAQ and honest development status. No hosting/publication performed. Root should run local visual/mobile smoke at 360/430/768/1440/1920 widths and append evidence. Public landing does not imply access to private repo or production distribution.

Independent Linux runtime check (2026-12-29): 20/20 loopback tests passed against exact source. Native Windows and visual browser checks not performed.
