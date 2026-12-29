const tabs=[...document.querySelectorAll("[role=tab]")];
function activate(name,focus=false){
 const selected=tabs.find(t=>t.dataset.tab===name);
 if(!selected)return;
 for(const tab of tabs){
  const active=tab===selected;
  tab.setAttribute("aria-selected",String(active));tab.tabIndex=active?0:-1;
  document.getElementById(tab.getAttribute("aria-controls")).hidden=!active;
 }
 if(focus)selected.focus();
}
for(const tab of tabs){
 tab.addEventListener("click",()=>activate(tab.dataset.tab));
 tab.addEventListener("keydown",event=>{
  const index=tabs.indexOf(tab);let next;
  if(event.key==="ArrowRight")next=(index+1)%tabs.length;
  else if(event.key==="ArrowLeft")next=(index+tabs.length-1)%tabs.length;
  else if(event.key==="Home")next=0;
  else if(event.key==="End")next=tabs.length-1;
  else return;
  event.preventDefault();activate(tabs[next].dataset.tab,true);
 });
}
for(const button of document.querySelectorAll("[data-open]"))button.addEventListener("click",()=>{
 activate(button.dataset.open,true);document.getElementById("preview").scrollIntoView({block:"start"});
});
