"""Actual authenticated Linux app visual/interaction regression; synthetic fixtures only."""
import hashlib
import io
import os
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import zipfile

from playwright.sync_api import sync_playwright
import backend
import loopback

WIDTHS=(1440,430,800,320)
GEOMETRY="""() => {
 const selectors=['.shell','.rail','main','.topline','#viewport','.hero','.hero-visual','.summary-strip','.instance-list','.instance-row','.toolbar','.surface','.settings-grid','.settings-links','.field-grid','button','a','input','select','dialog[open]'];
 const visible=[...document.querySelectorAll(selectors.join(','))].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden');
 return {root:document.documentElement.scrollWidth,body:document.body.scrollWidth,width:innerWidth,
 spills:visible.map(e=>({name:e.tagName+'.'+String(e.className),left:e.getBoundingClientRect().left,right:e.getBoundingClientRect().right})).filter(r=>r.left<-.75||r.right>innerWidth+.75)};
}"""
def check(page,width,label):
    result=page.evaluate(GEOMETRY)
    assert result["root"]<=width and result["body"]<=width and not result["spills"],(width,label,result)

def fixture(path):
    data=b"synthetic only"
    index={"formatVersion":1,"game":"minecraft","name":"Синтетическая сборка","versionId":"1","dependencies":{"minecraft":"26.3"},
           "files":[{"path":"mods/synthetic.jar","fileSize":len(data),"hashes":{"sha1":hashlib.sha1(data).hexdigest(),"sha512":hashlib.sha512(data).hexdigest()},"downloads":["https://cdn.modrinth.com/data/AbCd1234/versions/V1234abc/synthetic.jar"]}]}
    with zipfile.ZipFile(path,"w") as z:z.writestr("modrinth.index.json",json.dumps(index));z.writestr("overrides/config/synthetic.txt","fixture")

def run(output=None):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)/"app";root.mkdir(mode=0o700)
        pack=Path(tmp)/"synthetic.mrpack";fixture(pack)
        ready=queue.Queue()
        def serve():
            try:
                with backend.Backend(root) as app:
                    app.create_draft(name="Пример Fabric",game_version="26.3",loader="fabric",loader_version="0.20.1")
                    app.create_draft(name="Пример Vanilla",game_version="26.3",loader="vanilla",loader_version="")
                    app.save_local_profile("ExamplePlayer")
                    with loopback.LocalServer(app,picker=lambda:pack) as server:
                        ready.put(server);server.serve_forever(poll_interval=.04)
            except BaseException as e:ready.put(e)
        thread=threading.Thread(target=serve,daemon=True);thread.start();server=ready.get(timeout=10)
        if isinstance(server,BaseException):raise server
        origin=server.origin+"/"
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(executable_path=os.environ.get("LUMI_CHROMIUM_EXECUTABLE","/usr/bin/chromium"),headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
                try:
                    for width in WIDTHS:
                        page=browser.new_page(viewport={"width":width,"height":900},device_scale_factor=1,reduced_motion="reduce")
                        page.route("**/*",lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
                        errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                        page.goto(server.bootstrap_url,wait_until="domcontentloaded")
                        page.get_by_text("Пример Fabric",exact=True).wait_for(timeout=8000)
                        assert "#session=" not in page.url
                        assert page.locator(".rail-profile").count()==0 # profile is text, not a new remote control
                        assert page.locator("#rail-profile").inner_text()=="ExamplePlayer"
                        for view,title in (("home","Главная"),("library","Мои сборки"),("catalog","Каталог"),("downloads","Загрузки"),("profile","Аккаунты"),("settings","Настройки")):
                            page.locator(f'nav button[data-view="{view}"]').click()
                            assert page.locator("#heading").inner_text()==title
                            check(page,width,view)
                            if view=="home":
                                assert page.locator(".summary-strip .summary-item").count()==3
                                art=page.locator(".hero-visual").evaluate("""(e)=>{
                                  const hero=e.closest(".hero").getBoundingClientRect(), r=e.getBoundingClientRect(), copy=e.previousElementSibling.getBoundingClientRect();
                                  const before=getComputedStyle(e,"::before"), after=getComputedStyle(e,"::after");
                                  return {ratio:r.width/r.height, position:getComputedStyle(e).position,
                                    art:[r.left,r.top,r.right,r.bottom,r.width,r.height], hero:[hero.left,hero.top,hero.right,hero.bottom,hero.width,hero.height],
                                    copy:[copy.bottom], ambient:before.backgroundImage, blur:before.filter, foreground:after.backgroundImage, size:after.backgroundSize,
                                    mask:after.maskImage, webkitMask:after.webkitMaskImage};
                                }""")
                                assert "hero.webp" in art["ambient"] and "hero.webp" in art["foreground"],art
                                assert "blur(" in art["blur"],art
                                assert max((art["mask"] or "").count("linear-gradient"),(art["webkitMask"] or "").count("linear-gradient"),art["foreground"].count("linear-gradient"))>=2,art
                                if width<=900:
                                    assert art["position"]=="relative" and abs(art["ratio"]-1.5)<.03,art
                                    assert art["art"][1]>=art["copy"][0]-.75 and art["size"]=="contain",art
                                else:
                                    assert art["position"]=="absolute" and art["size"]=="cover",art
                                    assert art["art"][4]>=art["hero"][4]-3 and art["art"][5]>=art["hero"][5]-3,art
                            if view=="catalog":assert page.get_by_text("Каталог Modrinth пока офлайн").is_visible()
                            if view=="settings":
                                assert page.get_by_role("link",name="Официальный сайт").get_attribute("href")=="https://sh1kami.github.io/Lumi/"
                                assert page.get_by_text("Автообновления отключены:",exact=False).is_visible()
                            if output and width in (430,1440):
                                page.screenshot(path=str(output/f"{view}-{width}.png"),full_page=(width!=1440),animations="disabled")
                        page.locator('nav button[data-view="library"]').click()
                        page.get_by_role("button",name="+ Создать",exact=True).click()
                        dialog=page.locator("#create")
                        assert dialog.is_visible()
                        check(page,width,"create-dialog")
                        dialog.locator('input[name="name"]').fill("Visual fixture "+str(width))
                        dialog.locator('input[name="game_version"]').fill("26.3")
                        dialog.get_by_role("button",name="Создать",exact=True).click()
                        page.locator(".instance-row").get_by_text("Visual fixture "+str(width),exact=True).wait_for(timeout=8000)
                        assert not dialog.is_visible()
                        page.get_by_role("button",name="Проверить .mrpack",exact=True).click()
                        page.get_by_text("Синтетическая сборка",exact=True).wait_for(timeout=8000)
                        check(page,width,"import-preview")
                        page.get_by_role("button",name="Подготовить точный план",exact=True).click()
                        page.get_by_text("Подтверждение плана",exact=True).wait_for(timeout=8000)
                        assert not page.get_by_role("button",name="Подтвердить и подготовить файлы").count()
                        check(page,width,"cache-plan")
                        page.get_by_role("button",name="Отменить план").click()
                        page.get_by_text("План отменён.",exact=True).wait_for(timeout=8000)
                        page.get_by_role("button",name="Закрыть предпросмотр").click()
                        assert not errors,errors
                        print(f"{width}px PASS: six real views, draft create, native-picker fixture preview, explicit disabled cache plan, zero horizontal overflow")
                        page.close()
                finally:browser.close()
        finally:server.shutdown();thread.join(6);assert not thread.is_alive()

if __name__=="__main__":
    out=Path(sys.argv[1]) if len(sys.argv)>1 else None
    if out:assert out.is_dir()
    run(out)
