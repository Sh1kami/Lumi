# Stage 11 — opt-in public pack download transport

The Linux source-preview CLI now accepts `--enable-public-pack-downloads` separately from `--enable-public-metadata`. Without the flag no content transport or worker is constructed. Example in an isolated local preview (not a Windows installer):

```
python loopback.py --root /absolute/private-app-root --enable-public-pack-downloads
```

The owner selects a local .mrpack through the native picker, reviews the exact immutable plan and optional-file selection, explicitly acknowledges untrusted code and public file downloads, then starts the job. No startup or background public fetch, automatic retry, arbitrary URL or authentication. Existing Stage 8 and 9 controls retain hash/size verification, exclusive private cache writes, plan fingerprint, one-use consent, cancellation, bounded rate/deadline, and atomic content-only staging. Every missing file must have a validated public Modrinth CDN URL. Unsupported sources, paid/private assets and CurseForge remain blocked. Cached identical content may be reused after full verification. Launch readiness remains false.

Transport audit: standard system TLS certificate checking, a proxy handler explicitly disables inherited environment proxies to avoid proxy credentials and unexpected forwarding, no redirect handler follows redirects, no cookies/authorization headers, exact host and path policy, GET only, identity encoding, bounded timeout. The real response adapter uses read1 for available data, avoiding buffering an entire requested 64 KiB in one read while a peer slowly transmits. Deadline/cancel is checked around every read. System DNS/TLS setup and response framing still depend on OS/socket behavior; the existing cooperative deadline is not an independently preemptive network watchdog. No assertion of Windows safety or hard real-time cancellation.

Testing: eight new synthetic transport/CLI unit tests passed with a fake HTTP response/opener and fake CLI server, no real third-party download. Root should run full existing Stage 8/9 synthetic integration and regressions in writable environment. No mod/game installation, actual launch, Microsoft account or real Windows run performed. It is an explicit public-content capability, not a supported native release.
