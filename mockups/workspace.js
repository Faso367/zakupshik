(() => {
  const root = document.getElementById("procurement-variants");
  if (!root) return;
  const suppliers = JSON.parse(document.getElementById("supplier-samples").textContent);
  const variants = {
    atlas: {name:"Атлас", title:"Атлас поставщиков", intro:"Оптовые предложения для закупки муки", nav:"Каталог поставщиков"},
    registry: {name:"Реестр", title:"Реестр поставщиков", intro:"Поиск и сравнение условий поставки", nav:"Закупки / Реестр"},
    dossier: {name:"Досье", title:"Справочник поставщиков", intro:"Выберите компанию, чтобы проверить условия и связаться с ней.", nav:"Контрагенты"}
  };
  const notes = new Map();
  const encode = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const norm = value => String(value).trim().toLowerCase().replace(/ё/g,"е");
  const button = (action, label, cls="", extra="") => `<button type="button" class="g-button ${cls}" data-action="${action}" ${extra}>${label}</button>`;
  const link = (url, label) => `<a href="${encode(url)}" target="_blank" rel="noopener noreferrer">${encode(label)} ↗</a>`;
  const kg = x => new Intl.NumberFormat("ru-RU").format(x) + " кг";
  const get = id => suppliers.find(x => x.id === id);
  const noteList = id => notes.get(id) || [];
  const facts = (s, key) => s[key] || "Нет сведений";
  const rows = [
    ["Товар","product"],["Фасовка","pack"],["Мин. партия","minimum"],["Цена","price"],
    ["Доставка","delivery"],["Регион работы","region"],["Документы","docs"]
  ];
  const initial = {category:"Мука",city:"Екатеринбург",amount:"500"};
  function rating(s,query) {
    if (s.minKg != null && s.minKg > Number(query.amount)) return {n:2,tone:"no",text:`Минимум ${kg(s.minKg)}`};
    if (s.minRub && s.unitRub) {
      const amount = Number(query.amount);
      if (Math.round(amount * s.unitRub * 100) < s.minRub * 100) return {n:2,tone:"no",text:"Ниже суммы заказа"};
      if (s.packKg && amount % s.packKg !== 0) return {n:1,tone:"ask",text:"Уточнить фасовку"};
      if (s.deliveryConfirmed) return {n:0,tone:"ok",text:"Условия подходят"};
    }
    if (s.deliveryConfirmed && s.minKg != null) return {n:0,tone:"ok",text:"Условия подходят"};
    const missing = [!s.deliveryConfirmed && "доставку", s.minKg == null && "партию"].filter(Boolean);
    return {n:1,tone:"ask",text:"Уточнить " + missing.join(" и ")};
  }
  function matches(s,query) {
    const term = norm(query.category);
    const city = norm(query.city);
    return (!term || [s.name, s.product, "мука", "муку"].some(t => norm(t).includes(term))) &&
      (!city || ["екатеринбург","свердловская область"].includes(city));
  }
  function stateBadge(s,q) {const r=rating(s,q);return `<span class="g-status" data-tone="${r.tone}">${encode(r.text)}</span>`;}
  function checked(s,selected) {
    return `<label class="g-check"><input type="checkbox" data-pick="${s.id}" aria-label="Сравнить: ${encode(s.name)}" ${selected.has(s.id)?"checked":""}>В сравнение</label>`;
  }
  const descriptions = (s,fields,cls) => `<dl class="${cls}">${fields.map(([name,key]) => `<div><dt>${name}</dt><dd>${encode(facts(s,key))}</dd></div>`).join("")}</dl>`;
  const openButton = (s,label="Карточка →") => button("open",encode(label),"g-linkbtn",`data-id="${s.id}"`);
  function strip(s) {return `<p class="g-place">${encode(s.product)}</p>`;}
  function searchForm(q) {
    return `<form class="g-search" data-search aria-label="Условия закупки">
      <label class="g-field">Товар или поставщик<input name="category" type="search" value="${encode(q.category)}" placeholder="Например, мука"></label>
      <label class="g-field">Место доставки<input name="city" value="${encode(q.city)}" placeholder="Город"></label>
      <label class="g-field">Объём, кг<input name="amount" type="number" min="1" step="1" required value="${encode(q.amount)}"></label>
      <button class="g-button g-primary" type="submit">Найти</button></form>`;
  }
  function atlas(list,state) {
    return `<div class="g-cards">${list.map(s=>`<article class="g-card"><div class="g-cardhead"><span class="g-symbol" aria-hidden="true">${encode(s.mark)}</span>${stateBadge(s,state.q)}</div><div><h3>${encode(s.name)}</h3>${strip(s)}</div>${descriptions(s,[["Мин. партия","minimum"],["Доставка","deliveryBrief"],["Цена","price"]],"g-values")}<div class="g-actions">${openButton(s)}${checked(s,state.selected)}</div></article>`).join("")}</div>`;
  }
  function registry(list,state) {
    return `<table class="g-resulttable" aria-label="Условия поставщиков"><thead><tr>${["Поставщик","Мин. партия","Доставка","Цена","Для этой закупки","Сравнение"].map(name=>`<th scope="col">${name}</th>`).join("")}</tr></thead><tbody>${list.map(s=>`<tr><td>${openButton(s,s.name)}${strip(s)}</td><td data-title="Мин. партия">${encode(facts(s,"minimum"))}</td><td data-title="Доставка">${encode(s.deliveryBrief)}</td><td data-title="Цена">${encode(facts(s,"price"))}</td><td data-title="Для этой закупки">${stateBadge(s,state.q)}</td><td>${checked(s,state.selected)}</td></tr>`).join("")}</tbody></table>`;
  }
  function directory(list,state) {
    return `<div class="g-directory" aria-label="Список компаний">${list.map(s=>`<div class="g-directory-row" data-active="${state.current===s.id}">${openButton(s,s.name)}${checked(s,state.selected)}${stateBadge(s,state.q)}</div>`).join("")}</div>`;
  }
  function detail(s,state) {
    const entries = noteList(s.id);
    const urls = s.links || [];
    return `<article class="g-detail" data-detail="${s.id}" aria-label="Карточка ${encode(s.name)}"><header class="g-panelbar"><div><div class="g-meta">Карточка поставщика</div><h2 tabindex="-1" data-title>${encode(s.name)}</h2></div>${stateBadge(s,state.q)}</header>
    ${descriptions(s,rows,"g-facts")}
    ${s.minRub ? '<p class="g-live">Стоимость при указанном объёме: ' + new Intl.NumberFormat("ru-RU").format(Number(state.q.amount) * s.unitRub) + ' ₽ за товар. Порог доставки — ' + new Intl.NumberFormat("ru-RU").format(s.minRub) + ' ₽.</p>' : ''}
    <div class="g-actions">${s.contactURL ? link(s.contactURL,s.contactLabel || "Открыть контакты") : ""}${button("refresh","Обновить карточку","","data-refresh")}</div>
    <p class="g-source">Проверка источников · ${encode(s.date)}<br>${urls.map(entry=>link(entry[1],entry[0])).join(" · ")}</p>
    <p class="g-live" role="status" data-refresh-status>${encode(state.feedback.get(s.id) || "")}</p>
    <details class="g-notearea" ${state.notesOpen?"open":""}><summary>Публичные заметки (${entries.length})</summary>
      ${entries.length?`<ul>${entries.map(entry=>`<li>${encode(entry)}</li>`).join("")}</ul>`:""}
      <form data-note><label>Новая заметка<textarea maxlength="600" required placeholder="Например, что уточнить при звонке"></textarea></label>
      <div class="g-actions"><button type="submit" class="g-button">Добавить заметку</button><span class="g-meta">В макете — на время просмотра</span></div></form></details>
    </article>`;
  }
  function comparison(state) {
    const picks = [...state.selected].map(get);
    return `<section class="g-comparison">${button("back","← К результатам","g-back")}<h2 tabindex="-1" data-title>Сравнение поставщиков</h2><p class="g-meta">${encode(state.q.category)} · ${encode(state.q.city)} · ${kg(state.q.amount)}</p>
    <div class="g-compwrap" role="region" aria-label="Сопоставление условий" tabindex="0"><table><thead><tr><th scope="col">Условие</th>${picks.map(s=>`<th scope="col">${openButton(s,s.name)}</th>`).join("")}</tr></thead>
    <tbody>${[["Для этой закупки","status"],...rows,["Первоисточник","source"]].map(([label,key])=>`<tr><th scope="row">${label}</th>${picks.map(s=>`<td>${key==="status"?stateBadge(s,state.q):key==="source"?link(s.links[0][1],s.links[0][0]):encode(facts(s,key))}</td>`).join("")}</tr>`).join("")}</tbody></table></div></section>`;
  }

  root.querySelectorAll("[data-mode]").forEach(stage=>{
    const mode=stage.dataset.mode, variant=variants[mode];
    const state={q:{...initial},selected:new Set(),current:null,page:"results",returnPage:"results",notesOpen:false,feedback:new Map(),attempts:new Map()};
    const hero=`<header class="g-hero"><div><h1>${variant.title}</h1><p>${variant.intro}</p></div>${mode==="atlas"?'<img class="g-plant" alt="" src="assets/wheat.webp">':""}</header>`;
    stage.innerHTML=`<div class="g-top"><span class="g-brand"><i class="g-brandmark" aria-hidden="true"></i>Goulash<span class="g-topword">/ ${variant.nav}</span></span><span class="g-demo">Интерактивный макет</span></div>${mode==="registry"?hero:""}<div class="g-content">${mode!=="registry"?hero:""}${searchForm(state.q)}<div class="g-results"></div><footer class="g-foot"><span>Пилот по открытым источникам</span><span>Данные на 3 декабря 2026</span></footer></div>`;
    const content=stage.querySelector(".g-results");
    const resultList=()=>suppliers.filter(s=>matches(s,state.q)).sort((a,b)=>rating(a,state.q).n-rating(b,state.q).n);
    function drawResults(){
      const list=resultList();
      if(state.page==="compare"){content.innerHTML=comparison(state);return;}
      if(state.page==="detail"){content.innerHTML=`<div class="g-detailSolo">${button("back",state.returnPage==="compare"?"← К сравнению":"← К результатам","g-back")}${detail(get(state.current),state)}</div>`;return;}
      if(!list.some(s=>s.id===state.current))state.current=list[0]?.id;
      const title=mode==="registry"?"Результаты поиска":mode==="atlas"?"Поставщики":"Компании";
      let body;
      if(!list.length) body=`<section class="g-empty"><h3>Совпадений нет</h3><p>Попробуйте другой запрос. В этом макете собраны примеры по муке для Екатеринбурга.</p>${button("reset","Вернуть пример закупки")}</section>`;
      else if(mode==="dossier")body=`<div class="g-split">${directory(list,state)}${detail(get(state.current),state)}</div>`;
      else body=mode==="atlas"?atlas(list,state):registry(list,state);
      content.innerHTML=`<div class="g-bar"><h2>${title} <span class="g-count" aria-label="Найдено компаний">${list.length}</span></h2>${button("compare","Сравнить ("+state.selected.size+")","g-compare-btn",state.selected.size<2?'disabled title="Выберите минимум двух поставщиков"':"")}</div>${body}`;
    }
    const focusTitle=()=>{
      const title=content.querySelector("[data-title]");
      if(!title)return;
      title.focus({preventScroll:true});
      const box=title.getBoundingClientRect();
      if(box.top<0 || box.top>window.innerHeight-60)title.scrollIntoView({block:"start"});
    };
    stage.addEventListener("change",e=>{
      const pick=e.target.closest("[data-pick]"); if(!pick)return;
      if(pick.checked)state.selected.add(pick.dataset.pick);else state.selected.delete(pick.dataset.pick);
      const compare=content.querySelector(".g-compare-btn");
      if(compare){compare.disabled=state.selected.size<2;compare.textContent="Сравнить ("+state.selected.size+")";compare.title=compare.disabled?"Выберите минимум двух поставщиков":"";}
    });
    stage.addEventListener("submit",e=>{
      e.preventDefault();
      if(e.target.matches("[data-search]")){
        const data=new FormData(e.target);
        state.q={category:String(data.get("category")).trim(),city:String(data.get("city")).trim(),amount:String(data.get("amount"))};
        state.page="results";state.notesOpen=false;state.selected.clear();drawResults();
      }else if(e.target.matches("[data-note]")){
        const field=e.target.querySelector("textarea"),value=field.value.trim();
        if(!value){field.setCustomValidity("Введите текст заметки");field.reportValidity();return;}
        notes.set(state.current,[...noteList(state.current),value]);state.notesOpen=true;drawResults();
        content.querySelector(".g-notearea summary")?.focus({preventScroll:true});
      }
    });
    stage.addEventListener("input",e=>{if(e.target.matches("textarea"))e.target.setCustomValidity("");});
    stage.addEventListener("click",e=>{
      const btn=e.target.closest("[data-action]");if(!btn)return;
      const action=btn.dataset.action;
      if(action==="open"){
        state.returnPage=state.page==="compare"?"compare":"results";
        state.current=btn.dataset.id;state.notesOpen=false;
        state.page=(mode==="dossier" && state.page==="results")?"results":"detail";
        drawResults();focusTitle();
      }
      if(action==="back"){
        const old=state.page;
        state.page=old==="detail"?state.returnPage:"results";drawResults();
        if(state.page==="compare")focusTitle();
        else (old==="compare"?content.querySelector("[data-action=compare]"):content.querySelector(`[data-action=open][data-id="${state.current}"]`))?.focus({preventScroll:true});
      }
      if(action==="compare" && state.selected.size>=2){state.page="compare";drawResults();focusTitle();}
      if(action==="reset"){stage.querySelector("[data-search]").reset();state.q={...initial};state.page="results";drawResults();stage.querySelector("input[name=category]").focus({preventScroll:true});}
      if(action==="refresh"){
        const id=state.current, n=(state.attempts.get(id)||0)+1;state.attempts.set(id,n);
        const area=btn.closest("[data-detail]"), live=area.querySelector("[data-refresh-status]");
        btn.disabled=true;btn.textContent="Проверяем…";live.textContent="Имитация проверки источника…";
        setTimeout(()=>{
          const text=(get(id).demoFailure && n===1)?"Источник недоступен. Сохранены прежние сведения. Можно повторить.":"Проверка в макете завершена. Опубликованные сведения сохранены.";
          state.feedback.set(id,text);
          if(area.isConnected){live.textContent=text;btn.disabled=false;btn.textContent="Обновить карточку";}
          else if(state.current===id){const visible=content.querySelector("[data-refresh-status]");if(visible) visible.textContent=text;}
        },420);
      }
    });
    drawResults();
    if(globalThis.Tweak){
      const palette={accent:getComputedStyle(stage).getPropertyValue("--accent").trim()};
      const tweak=new Tweak({container:stage,onChange:()=>stage.style.setProperty("--accent",palette.accent)});
      tweak.addColorPicker(palette,"accent",{label:"Акцент",reference:"--accent"});
    }
  });
})();
