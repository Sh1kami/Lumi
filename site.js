const screens=Object.freeze({
 home:Object.freeze({image:"screens/home.webp",alt:"Главная страница работающего локального прототипа Lumi",title:"Главная / локальная библиотека",description:"Создание черновиков и проверка архивов .mrpack."}),
 library:Object.freeze({image:"screens/library.webp",alt:"Раздел библиотеки сборок локального прототипа Lumi",title:"Мои сборки / реальные локальные черновики",description:"Имена, версии и загрузчики сохраняются в локальной базе."}),
 catalog:Object.freeze({image:"screens/catalog.webp",alt:"Каталог публичных метаданных Modrinth в локальном прототипе Lumi",title:"Каталог / Modrinth",description:"Явное разрешение для публичных запросов; по умолчанию сеть отключена."}),
 settings:Object.freeze({image:"screens/settings.webp",alt:"Настройки локального прототипа Lumi",title:"Настройки / статус ядра",description:"Версия, ссылки проекта и честное состояние неподключённых функций."})
});
const buttons=[...document.querySelectorAll("button[data-screen]")];
const image=document.getElementById("product-image");
const viewer=document.getElementById("viewer");
const viewerImage=document.getElementById("viewer-image");
const zoom=document.getElementById("zoom");
let selected="home";
function selectScreen(name,focus=false){
 if(!Object.hasOwn(screens,name))return;
 selected=name;
 const screen=screens[name];
 for(const button of buttons)button.setAttribute("aria-pressed",String(button.dataset.screen===name));
 image.alt=screen.alt;image.src=screen.image;
 document.getElementById("shot-title").textContent=screen.title;
 document.getElementById("shot-description").textContent=screen.description;
 if(focus)buttons.find(button=>button.dataset.screen===name)?.focus();
}
for(const button of buttons){
 button.addEventListener("click",()=>selectScreen(button.dataset.screen));
 button.addEventListener("keydown",event=>{
  const i=buttons.indexOf(button);
  let next;
  if(event.key==="ArrowRight")next=(i+1)%buttons.length;
  else if(event.key==="ArrowLeft")next=(i+buttons.length-1)%buttons.length;
  else if(event.key==="Home")next=0;
  else if(event.key==="End")next=buttons.length-1;
  else return;
  event.preventDefault();selectScreen(buttons[next].dataset.screen,true);
 });
}
for(const link of document.querySelectorAll("[data-open-screen]"))link.addEventListener("click",()=>selectScreen(link.dataset.openScreen));
if(typeof viewer.showModal==="function"){
 zoom.addEventListener("click",()=>{
  const screen=screens[selected];viewerImage.alt=screen.alt;viewerImage.src=screen.image;
  viewer.showModal();
 });
 document.getElementById("close-viewer").addEventListener("click",()=>viewer.close());
 viewer.addEventListener("close",()=>{viewerImage.removeAttribute("src");zoom.focus({preventScroll:true});});
 viewer.addEventListener("click",event=>{if(event.target===viewer)viewer.close();});
}else zoom.hidden=true;
