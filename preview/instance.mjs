/** Local prototype state. No game execution or account tokens. */
export const BRAND = Object.freeze({name:"Lumi", appId:"dev.lumi.launcher", storageKey:"lumi-preview-v1"});
export const LOADERS = Object.freeze(["vanilla","fabric","quilt","forge","neoforge"]);
export function draftInstance(input, uuid = () => crypto.randomUUID()) {
  const name = String(input?.name ?? "").trim();
  const gameVersion = String(input?.gameVersion ?? "").trim();
  const loader = String(input?.loader ?? "");
  const loaderVersion = String(input?.loaderVersion ?? "").trim();
  if (!name || name.length > 80 || /[\u0000-\u001f]/u.test(name)) throw Error("Некорректное название");
  if (!/^[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,63}$/u.test(gameVersion)) throw Error("Укажите версию из каталога при установке");
  if (!LOADERS.includes(loader)) throw Error("Неизвестный загрузчик");
  if (loader !== "vanilla" && !/^[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,63}$/u.test(loaderVersion)) throw Error("Укажите версию загрузчика для черновика");
  if (loader === "vanilla" && loaderVersion) throw Error("Vanilla не имеет версии загрузчика");
  const id = uuid();
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) throw Error("Некорректный идентификатор");
  return {id,name,gameVersion,loader,loaderVersion,status:"draft",createdAt:new Date().toISOString()};
}
export function localProfile(name) {
  const nickname=String(name??"").trim();
  if(!/^[a-zA-Z0-9_]{3,16}$/.test(nickname)) throw Error("Ник: 3–16 латинских букв, цифр или _");
  return {kind:"local",nickname,entitlement:"unverified",capabilities:["manage-library"]};
}
export function readiness(instance, profile) {
  // This UI model cannot create entitlement proofs or perform launch.
  if (!instance) return {ready:false,reason:"Выберите сборку"};
  if (instance.status==="draft") return {ready:false,reason:"Черновик не установлен"};
  if (!profile || profile.kind==="local") return {ready:false,reason:"Нужен подтверждённый Minecraft-профиль"};
  return {ready:false,reason:"Проверка лицензии и файлов доступна только после подключения нативного ядра"};
}
export function appearance(input={}) {
  const bounded=(n,min,max)=> {const v=Number(n);return Number.isFinite(v)? Math.max(min,Math.min(max,v)):min};
  return {blur:bounded(input.blur??18,0,40),opacity:bounded(input.opacity??65,0,100),
    strength:bounded(input.strength??70,0,100),motion:["off","soft","jelly"].includes(input.motion)?input.motion:"soft",
    accent:/^#[0-9a-f]{6}$/i.test(input.accent??"")?input.accent:"#d976cc"};
}
export function createState(){return {instances:[],profile:null,appearance:appearance()};}
export function restoreState(raw) {
  const empty=createState();if(!raw) return empty;
  try{
    const value=JSON.parse(raw);const seen=new Set();
    const instances=Array.isArray(value.instances)?value.instances.slice(0,100).flatMap(x=>{
      try {const i=draftInstance(x,()=>x.id);if(seen.has(i.id))return [];seen.add(i.id);return [i]}catch{return []}
    }):[];
    let profile=null;try{if(value.profile?.kind==="local")profile=localProfile(value.profile.nickname)}catch{}
    return {instances,profile,appearance:appearance(value.appearance??{})};
  }catch{return empty}
}
