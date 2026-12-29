# Lumi — начальный этап, проект отдельно от FEEL (2026-12-29)

Lumi — самостоятельный проект независимого лаунчера Minecraft Java Edition. Публичный исходный прототип ещё не является готовым лаунчером: игру не скачивает и не запускает, вход в Microsoft и установщик Windows отсутствуют. Публичный сайт демонстрирует проект, а исходный архив не является установщиком.

- [Официальный сайт Lumi](https://sh1kami.github.io/Lumi/)
- [Репозиторий GitHub](https://github.com/Sh1kami/Lumi)
- [Предварительный исходный релиз v0.1.0-dev-preview.1](https://github.com/Sh1kami/Lumi/releases/tag/v0.1.0-dev-preview.1) · [Исходный ZIP](https://github.com/Sh1kami/Lumi/archive/refs/tags/v0.1.0-dev-preview.1.zip)

Лицензия проекта ещё не выбрана; публичный просмотр кода не означает разрешение на его перераспространение.

## Изученные материалы
- `Minecraft-Prompt.md` SHA256 4278169737c8e555ec7d8c0dad443deb05122eb3466060df239c8265428f7588.
- `Minecraft-Kit.zip` SHA256 7d8f7c464393cf543d982869c1acf006f18a7a9833f78d3057f3c7bb3c4f813d. Прочитаны все 12 PNG и сайт landing.png. 18 путей проверены, ссылки/обход каталогов не обнаружены, код из архива не запускался. Изображения только референсы, не используются в прототипе и будущем дистрибутиве.
- 01 домашняя: герой/обложка, последние сборки, актуальный пустой вариант. 02 библиотека: лента, вкладки контента, поиск, обновление. 03 каталог: фильтры, сетка, версии. 04 создание/импорт: модальный диалог. 05 Java: выбор runtime, память и JVM. 06 аккаунты: 3D выбранного реального профиля и локальный ник. 07 очередь: этапы/пауза/отмена. 08 моды: поиск, совместимость. 09 карточка проекта: лицензия/галерея/версии. 10 внешний вид: фон/акцент/размытие/эффекты. 11 профиль: скины и плащи конкретного владельца. 12 редактор: 3D/UV. Общая геометрия — навигация слева, тёмная слива, мягкий розово-фиолетовый свет, стеклянный зайчик, отсутствие агрессивных разделителей. Сайт отдельно: hero, превью, преимущества, FAQ; не вставлять скриншот вместо сайта или интерфейса.

## Архитектурное решение
Предпочтение — Tauri 2 + Svelte 5 strict TypeScript + Rust + SQLite. Прототип HTML/CSS/ESM и Python read-only CLI — начальный независимый этап проверки, не технологический выбор shipping runtime. Перенести проверенные контракты/тесты в Rust, а UI в Svelte.
Modrinth App и UI распространяются GPL-3.0-only, а их бренд и изображения отдельно исключены из разрешения. [COPYING](https://github.com/modrinth/code/blob/main/apps/app/COPYING.md). Нельзя обещать закрытый производный клиент на основе GPL без анализа условий распространения. Если владелец выбирает GPL/fork — зафиксировать конкретный commit, получить соответствующий исходный код, собрать лицензии и notices, удалить оригинальный бренд и ID, обеспечить пользователю право на изменённый исходник. Не использовать чужие Microsoft Client ID и CurseForge API key. До выбора лицензии — собственные адаптеры, независимая UI и тестовый прототип; не импортировать GPL-реализацию.
Modrinth public API: [official](https://docs.modrinth.com/api/), версионные запросы, application-specific User-Agent, cache/429, request cancellation, не доверять HTML/URLs из API. [Формат mrpack](https://support.modrinth.com/en/articles/8802351-modrinth-modpack-format-mrpack). CurseForge отдельный официально одобренный third-party provider; [заявка в документации](https://docs.curseforge.com/rest-api/). Проверять `allowModDistribution`, `isAvailable` и выданный URL; при отказе только предложить официальный сайт. Никаких CDN-предположений, обхода запрета распространения или чужих ключей.
Microsoft desktop [system browser + PKCE](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-acquire-token-interactive); Minecraft Java Game Service API approval отдельно. Официальная страница [Minecraft API review](https://help.minecraft.net/hc/en-us/articles/16254801392141-New-Java-Edition-Game-Service-API-Review-or-Application-Process) в текущей выдаче показывает только навигацию; текущий маршрут подачи заявки не подтверждён. Нужен собственный одобренный идентификатор и отдельная реальная проверка доступа; регистрацию не производили. Local nickname не лицензия. Офлайн solo исключительно ранее авторизованный владелец по допустимому режиму и подтверждённой идентичности, без имитации лицензии; запрет launch до проверенного native entitlement path.
Профиль скинов: официально подтверждённый UUID, nickname, texture ID, model Classic/Slim и owned capes. Разделяй кэш по UUID, отменяй предыдущие запросы при смене, не показывай старый профиль; чтение и изменение только через одобренные Minecraft Services операции. На 403 предоставить экспорт PNG и официальный профиль, не применять изменения молча при восстановлении сети. Данные UI не доказывают лицензию. Редактор: локальный 64×64 PNG, безопасный декодер, 64×32 legacy преобразование, UV/слои, пипетка, undo/redo, симметрия; 3D визуализация с nearest, независимые черновики, до подтверждения нет записи в профиль. API записи не проверен.

## Карта будущего репозитория и зоны владения
- `src/lib/design`: tokens, motion controller, i18n ru, a11y, reusable controls; `src/routes`: 12 экранов.
- `src/lib/bridge`: типы команды, события, error; никакого raw shell/fs или токенов в WebView.
- `src-tauri/src/core/instances`: stable UUID, gameDir отдельный, DB migrations; manifest, lock, atomic swap, journal/rollback; backup и explicit deletion worlds. `core/cache`: content-addressed immutable SHA, quotas.
- `src-tauri/src/core/launcher`: official metadata, loader-specific resolver, OS/arch rules, Java runtime, process structured args/no shell, session logging secret redaction. Vanilla/Fabric first; Quilt/Forge/NeoForge next.
- `src-tauri/src/providers/modrinth`, `curseforge`: HTTP adapter, scope, rate budget, cancellable search/download, pinned content, recursion/dedup/version/side validation and explicit dependencies; never claim all conflict detection.
- `src-tauri/src/core/import_export`: parser from this stage, bounded ZIP decompression streamed, reject Windows paths and collisions, no links/reparse, safe redirects including per-hop allowlist, exclusive staging and full hash verification before atomic commit; separate permission to install executable mods. Export excludes saves/settings/logs/servers/tokens by default and verifies rights.
- `src-tauri/src/accounts`: PKCE/state/loopback; Windows protected credential store; own client only, game ownership/profiles and verified permission; cancellation, safe lifetime, offline preparation. Never logs tokens/refresh or persists plaintext.
- `src-tauri/src/skin`/ `src/lib/skin-editor`: image bounds, actual UV and skins/capes, preview vs confirmed, independently report partial result. `src-tauri/capabilities`: least privilege; CSP, no telemetry by default; signed updates only. `docs/`, `tests/`, `website/`, `ci/` independent. Do not publish GitHub or production.
- Suggested agent ownership when more capacity: UI/visual, core/runtime, provider + pack, auth profile, platform + CI, skin editor, independent QA; interface contracts first and isolated branches.

## IPC contract draft (not implemented)
Frontend request commands typed by explicit operation; Rust validates every argument and uses application-internal IDs rather than arbitrary paths. File picker returns native handles.
- `instances.list()`, `instances.createDraft({displayName,gameVersion,loader,loaderVersion})`, `instances.rename({instanceId,name})`, `instances.removePreview({instanceId})`, `instances.removeConfirmed({instanceId,confirmationId})`.
- `packs.inspect({selectedFileHandle}) -> ImportPreview {id,digest,format,loaders,downloads,overrides,optional,executableFiles,warnings}`; `packs.commit({previewId,selectedOptional,acknowledgedExecutables}) -> jobId`; `packs.exportPreview({instanceId,includeFlags})`, `packs.exportConfirmed({previewId,saveHandle})`.
- `catalog.search({provider,type,query,filters,cursor,requestId})`, `catalog.project({provider,projectId})`, `content.plan({instanceId,projectId,versionId})`, `content.commit({planId})`, `content.removePreview({instanceId,contentId})`.
- `jobs.list()`, `jobs.pause({jobId})`, `jobs.resume({jobId})`, `jobs.cancel({jobId})`. `JobProgress {jobId,instanceId,phase,completedBytes,totalBytes,rate,currentFileDisplay,sequence}` events limited and redacted, ignore stale sequence.
- `java.inspect({fileHandle})`, `runtime.prepare({instanceId})`, `launch.prepareOffline({instanceId,accountId})`, `launch.start({instanceId,accountId,mode})`, `launch.stop({processId})`. No user-supplied arbitrary executable or raw launch args; JVM overrides validated, redacted process logs.
- `accounts.beginMicrosoft()`, `accounts.cancel({attemptId})`, `accounts.list()`, `accounts.logout({accountId})`, `accounts.localDraft({nickname})`. UI receives safe profile metadata only. No caller-settable entitlement flag.
- `skins.readProfile({accountId,requestId})`, `skins.importDraft({selectedFileHandle,variant})`, `skins.applyPreview({accountId,draftId,capeId|null})`, `skins.applyConfirmed({previewId})`. `profileVerified` and `profileCachedAt` distinct; no unapproved mutation.
- Error tagged `{code,operation,message,retryable,requestId}`, codes VALIDATION, OFFLINE, RATE_LIMITED, AUTH_REQUIRED, REGISTRATION_REQUIRED, ENTITLEMENT_UNKNOWN, NOT_OWNED, ACCESS_DENIED, INCOMPATIBLE, UNSAFE_ARCHIVE, HASH_MISMATCH, INSUFFICIENT_SPACE, CANCELLED, LOCKED, IO, NOT_IMPLEMENTED; no secret details.

## Work phases / acceptance
0. Exact prompt + refs + license gates; practical first validation and UI. Current milestone.
1. Rust/Tauri/Svelte skeleton + SQLite transactional isolated profiles, migration tests; signed update/installer baseline later.
2. Vanilla metadata/Java/rules/process with synthetic fixtures, robust bounded queue; provider license gate.
3. Modrinth real catalog read-only, pack parser port/read-only test, staged verified downloads/import/export, explicit mod consent, offline preparation.
4. Microsoft own client ID permission and real controlled auth/entitlement (blocked until approved); Vanilla and Fabric clean Windows launch; prepared offline: disconnect after legitimate online launch, reopen same synthetic world.
5. Other supported loader adapters + official CurseForge authorized key direct distribution only.
6. Skin/cape/profile local editor and actual permitted operation; privacy and account-switch test. Windows UI with 12 screens, 4 resolutions × scales, keyboard/reduced-motion, actual 60/120/165 Hz p95 trace (not simulated). Native end-to-end acceptance, reproducible CI, installer SHA256 and manual directions. Real credentials/purchase/installation outside this initial assignment.
7. Separate marketing site following reference; no fake release/download, no publishing pending permission. 
Completion gates: Windows clean build & install test, official auth and entitlement, actual Fabric run/reopen after network off, .mrpack round trip with Modrinth App, disk interruptions and cancellation, Korean/Cyrillic/space paths/Windows reserved names, skin switching and rollback, security reviews/dependency provenance, visual comparison, signed updater and recovery. All currently unverified unless listed below.

## Actual evidence
- `planner.py`: Python read-only CLI preview. It checks ZIP/index boundaries / paths / file env / explicit source hosts / declared hashes / sizes / layered client plan. No download/hash validation of payload itself, decompression of overrides, actual installation, extraction, signature checks or redirects performed. Install must still implement streamed limits, reparse protection, hash/size checks, disk atomicity/rollback and actual content confirmation.
- Exact FEEL × Bunnii old full archive `b2f9552c730d51bf2573e38b0610fb2ed291db2948469d8a47a564b7db4da2e2` read through the prototype CLI: 294 required/0 optional/0 unsupported client, 219 overrides, 513 final planned paths, 171 executable mod JAR paths, 715,697,829 declared download bytes, 26.3 Fabric 0.20.1; no file downloaded/extracted.
- 14 Python tests ran via stdin against exact source; PASS. 6 Node tests via stdin against state model; PASS. These test portable logic, not actual Windows. Browser preview actual entry still needs local render/smoke from writable environment; source logic has no live data or native launching. No dependencies installed. 
- Browser UI source is actual proof-of-concept of creation, local profile, navigation, appearance controls; it does not use reference screenshots. Every blocked screen explicitly states status. Only browser local draft metadata persisted, no account secrets. Native app required for all game, provider, installation, 3D and account functionality. Motion profile currently simple transform transitions, not full spring or 165-Hz work. No full references match claim.
- To materialize, read shared JSON file map and write UTF-8 files under new folder. Run `python -m unittest -v test_planner.py`, `node --test preview/instance.test.mjs`, `python -m http.server 8765 --bind 127.0.0.1 --directory preview`. Open loopback; no external network loaded.

## Сайт проекта

[Официальный сайт Lumi](https://sh1kami.github.io/Lumi/) · [исходники сайта](https://github.com/Sh1kami/Lumi/tree/gh-pages).

[Предварительный исходный релиз v0.1.0-dev-preview.1](https://github.com/Sh1kami/Lumi/releases/tag/v0.1.0-dev-preview.1) · [исходный ZIP](https://github.com/Sh1kami/Lumi/archive/refs/tags/v0.1.0-dev-preview.1.zip) (не установщик).

## Текущий этап разработки

[Stage 7: пользовательский доступ к публичным метаданным Minecraft и Modrinth](docs/STAGE7_PUBLIC_METADATA.md). Сеть отключена по умолчанию; реальные игровые загрузки, авторизация и запуск не реализованы.

[Stage 8: безопасный кеш проверенных загрузок](docs/STAGE8_VERIFIED_CACHE.md) — внутренний источник, без реальной загрузки игры и готовой кнопки установки.


[Stage 9: постоянное подтверждение плана и очередь подготовки файлов](docs/STAGE9_DURABLE_DOWNLOAD_JOBS.md). 216 Python + 6 Node тестов прошли локально; реальный сетевой транспорт и запуск игры по-прежнему отключены в приложении.

[Stage 10: версия, поддержка, обратная связь и защита обновлений](docs/STAGE10_ABOUT_UPDATES.md). Проверено 250 Python и 6 Node тестов; на тот момент сайт был закрыт; подписанный Windows-релиз пока недоступен, установка обновлений отключена.

[Stage 11: явное подключение загрузок Modrinth](docs/STAGE11_PUBLIC_DOWNLOAD_TRANSPORT.md). 258 Python и 6 Node тестов прошли; опциональный сетевой транспорт выключен по умолчанию. Реальные скачивания и запуск Minecraft ещё не проверялись.

[Stage 12: границы установки на Windows](docs/STAGE12_WINDOWS_STAGING_BOUNDARY.md). 272 Python и 6 Node тестов прошли; подготовлена проверка путей, реальная нативная установка ещё не реализована.

[Stage 13: переработка локального интерфейса](docs/STAGE13_APP_VISUAL.md). 275 Python и 6 Node тестов, четыре реальных браузерных сценария (320/430/800/1440 px) прошли. Темы, навигация, локальные сборки и импорт проверены на синтетических данных; нативный Windows-инсталлятор и запуск игры пока не готовы.
