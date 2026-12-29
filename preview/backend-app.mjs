const $=s=>document.querySelector(s);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(cls)n.className=cls;return n};
const but=(text,action,primary=false)=>{const b=el("button",text,primary?"primary":"");b.type="button";b.addEventListener("click",action);return b};
const titles={home:"Главная",library:"Мои сборки",catalog:"Каталог",downloads:"Загрузки",profile:"Аккаунты",settings:"Настройки"};
const stateNames={"draft":"Черновик","staging":"Подготовка файлов","content-staged-only":"Файлы подготовлены","failed":"Ошибка подготовки","recovery-required":"Требуется восстановление","committed":"Файлы подготовлены"};
const params=new URLSearchParams(location.hash.slice(1));
let token=params.get("session")||"";
if(!/^[A-Za-z0-9_-]{43}$/.test(token))token="";
history.replaceState(null,"",location.pathname); // never persist the bootstrap token
let current="home", state=null, selected=null, preview=null, busy=false;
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
async function refresh(){state=await api("/api/state");render()}
function navigate(view){if(!Object.hasOwn(titles,view))return;current=view;notify("");render()}
function create(){if(!state)return;$("#formError").textContent="";$("#create").showModal();$("#newForm input").focus()}
function card(i){const p=el("article",undefined,"surface instance");p.append(el("strong",i.name),el("p",i.game_version+" · "+i.loader+(i.loader_version?" "+i.loader_version:"")),el("span",stateNames[i.status]||"Неизвестное состояние","subtitle"),but("Открыть",()=>{selected=i.id;navigate("library")}));return p}
function list(){const g=el("div",undefined,"grid");for(const i of state.instances)g.append(card(i));return g}
async function importPreview(){
 if(busy||!state)return;busy=true;notify("Ожидаем выбор .mrpack в нативном окне…");
 try{const data=await api("/api/import-preview","POST",{});if(data.status==="cancelled"){notify("Выбор отменён.");return}
 preview=data;navigate("library");notify("Архив проверен. Установка не выполнялась.");
 }catch(e){notify(e.message)}finally{busy=false}
}
function home(root){const h=panel("Собери свой мир","Локальные сборки и предварительная проверка .mrpack действительно подключены к базе приложения. Запуск игры пока недоступен.");h.classList.add("hero");const row=el("div",undefined,"row");row.append(but("Создать сборку",create,true),but("Импорт .mrpack",importPreview));h.append(row);root.append(h,el("h2","Мои сборки","panelTitle"));root.append(state.instances.length?list():panel("Библиотека пуста","Создайте черновик или проверьте архив. Локальные записи сохраняются между запусками."))}
function library(root){const p=panel("Мои сборки","Реальные локальные записи из базы приложения. Каждый профиль пока доступен только для управления.");const row=el("div",undefined,"row");row.append(but("+ Создать",create,true),but("Проверить .mrpack",importPreview));p.append(row);root.append(p,state.instances.length?list():panel("Нет сборок","Здесь появятся ваши локальные черновики."));
 const i=state.instances.find(x=>x.id===selected);if(i)root.append(panel(i.name,stateNames[i.status]+". Запуск и установка игры не подключены."));
 if(preview){const s=preview.summary,pv=panel(s.name,"Предварительная проверка завершена. Установка не выполнялась.");
 pv.append(el("p","Версия: "+s.dependencies.minecraft+" · файлов для получения: "+s.required_downloads+" · overrides: "+s.overrides+" · исполняемых JAR: "+s.contains_executable_mods),
           el("p","SHA-256: "+preview.archive_sha256),el("p","Необязательные файлы: "+preview.optional_paths.length));
 if(preview.optional_paths.length){const ul=el("ul");for(const path of preview.optional_paths.slice(0,20))ul.append(el("li",path));pv.append(ul);if(preview.optional_paths.length>20)pv.append(el("p","Показаны первые 20."))}
 pv.append(el("p","Подтверждение установки не доступно в этом интерфейсе. Содержимое не запускалось."),but("Закрыть предпросмотр",()=>{preview=null;render()}));root.append(pv)}
}
function profile(root){const p=panel("Аккаунт Minecraft Java","Microsoft и проверка лицензии не подключены. Локальный профиль не заменяет право на игру.");const input=el("input");input.value=state.profile?.nickname??"";input.placeholder="Локальный ник";input.maxLength=16;const label=el("label","Локальный ник");label.append(input);p.append(label,but("Сохранить локальный профиль",async()=>{try{await api("/api/local-profile","POST",{nickname:input.value});await refresh();notify("Профиль сохранён.")}catch(e){notify(e.message)}},true));root.append(p)}
function jobs(root){const p=panel("Локальная история подготовки","Показываются реальные сохранённые задания приложения. Сетевой загрузчик и управление очередью пока не подключены.");if(!state.jobs.length)p.append(el("p","Заданий нет."));else for(const job of state.jobs){p.append(el("p",stateNames[job.status]||"Неизвестное состояние"))};root.append(p)}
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
 const p=panel("Каталог Modrinth","Только публичные описания, совместимость и версии. Никакие файлы не скачиваются; изображения и внешние ссылки не открываются автоматически.");
 if(!state.public_metadata_enabled){p.append(el("p","Публичные запросы отключены. Для проверяемого локального режима запустите приложение с явным разрешением публичных метаданных."));root.append(p);return}
 const q=el("input");q.maxLength=100;q.value=filters.query;q.placeholder="Название проекта";
 const qLabel=el("label","Поиск");qLabel.append(q);
 const type=selectField("Тип проекта",filters.project_type,[["mod","Моды"],["modpack","Сборки"],["resourcepack","Ресурспаки"],["shader","Шейдеры"]]);
 const ver=el("input");ver.maxLength=80;ver.placeholder="Например 26.3";ver.value=filters.game_version??"";const verLabel=el("label","Версия Minecraft (необязательно)");verLabel.append(ver);
 const loader=selectField("Загрузчик (необязательно)",filters.loader,[["","Любой"],["fabric","Fabric"],["quilt","Quilt"],["forge","Forge"],["neoforge","NeoForge"],["minecraft","Minecraft"],["iris","Iris"],["optifine","OptiFine"]]);
 p.append(qLabel,type.label,verLabel,loader.label,but("Поиск в Modrinth",()=>{filters={query:q.value,project_type:type.select.value,game_version:ver.value.trim()||null,loader:loader.select.value||null};
 publicAction("/api/catalog-search",filters,data=>{catalogResult=data;catalogDetail=null;catalogVersions=null})},true));
 root.append(p);
 if(catalogResult){const list=panel("Найдено: "+catalogResult.total,"Показано до 20 результатов официального API.");if(!catalogResult.items.length)list.append(el("p","По заданным фильтрам ничего не найдено."));
 for(const item of catalogResult.items){const card=panel(item.title,item.description);card.append(el("p","Автор: "+item.author+" · загрузок: "+item.downloads),but("Сведения о проекте",()=>publicAction("/api/catalog-project",{project:item.id},v=>{catalogDetail=v;catalogVersions=null})));list.append(card)}root.append(list)}
 if(catalogDetail){const d=panel(catalogDetail.title,catalogDetail.description);d.append(el("p","Лицензия: "+(catalogDetail.license??"не указана")),but("Совместимые версии",()=>publicAction("/api/catalog-versions",{project:catalogDetail.id,game_version:filters.game_version,loader:filters.loader},v=>catalogVersions=v)));root.append(d)}
 if(catalogVersions){const v=panel("Версии проекта","Только метаданные файлов. Установка недоступна.");if(!catalogVersions.versions.length)v.append(el("p","Нет подходящих версий."));for(const item of catalogVersions.versions)v.append(el("p",item.name+" · "+item.number+" · "+item.channel+" · файлов: "+item.file_count));root.append(v)}
}
function settings(root){const p=panel("Настройки ядра","Проверка Java, запуск Minecraft, память и Windows-интеграция пока недоступны.");root.append(p);
 const m=panel("Версии Minecraft","Явный запрос к официальному публичному манифесту Mojang. Не скачивает игру.");
 if(state.public_metadata_enabled)m.append(but("Получить список версий",()=>publicAction("/api/minecraft-versions",{},v=>mcVersions=v),true));else m.append(el("p","Публичные запросы отключены."));
 if(mcVersions){m.append(el("p","Записей в источнике: "+mcVersions.count));const ul=el("ul");for(const item of mcVersions.versions.slice(0,20))ul.append(el("li",item.id+" · "+item.type));m.append(ul)}
 root.append(m)
}
function render(){for(const b of document.querySelectorAll("[data-view]")){if(b.dataset.view===current)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current")}$("#heading").textContent=titles[current];const root=$("#viewport");root.replaceChildren();root.className="stack";
 if(!state){root.append(panel("Локальное подключение недоступно",token?"Подключаемся к базе приложения…":messages.SESSION_REQUIRED));return}
 if(current==="home")home(root);else if(current==="library")library(root);else if(current==="profile")profile(root);else if(current==="downloads")jobs(root);else if(current==="catalog")catalog(root);else settings(root)}
for(const b of document.querySelectorAll("[data-view]"))b.onclick=()=>navigate(b.dataset.view);
$("#newForm select").onchange=()=>{const input=$("#newForm input[name=loader_version]");input.disabled=$("#newForm select").value==="vanilla";if(input.disabled)input.value=""};
$("[data-cancel]").onclick=()=>$("#create").close();
$("#newForm").onsubmit=async e=>{e.preventDefault();const form=e.currentTarget;const submit=form.querySelector('button[type="submit"]');if(submit.disabled)return;submit.disabled=true;try{const values=Object.fromEntries(new FormData(form));values.loader_version??="";const item=await api("/api/drafts","POST",values);selected=item.id;form.reset();$("#newForm select").dispatchEvent(new Event("change"));$("#create").close();await refresh();navigate("library");notify("Черновик сохранён в локальной базе.");}catch(error){$("#formError").textContent=error.message}finally{submit.disabled=false}};
render();refresh().catch(e=>notify(e.message));
