# Lumi — checkpoint 7: explicit public metadata and Modrinth browsing

Linux source preview only, no binary download/installation, credentials, account, game execution or public release. User-controlled opt-in. The existing authenticated loopback app now connects to a real read-only public metadata boundary.

## Official documented sources
- Mojang public version manifest: https://piston-meta.mojang.com/mc/game/version_manifest_v2.json ; exact selected version JSON is validated by stage3 manifest SHA-1 and identity. No client or asset binary read.
- Fabric Meta API v2: https://github.com/FabricMC/fabric-meta ; Quilt Meta API v3: https://github.com/QuiltMC/quilt-meta/tree/v3 ; exact selected pair and client profile via stage4 planner. No loader artifact read.
- Modrinth public API: https://docs.modrinth.com/api/ ; search https://docs.modrinth.com/api/operations/searchprojects/ ; project detail https://docs.modrinth.com/api/operations/getproject/ ; versions https://docs.modrinth.com/api/operations/getprojectversions/ . v2 endpoints only; uniquely identifying Lumi UA, no token. Official rate guidance is 300/min; prototype lower fixed 20/min per host.

## Network boundary
- `public_metadata.py` takes typed explicit requests. Fixed HTTPS GET host/path allowlist (Mojang metadata, Fabric/Quilt metadata and Modrinth API only), strict segments and generated query parameters. No general URL API, no redirects, no provider external URLs/images or file URL following, no arbitrary CDN/binary hosts, no cookies/credentials supplied. System TLS verification and normal configured network; no workaround if refused.
- Response size 8 MiB hard read cap, content-type JSON, identity encoding only, duplicate critical response header/JSON key refusal, exact returned URL, declared size match, bounded nesting/nodes, sanitized display strings. Socket and elapsed request budget 6 seconds, no retries; native hard-deadline cancellation including DNS remains future work. Python synchronous transport is not production-networking infrastructure.
- Per-host fixed 20/min local attempt limit, 429 bounded Retry-After cooldown, bounded in-memory TTL LRU (64 entries/16 MiB), no background refresh or automatic subsequent fetch. Valid JSON cache only; schema-specific validation at use. No persistence of external metadata yet.
- Public methods return catalog ID/title/description/author/count/type, project license, selected versions/channel and file metadata count/bytes. Never expose/fetch provider binary URLs; no rendered HTML or thumbnails. Modrinth version detail by canonical project ID only, compatible requested game/loader filters cross-checked. Loader compatibility planner delegated to exact state3/4 logic; metadata only; no claim that a game launches. All readiness flags false.
- `minecraft_versions()`, `minecraft_version(game)`, `loader_version(provider,game,loader)`, `modrinth_search(...)`, `modrinth_project(project)`, `modrinth_versions(project,...)`. Selected game/loader plans still fail closed if actual provider schemas not understood; no invented compatibility.

## Actual user-facing local bridge
`python loopback.py --root <private-existing-0700-directory> --enable-public-metadata` explicitly enables public requests for this process only. Omit flag for default offline local library. Opening UI, navigating catalog/settings or /api/state does not make an external request. Only explicit catalog/search/project/version/manifest buttons invoke authenticated same-origin POST endpoints. Raw external URL fields or non-supported filters are refused.
- `POST /api/catalog-search`: exact {query,project_type,game_version|null,loader|null}
- `POST /api/catalog-project`: exact {project}
- `POST /api/catalog-versions`: exact {project,game_version|null,loader|null}
- `POST /api/minecraft-versions`: empty object.
- `GET /api/state` exposes public_metadata_enabled boolean; no new network behavior.
- Network errors classified (disabled, rate limit, offline/timeout, provider unavailable, not found, invalid metadata). Session rechecked after network call; no credentials, download route or actual launch. UI shows results only from API, local text (textContent), no fake icon/images/install actions. Catalog filters and explicit Minecraft version-list button. Existing Linux private root/session/Host/Origin protections retained.
- Future Rust/Tauri port uses only equivalent typed operations, verified HTTPS networking, task cancellation/timeout, explicit network consent, provider configuration and secret handling. No WebView generic HTTP client or raw URI. This is not Windows-ready.

## Evidence
- 18 synthetic core tests passed on exact new source via in-memory Python execution (no file writes), including no credentials/artifact domains, redirect/size/content-type, malformed JSON, rate/cooldown/cache exhaustion, approved exact URL construction, project/version identity, game/loader planners.
- One lightweight live official Mojang version-manifest read using this exact transport and standard network **succeeded**: 283,077 UTF-8 JSON bytes, 936 catalog records; 300 bounded display IDs, first visible release 26.4.1 at the observation; launch_ready=false. No second live call, no actual version JSON/loader/Modrinth API live test, no files or account or game. Current FEEL 26.3 remains a separate intentional choice; do not infer upgrade recommendation.
- 7 additional synthetic loopback integration tests prepared, Python AST and Node syntax checks passed. Root must run actual synthetic HTTP/backend tests in writable isolation and append results; no claim browser/Windows tests passed yet. No live Modrinth browsing tested; UI uses true endpoint only on explicit opt-in/action, and must report errors honestly.
- No CurseForge integration or auth, no game binaries, file downloads, actual launch, native Windows installer, OAuth/entitlement, game skin/profile sync or real user data. No site, Pages or release change from this checkpoint.

Independent Linux validation: 18/18 metadata, 7/7 public loopback and 20/20 prior loopback regression tests passed (45 total); JS syntax passed. Native Windows and actual game launch remain unverified.
