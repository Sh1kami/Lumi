const $=s=>document.querySelector(s);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(cls)n.className=cls;return n};
const but=(text,action,primary=false)=>{const b=el("button",text,primary?"primary":"");b.type="button";b.addEventListener("click",action);return b};
const titles={home:"Главная",library:"Мои сборки",catalog:"Каталог",downloads:"Загрузки",profile:"Аккаунты",settings:"Настройки"};
const stateNames={"draft":"Черновик","staging":"Подготовка файлов","content-staged-only":"Файлы подготовлены","failed":"Ошибка подготовки","recovery-required":"Требуется восстановление","committed":"Файлы подготовлены","cancelled":"Отменено"};
const params=new URLSearchParams(location.hash.slice(1));
let token=params.get("session")||"";
if(!/^[A-Za-z0-9_-]{43}$/.test(token))token="";
history.replaceState(null,"",location.pathname); // never persist the bootstrap token
let current="home", state=null, selected=null, preview=null, busy=false;
let prepared=null,chosenOptional=new Set(),cacheBusy=false,pollTimer=null;
let catalogResult=null,catalogDetail=null,catalogVersions=null,mcVersions=null,publicBusy=false;
let filters={query:"",project_type:"mod",game_version:null,loader:null};
const messages={SESSION_EXPIRED:"Сессия истекла. Откройте новую приватную ссылку из локальной программы.",SESSION_REQUIRED:"Нужна приватная ссылка локального приложения.",NATIVE_PICKER_UNAVAILABLE:"Нативное окно выбора файла недоступно в этой среде.",REQUEST_REJECTED:"Данные или архив отклонены проверкой.",LOCAL_OPERATION_FAILED:"Локальная операция не завершилась.",PUBLIC_METADATA_DISABLED:"Публичные запросы отключены.",RATE_LIMITED:"Достигнут лимит запросов. Попробуйте позже.",NETWORK_UNAVAILABLE:"Официальный источник сейчас недоступен.",PROVIDER_UNAVAILABLE:"Официальный источник сейчас недоступен.",REQUEST_TIMEOUT:"Источник не ответил вовремя.",INVALID_METADATA:"Ответ источника не прошёл проверку.",NOT_FOUND:"Проект или версия не найдены."};
const notify=t=>$("#notice").textContent=t;
function panel(title,note){const p=el("article",undefined,"surface");p.append(el("h2",title));if(note)p.append(el("p",note));return p}
async function api(path,method="GET",body){
 if(!token)throw Error(messages.SESSION_REQUIRED);
 const headers={"Authorization":"Bearer "+token};const options={method,headers,credentials:"omit",cache:"no-store",redirect:"error",mode:"same-origin"};
 if(body!==undefined){headers["Content-Type"]="application/json";options.body=JSON.stringify(body)}
 const response=await fetch(path,options);
 const data=await response.json();
 if(!response.ok){if(response.status===401){token="";state=null;render()}throw Error(messages[data.error]||"Операция отклонена.")}
 return data;
}
async function refresh(){state=await api("/api/state");render();scheduleJobPoll()}
function scheduleJobPoll(){if(pollTimer!==null){clearTimeout(pollTimer);pollTimer=null}if(state?.active_cache_job&&token){pollTimer=setTimeout(()=>{pollTimer=null;refresh().catch(e=>notify(e.message))},750)}}
function navigate(view){if(!Object.hasOwn(titles,view))return;current=view;notify("");render()}
function create(){if(!state)return;$("#formError").textContent="";$("#create").showModal();$("#newForm input").focus()}
function card(i){const p=el("article",undefined,"instance-row");const glyph=el("span",({vanilla:"V",fabric:"F",quilt:"Q",forge:"FG",neoforge:"N"})[i.loader]||"?", "instance-icon");glyph.setAttribute("aria-hidden","true");const meta=el("div",undefined,"instance-meta");meta.append(el("strong",i.name),el("p",i.game_version+" · "+i.loader+(i.loader_version?" "+i.loader_version:"")));p.append(glyph,meta,el("span",stateNames[i.status]||"Неизвестное состояние","subtitle"),but("Открыть",()=>{selected=i.id;navigate("library")}));return p}
function list(){const g=el("div",undefined,"instance-list");for(const i of state.instances)g.append(card(i));return g}
function emptyPanel(title,note){const p=panel(title,note);p.classList.add("empty-state");return p}
function countItem(label,value){const p=el("div",undefined,"summary-item");p.append(el("small",label),el("strong",value));return p}
async function importPreview(){
 if(busy||!state)return;busy=true;notify("Ожидаем выбор .mrpack в нативном окне…");
 try{const data=await api("/api/import-preview","POST",{});if(data.status==="cancelled"){notify("Выбор отменён.");return}
 preview=data;prepared=null;chosenOptional.clear();navigate("library");notify("Архив проверен. Установка не выполнялась.");
 }catch(e){notify(e.message)}finally{busy=false}
}
function home(root){
 const hero=el("article",undefined,"hero"),copy=el("div",undefined,"hero-copy"),art=el("div",undefined,"hero-visual");art.setAttribute("aria-hidden","true");
 copy.append(el("p","ТВОЁ ПРОСТРАНСТВО","eyebrow"),el("h2","Собери свой мир"),el("p","Сборки, версии и архивы .mrpack — в одной локальной библиотеке.","lead"));
 const row=el("div",undefined,"row");row.append(but("Создать сборку",create,true),but("Импорт .mrpack",importPreview));copy.append(row,el("p","Локальный прототип · запуск Minecraft пока недоступен","hero-note"));hero.append(copy,art);root.append(hero);
 const strip=el("div",undefined,"summary-strip");strip.append(countItem("Всего сборок",state.instances.length),countItem("Черновики",state.instances.filter(i=>i.status==="draft").length),countItem("Файлы подготовлены",state.instances.filter(i=>i.status==="content-staged-only").length));root.append(strip);
 const heading=el("div",undefined,"section-head"),headingCopy=el("div");headingCopy.append(el("h2","Мои сборки"),el("p","Локальные записи сохраняются между запусками."));heading.append(headingCopy,but("Все сборки",()=>navigate("library")));root.append(heading,state.instances.length?list():emptyPanel("Библиотека пуста","Создайте черновик или проверьте архив."));
}
function library(root){const p=el("div",undefined,"toolbar"),copy=el("div");copy.append(el("h2","Ваша библиотека"),el("p","Управляйте локальными сборками. Установка Minecraft и запуск пока не подключены."));const row=el("div",undefined,"row");row.append(but("+ Создать",create,true),but("Проверить .mrpack",importPreview));p.append(copy,row);root.append(p,state.instances.length?list():emptyPanel("Нет сборок","Здесь появятся ваши локальные черновики."));
 const i=state.instances.find(x=>x.id===selected);if(i)root.append(panel(i.name,stateNames[i.status]+". Запуск и установка игры не подключены."));
 if(preview){const s=preview.summary,pv=panel(s.name,"Предварительная проверка завершена. Содержимое не запускалось.");
 pv.append(el("p","Версия: "+s.dependencies.minecraft+" · файлов для получения: "+s.required_downloads+" · overrides: "+s.overrides+" · исполняемых JAR: "+s.contains_executable_mods),
           el("p","SHA-256: "+preview.archive_sha256),el("p","Необязательные файлы: "+preview.optional_paths.length));
 for(const path of preview.optional_paths.slice(0,100)){const check=el("input");check.type="checkbox";check.checked=chosenOptional.has(path);check.onchange=()=>{if(check.checked)chosenOptional.add(path);else chosenOptional.delete(path);prepared=null;render()};const label=el("label",path);label.prepend(check);pv.append(label)}
 if(preview.optional_paths.length>100)pv.append(el("p","Первые 100 необязательных файлов доступны для выбора в этом прототипе; остальные не включаются автоматически."));
 pv.append(but("Подготовить точный план",async()=>{if(cacheBusy)return;cacheBusy=true;try{prepared=await api("/api/cache-plan","POST",{preview_id:preview.preview_id,selected_optional:[...chosenOptional]});render();notify("План проверен. Скачивание ещё не выполнялось.")}catch(e){notify(e.message)}finally{cacheBusy=false}},true));
 if(prepared){const p=panel("Подтверждение плана","Зафиксированы снимок архива, выбранные файлы, размеры и контрольные суммы.");
 p.append(el("p","Уникальных файлов: "+prepared.unique_files+" · байт: "+prepared.declared_total_bytes+" · требуют проверки источника: "+prepared.source_review_count),el("p","Отпечаток плана: "+prepared.fingerprint));
 if(!state.cache_jobs_enabled)p.append(el("p","Публичная загрузка отключена. План сохранён. Разрешите её при запуске локального прототипа, если хотите получать проверяемые файлы Modrinth."));
 else {const accepted=el("input"),download=el("input");accepted.type="checkbox";download.type="checkbox";const a=el("label","Понимаю, что моды содержат сторонний исполняемый код.");a.prepend(accepted);const d=el("label","Разрешаю запросы только к одобренным публичным источникам для этого плана.");d.prepend(download);
 const start=but("Подтвердить и подготовить файлы",async()=>{if(cacheBusy||!accepted.checked||!download.checked)return;cacheBusy=true;try{const result=await api("/api/cache-start","POST",{plan_id:prepared.plan_id,confirmation:prepared.confirmation,fingerprint:prepared.fingerprint,acknowledge_untrusted_content:true,allow_public_downloads:true});prepared=null;preview=null;chosenOptional.clear();await refresh();navigate("downloads");notify("Задание принято. Запуск игры недоступен.")}catch(e){notify(e.message)}finally{cacheBusy=false}},true);
 start.disabled=true;accepted.onchange=download.onchange=()=>{start.disabled=!(accepted.checked&&download.checked)};p.append(a,d,start)}
 p.append(but("Отменить план",async()=>{try{await api("/api/cache-plan-cancel","POST",{plan_id:prepared.plan_id,confirmation:prepared.confirmation});prepared=null;render();notify("План отменён.")}catch(e){notify(e.message)}}));pv.append(p)}
 pv.append(but("Закрыть предпросмотр",()=>{preview=null;prepared=null;chosenOptional.clear();render()}));root.append(pv)}
}
function profile(root){const p=panel("Аккаунт Minecraft Java","Microsoft и проверка лицензии не подключены. Локальный профиль не заменяет право на игру.");const input=el("input");input.value=state.profile?.nickname??"";input.placeholder="Локальный ник";input.maxLength=16;const label=el("label","Локальный ник");label.append(input);p.append(label,but("Сохранить локальный профиль",async()=>{try{await api("/api/local-profile","POST",{nickname:input.value});await refresh();notify("Профиль сохранён.")}catch(e){notify(e.message)}},true));root.append(p)}
function jobs(root){const p=panel("Локальная история подготовки","Реальные сохранённые задания. Проверка файлов не означает, что игра установлена или может запускаться.");
 const active=state.active_cache_job;
 if(active){const a=panel(active.phase==="staging"?"Атомарная подготовка сборки":"Получение проверяемых файлов",active.cancel_requested?"Запрошена отмена.":"Задание выполняется.");if(active.progress)a.append(el("p",active.progress.path+" · "+active.progress.completed_bytes+" / "+active.progress.total_bytes+" байт"));
 if(active.phase==="acquiring"&&!active.cancel_requested)a.append(but("Отменить",async()=>{try{await api("/api/cache-cancel","POST",{job_id:active.job_id});await refresh();notify("Отмена запрошена.")}catch(e){notify(e.message)}}));
 else if(active.phase==="staging")a.append(el("p","Финальная фиксация не прерывается, чтобы сохранить целостность."));p.append(a)}
 if(!state.jobs.length)p.append(el("p","Заданий нет."));else for(const job of state.jobs){const status=job.download_status==="cancelled"?"cancelled":job.status;p.append(el("p",stateNames[status]||"Неизвестное состояние"))};root.append(p)}
function selectField(caption,current,choices){
 const select=el("select");for(const [value,title] of choices){const o=el("option",title);o.value=value;select.append(o)}
 select.value=current??"";const label=el("label",caption);label.append(select);return {label,select}
}
async function publicAction(endpoint,body,apply){
 if(publicBusy)return;publicBusy=true;notify("Получаем публичные метаданные…");
 try{const data=await api(endpoint,"POST",body);apply(data);render();notify("Метаданные получены. Скачивание не выполнялось.");}
 catch(e){notify(e.message)}finally{publicBusy=false}
}
function catalog(root){
 if(!state.public_metadata_enabled){const p=el("article",undefined,"catalog-disabled");p.append(el("p","СЕТЕВОЙ РЕЖИМ / ВЫКЛЮЧЕН","eyebrow"),el("h2","Каталог Modrinth пока офлайн"),el("p","Публичные запросы отключены. Для просмотра проектов запустите локальное приложение с явным разрешением публичных метаданных. Никакие файлы не получаются автоматически."));root.append(p);return}
 const p=panel("Каталог Modrinth","Поиск публичных описаний и совместимых версий. Метаданные не являются установкой файлов.");
 const q=el("input");q.maxLength=100;q.value=filters.query;q.placeholder="Название проекта";
 const qLabel=el("label","Поиск");qLabel.append(q);
 const type=selectField("Тип проекта",filters.project_type,[["mod","Моды"],["modpack","Сборки"],["resourcepack","Ресурспаки"],["shader","Шейдеры"]]);
 const ver=el("input");ver.maxLength=80;ver.placeholder="Например 26.3";ver.value=filters.game_version??"";const verLabel=el("label","Версия Minecraft (необязательно)");verLabel.append(ver);
 const loader=selectField("Загрузчик (необязательно)",filters.loader,[["","Любой"],["fabric","Fabric"],["quilt","Quilt"],["forge","Forge"],["neoforge","NeoForge"],["minecraft","Minecraft"],["iris","Iris"],["optifine","OptiFine"]]);
 const fields=el("div",undefined,"field-grid");fields.append(qLabel,type.label,verLabel,loader.label,but("Поиск в Modrinth",()=>{filters={query:q.value,project_type:type.select.value,game_version:ver.value.trim()||null,loader:loader.select.value||null};
 publicAction("/api/catalog-search",filters,data=>{catalogResult=data;catalogDetail=null;catalogVersions=null})},true));p.append(fields);
 root.append(p);
 if(catalogResult){const list=panel("Найдено: "+catalogResult.total,"Показано до 20 результатов официального API.");if(!catalogResult.items.length)list.append(el("p","По заданным фильтрам ничего не найдено."));
 for(const item of catalogResult.items){const card=el("article",undefined,"catalog-result");card.append(el("h3",item.title),el("p",item.description));card.append(el("p","Автор: "+item.author+" · загрузок: "+item.downloads),but("Сведения о проекте",()=>publicAction("/api/catalog-project",{project:item.id},v=>{catalogDetail=v;catalogVersions=null})));list.append(card)}root.append(list)}
 if(catalogDetail){const d=panel(catalogDetail.title,catalogDetail.description);d.append(el("p","Лицензия: "+(catalogDetail.license??"не указана")),but("Совместимые версии",()=>publicAction("/api/catalog-versions",{project:catalogDetail.id,game_version:filters.game_version,loader:filters.loader},v=>catalogVersions=v)));root.append(d)}
 if(catalogVersions){const v=panel("Версии проекта","Только метаданные файлов. Установка недоступна.");if(!catalogVersions.versions.length)v.append(el("p","Нет подходящих версий."));for(const item of catalogVersions.versions)v.append(el("p",item.name+" · "+item.number+" · "+item.channel+" · файлов: "+item.file_count));root.append(v)}
}
function externalLink(label,url){
 const a=el("a",label);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a
}
function aboutPanel(root){
 const p=panel("О Lumi","Версия "+state.about.version+" · локальный исходный прототип. Windows-пакеты пока не выпущены.");
 const links=el("div",undefined,"settings-links");
 links.append(externalLink("Официальный сайт","https://sh1kami.github.io/Lumi/"),externalLink("GitHub","https://github.com/Sh1kami/Lumi"),externalLink("Релиз прототипа","https://github.com/Sh1kami/Lumi/releases/tag/v0.1.0-dev-preview.1"),externalLink("Исходный ZIP","https://github.com/Sh1kami/Lumi/archive/refs/tags/v0.1.0-dev-preview.1.zip"),externalLink("Все релизы","https://github.com/Sh1kami/Lumi/releases"),externalLink("Исходники сайта","https://github.com/Sh1kami/Lumi/tree/gh-pages"),externalLink("Сообщить об ошибке","https://github.com/Sh1kami/Lumi/issues/new?title=%5BBug%5D%20"),externalLink("Предложить идею","https://github.com/Sh1kami/Lumi/issues/new?title=%5BIdea%5D%20"));
 p.append(links,el("p","Сайт и исходники доступны публично. ZIP содержит исходный код, а не установщик Windows. Для отправки ошибки или идеи войдите в свой GitHub и подтвердите публикацию самостоятельно. Ссылки открываются только по нажатию."));
 if(!state.about.star_reminder_dismissed){const row=el("div",undefined,"star-row");row.append(el("span","Нравится Lumi? Поддержите проект звездой на GitHub."),externalLink("Открыть GitHub","https://github.com/Sh1kami/Lumi"),but("Не показывать",async()=>{try{state.about=await api("/api/star-dismiss","POST",{});render()}catch(e){notify(e.message)}}));p.append(row)}
 p.append(el("p","Автообновления отключены: нет утверждённого ключа подписи и подписанного установщика."),but("Проверить готовность обновлений",async()=>{try{await api("/api/update-check","POST",{});notify("Обновление недоступно: нет утверждённого подписанного пакета. Сеть не использовалась.")}catch(e){notify(e.message)}}));
 root.append(p)
}
function settings(root){aboutPanel(root);const columns=el("div",undefined,"settings-grid");const p=panel("Настройки ядра","Проверка Java, запуск Minecraft, память и Windows-интеграция пока недоступны.");columns.append(p);
 const m=panel("Версии Minecraft","Явный запрос к официальному публичному манифесту Mojang. Не скачивает игру.");
 if(state.public_metadata_enabled)m.append(but("Получить список версий",()=>publicAction("/api/minecraft-versions",{},v=>mcVersions=v),true));else m.append(el("p","Публичные запросы отключены."));
 if(mcVersions){m.append(el("p","Записей в источнике: "+mcVersions.count));const ul=el("ul");for(const item of mcVersions.versions.slice(0,20))ul.append(el("li",item.id+" · "+item.type));m.append(ul)}
 columns.append(m);root.append(columns)
}
function render(){for(const b of document.querySelectorAll("[data-view]")){if(b.dataset.view===current)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current")}$("#heading").textContent=titles[current];$("#rail-profile").textContent=state?.profile?.nickname||"Профиль не задан";const root=$("#viewport");root.replaceChildren();root.className="stack";
 if(!state){root.append(panel("Локальное подключение недоступно",token?"Подключаемся к базе приложения…":messages.SESSION_REQUIRED));return}
 if(current==="home")home(root);else if(current==="library")library(root);else if(current==="profile")profile(root);else if(current==="downloads")jobs(root);else if(current==="catalog")catalog(root);else settings(root)}
for(const b of document.querySelectorAll("[data-view]"))b.onclick=()=>navigate(b.dataset.view);
$("#newForm select").onchange=()=>{const input=$("#newForm input[name=loader_version]");input.disabled=$("#newForm select").value==="vanilla";if(input.disabled)input.value=""};
$("[data-cancel]").onclick=()=>$("#create").close();
$("#newForm").onsubmit=async e=>{e.preventDefault();const form=e.currentTarget;const submit=form.querySelector('button[type="submit"]');if(submit.disabled)return;submit.disabled=true;try{const values=Object.fromEntries(new FormData(form));values.loader_version??="";const item=await api("/api/drafts","POST",values);selected=item.id;form.reset();$("#newForm select").dispatchEvent(new Event("change"));$("#create").close();await refresh();navigate("library");notify("Черновик сохранён в локальной базе.");}catch(error){$("#formError").textContent=error.message}finally{submit.disabled=false}};
render();refresh().catch(e=>notify(e.message));
