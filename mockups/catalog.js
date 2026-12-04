(function purchasingCatalog() {
  const root = document.getElementById('goods-round');
  const companies = window.GOODS_COMPANIES;
  const types = [
    {name:'Мука', icon:'wheat', hint:'Мельницы и оптовые компании'},
    {name:'Овощи', icon:'sprout', hint:'Поставщики свежих овощей'},
    {name:'Упаковка', icon:'package', hint:'Тара для пищевых продуктов'}
  ];
  const places = ['Екатеринбург','Свердловская область','Любая территория'];
  const notes = new Map();
  const contactStages = [
    ['new','Не связывались'], ['contacted','На связи'], ['noReply','Нет ответа'],
    ['ready','Готовы к поставке'], ['declined','Отказ']
  ];
  const contacts = new Map();
  const contactStage = c => contacts.get(c.id) || 'new';
  const clean = value => String(value ?? '').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const number = value => new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(value);
  const icon = name => `<span class="ic ic-${name}" aria-hidden="true"><i data-lucide="${name}"></i></span>`;
  const companyCount = n => `${n} ${n%10===1 && n%100!==11?'поставщик':n%10>=2 && n%10<=4 && !(n%100>=12 && n%100<=14)?'поставщика':'поставщиков'}`;
  const button = (action,label,cls='',attrs='') => `<button type="button" class="gb ${cls}" data-go="${action}" ${attrs}>${label}</button>`;
  const link = (url,label) => `<a class="source" href="${clean(url)}" target="_blank" rel="noopener noreferrer">${clean(label)} ${icon('arrow-up-right')}</a>`;
  const opts = (list,value) => list.map(([k,label])=>`<option value="${clean(k)}" ${String(value)===k?'selected':''}>${clean(label)}</option>`).join('');
  const minimum = c => [c.minKg!=null?`от ${number(c.minKg)} кг`:'',c.minRub!=null?`от ${number(c.minRub)} ₽ с доставкой`:''].filter(Boolean).join(' · ') || 'Уточнить у поставщика';
  const emptyFilters = () => ({delivery:'',freeLimit:'',max:'',unit:'kg',price:'',priceState:'',docs:'',area:'',notes:'',contact:''});
  const filterCount = f => ['max','docs','area','notes','contact'].filter(k=>f[k]).length+Number(Boolean(f.delivery || f.freeLimit))+Number(Boolean(f.price || f.priceState));
  const hasDelivery = (c,loc) => loc==='Любая территория'?Boolean(c.cities.length||c.area.length):[...c.cities,...c.area].includes(loc);
  const manualZone = (c,loc) => Boolean(c.shipping.destination && (loc==='Любая территория' || c.shipping.destination===loc));
  const inLocation = (c,loc) => manualZone(c,loc)||loc==='Любая территория'||hasDelivery(c,loc)||c.localCity===loc||(loc==='Свердловская область'&&c.localCity==='Екатеринбург');
  function deliveryLabel(c,loc){
    if(hasDelivery(c,loc))return 'Доставка указана';
    if(manualZone(c,loc))return 'Доставка со слов закупщика';
    return c.shipping.destination || c.cities.length || c.area.length?'Доставку сюда уточнить':'Зона доставки не указана';
  }
  const normalized = value => value.normalize('NFKC').trim().replace(/\s+/g,' ').toLocaleLowerCase('ru');
  const unknown = 'Не указано';
  const deliveryRules = c => c.shipping.lanes || [];
  const rulesFor = (c,loc) => deliveryRules(c).filter(rule => loc==='Любая территория' || rule.zones.includes(loc));
  function freeText(rule){
    if(!rule.free)return '';
    const {value,unit,condition}=rule.free;
    return 'Бесплатно от '+number(value)+' '+unit+(condition?', '+condition:'');
  }
  function shippingSummary(c,loc){
    const rule=rulesFor(c,loc)[0];
    if(!rule)return '';
    const text=freeText(rule) || rule.schedule || rule.lead || rule.cost;
    return loc==='Любая территория' && rule.zones.length && text ? rule.zones.join(', ')+' · '+text : text;
  }
  function deliveryFacts(c){
    const rules=deliveryRules(c);
    const scopedText=read => rules.map(rule=>{
      const value=read(rule);
      return value && rule.zones.length ? rule.zones.join(', ')+' — '+value : value;
    }).filter(Boolean).join('\n') || unknown;
    return [
      ['Куда доставляют',c.shipping.destination || (c.area.length?c.region:unknown)],
      ['Откуда отгружают',c.shipping.origin || unknown],
      ['Способ доставки',c.shipping.method || scopedText(rule=>rule.method)],
      ['Стоимость доставки',scopedText(rule=>[freeText(rule),rule.cost].filter(Boolean).join('. '))],
      ['Срок доставки',scopedText(rule=>rule.lead)],
      ['График доставки',scopedText(rule=>rule.schedule)],
      ['Самовывоз',c.shipping.pickup || (c.shipping.noPickup?'Нет':unknown)],
    ];
  }
  const byId = id => companies.find(c=>c.id===id);
  const globalsNotes = c => notes.get(c.id)||[];
  const eligible = (c,f,loc) => {
    if(f.contact && contactStage(c)!==f.contact)return false;
    if(f.freeLimit!=='' && !rulesFor(c,loc).some(rule=>rule.free?.unit==='₽' && rule.free.value<=Number(f.freeLimit)))return false;
    const min = f.unit==='kg'?c.minKg:c.minRub;
    if(f.max!=='' && (min==null || min>Number(f.max)))return false;
    if(f.price!=='' && (c.priceKg==null || c.priceKg>Number(f.price)))return false;
    if(f.priceState==='known' && c.priceKg==null || f.priceState==='unknown' && c.priceKg!=null)return false;
    if(f.delivery==='known' && !hasDelivery(c,loc) || f.delivery==='unknown' && hasDelivery(c,loc))return false;
    if(f.delivery==='pickup' && !c.shipping.pickup)return false;
    if(f.delivery==='free' && !rulesFor(c,loc).some(rule=>rule.free))return false;
    if(f.docs==='known' && c.docs==='unknown' || f.docs==='linked' && c.docs!=='linked' || f.docs==='unknown' && c.docs!=='unknown')return false;
    if(f.area==='unknown' && c.area.length || f.area && f.area!=='unknown' && !c.area.includes(f.area))return false;
    if(f.notes==='with' && !globalsNotes(c).length || f.notes==='without' && globalsNotes(c).length)return false;
    return true;
  };

  root.querySelectorAll('.goods').forEach(stage=>{
    const mode=stage.dataset.mode;
    const route=mode==='route';
    const noteDrafts=new Map();
    let filterDraft=null;
    const state={cat:'Мука',loc:'Екатеринбург',appliedCat:'Мука',appliedLoc:'Екатеринбург',page:mode==='market'?'start':'results',scope:'results',picked:new Set(),filters:emptyFilters(),filterOpen:false,detail:null,origin:'results',attempts:new Map(),feedback:new Map()};
    const base=()=>companies.filter(c=>c.category===state.appliedCat && inLocation(c,state.appliedLoc))
      .sort((a,b)=>Number(hasDelivery(b,state.appliedLoc))-Number(hasDelivery(a,state.appliedLoc)));
    const scoped=()=>state.scope==='picked'?[...state.picked].map(byId):base();
    const result=()=>scoped().filter(c=>eligible(c,state.filters,state.appliedLoc));
    const shortlistButton = () => button('picked',`${icon('bookmark')}Подборка <b class="pickedTotal">${state.picked.size}</b>`,'quiet',`aria-label="Подборка, выбрано: ${state.picked.size}"`);
    const locate = () => `<label class="field location"><span>${icon('map-pin')} Город или регион доставки</span><select name="place">${opts(places.map(x=>[x,x]),state.loc)}</select></label>`;
    const categoryOptions = selected => opts(types.map(t=>[t.name,t.name]),selected);
    function categoryPicker(name,selected){
      return `<label class="field"><span>${icon('layers')} Категория товара</span>
        <select name="${name}">${categoryOptions(selected)}</select></label>`;
    }
    function categoryDialog(){
      return `<dialog class="categoryDialog" id="route-category-dialog" aria-labelledby="route-category-title">
        <form data-add-category>
          <header><h2 id="route-category-title">Добавить категорию</h2>
          ${button('cancelCategory',icon('x'),'close','aria-label="Закрыть окно"')}</header>
          <label class="field"><span>Название категории</span><input name="categoryName" maxlength="80" required autofocus aria-describedby="category-error"></label>
          <div class="entryError" id="category-error" role="alert"></div>
          <footer>${button('cancelCategory','Отмена','soft')}<button type="submit" class="gb primary">Добавить</button></footer>
        </form></dialog>`;
    }
    function saveCategory(form){
      const input=form.elements.categoryName;
      const name=input.value.trim().replace(/\s+/g,' ');
      if(!name || types.some(type=>normalized(type.name)===normalized(name))){
        form.querySelector('[role=alert]').textContent=name?'Такая категория уже есть.':'Введите название категории.';
        input.setAttribute('aria-invalid','true');input.focus();return;
      }
      types.push({name,icon:'layers',hint:''});
      form.closest('dialog').close();
      state.cat=name;search();
    }
    const submit = (text='Найти поставщиков')=>`<button class="gb primary" type="submit">${text} ${icon('arrow-right')}</button>`;
    const badge = (c) => `<span class="deliveryTag ${hasDelivery(c,state.appliedLoc)?'certain':''}">${icon(hasDelivery(c,state.appliedLoc)?'truck':'map-pin')}${deliveryLabel(c,state.appliedLoc)}</span>`;
    function pick(c){
      const selected=state.picked.has(c.id);
      const hint=selected?'Убрать из подборки':'Добавить в подборку';
      return button('pick',icon(selected?'check':'plus'),`pick ${selected?'chosen':''}`,
        `data-id="${c.id}" aria-pressed="${selected}" aria-label="${hint}: ${clean(c.name)}" ${route?`data-help="${hint}"`:''}`);
    }
    function statusField(c){
      return `<label class="contactField"><span>Статус общения</span><select name="contactStage" data-id="${c.id}" aria-label="Статус общения: ${clean(c.name)}" data-stage="${contactStage(c)}">${opts(contactStages,contactStage(c))}</select></label>`;
    }
    function provenance(c){
      const origin=c.originUrl ? 'Источник '+link(c.originUrl,new URL(c.originUrl).hostname.replace(/^(www\.|m\.)/,'')) : 'Источник не указан';
      const sync=c.checked ? `Обновлено <time datetime="${c.checked.split('.').reverse().join('-')}">${clean(c.checked)}</time>` : 'Добавлен вручную · ожидает проверки';
      return `<span class="originLink">${origin}</span><span class="lastSync">${sync}</span>`;
    }
    const countCategory = name=>companies.filter(c=>c.category===name && inLocation(c,state.loc)).length;
    function categoryButtons(style){
      return types.map(t=>`<button type="button" class="category ${style} ${t.name===state.cat?'active':''}" aria-pressed="${t.name===state.cat}" data-go="category" data-name="${clean(t.name)}">
        <span class="typeIcon">${icon(t.icon)}</span><span class="catText"><strong>${clean(t.name)}</strong>${style==='tile'?`<small>${clean(t.hint)}</small>`:''}</span>
        ${style==='tile'?`<span class="radio">${t.name===state.cat?icon('check'):''}</span><span class="catCount">${companyCount(countCategory(t.name))}</span>`:`<span class="catNum">${countCategory(t.name)}</span>`}</button>`).join('');
    }
    function mast(){
      return `<header class="mast"><button type="button" class="wordmark" data-go="home" aria-label="Goulash, к поиску"><span class="brandShape" aria-hidden="true"><i></i><i></i><i></i></span>goulash<span class="brandDot">.</span></button><span class="mastLine"></span><span class="mastName">Закупки</span>${shortlistButton()}</header>`;
    }
    function marketStart(){
      return `<div class="marketStart"><h1 data-focus tabindex="-1">Поиск поставщиков</h1><form data-search><fieldset class="typeGroup"><legend>Категория товара</legend><div class="catGrid">${categoryButtons('tile')}</div></fieldset><div class="marketSearch">${locate()}${submit()}</div></form></div>`;
    }
    function deskRail(){
      return `<aside class="deskRail"><h2>Категория товара</h2><nav aria-label="Категории товаров">${categoryButtons('railItem')}</nav><div class="localInfo">${icon('layers')} В каталоге ${companyCount(companies.length)}</div></aside>`;
    }
    function toolbar(){
      if(mode==='desk')return `<form data-search class="deskSearch">${locate()}${submit('Искать')}</form>`;
      return `<form data-search class="compactSearch">${categoryPicker('category',state.cat)}${locate()}${submit('Найти')}</form>`;
    }
    function facets(){
      const f=route && filterDraft?filterDraft:state.filters;
      const select=(name,label,values)=>`<label class="field"><span>${label}</span><select name="${name}">${opts(values,f[name])}</select></label>`;
      return `<form class="facets" data-filters>
      <header><h3>Фильтры ${state.scope==='picked'?'подборки':'поставщиков'}</h3>${button('closeFilters',icon('x'),'close','aria-label="Свернуть фильтры"')}</header>
      <div class="facetGrid">
      <div class="shipFilter">${select('delivery','Условия доставки',[['','Любые условия'],['known','Зона доставки подтверждена источником'],['unknown','Доставку нужно уточнить'],['pickup','Есть самовывоз'],['free','Известен порог бесплатной доставки']])}<label class="field"><span>Порог бесплатной доставки до, ₽</span><input type="number" step="any" min="0" name="freeLimit" placeholder="Без ограничения" value="${clean(f.freeLimit)}"></label></div>
      ${select('area','Регион работы',[['','Любой регион'],['Свердловская область','Свердловская область'],['Россия','Россия'],['unknown','Регион не подтверждён']])}
      <fieldset class="multi"><legend>Минимальный объём заказа</legend><div><input aria-label="Максимально допустимый минимум заказа" name="max" type="number" step="any" min="0" placeholder="Не больше" value="${clean(f.max)}"><select name="unit" aria-label="Единица минимального заказа">${opts([['kg','кг'],['rub','₽']],f.unit)}</select></div></fieldset>
      <fieldset class="multi"><legend>Примерная цена</legend><div><select aria-label="Наличие опубликованной цены" name="priceState">${opts([['','Любая цена'],['known','Опубликована'],['unknown','Не указана']],f.priceState)}</select><input name="price" aria-label="Максимальная цена в рублях за килограмм" min="0" step="any" type="number" placeholder="До, ₽/кг" value="${clean(f.price)}"></div></fieldset>
      ${select('docs','Документы или сертификаты',[['','Любые сведения'],['known','Заявлены или опубликованы'],['linked','Есть ссылка на документ'],['unknown','Сведений нет']])}
      ${select('notes','Комментарии и заметки',[['','Все поставщики'],['with','Есть заметки'],['without','Без заметок']])}
      ${route?select('contact','Статус общения',[['','Любой статус'],...contactStages]):''}</div>
      <footer>${button('resetFilters','Сбросить','textBtn')}<button type="submit" class="gb primary">Применить фильтры</button></footer></form>`;
    }
    const rowActions=c=>`<div class="rowActions">${statusField(c)}${pick(c)}</div>`;
    function row(c){
      const brief=shippingSummary(c,state.appliedLoc);
      const summary=brief?`<small>${clean(brief)}</small>`:'';
      const shippingLink=button('deliveryDetails',badge(c)+icon('chevron-right')+summary,'shipLink',
        `data-id="${c.id}" aria-label="Подробнее о доставке: ${clean(c.name)}"`);
      const ship=`<div class="rowShipping">${route?shippingLink:badge(c)+summary}</div>`;
      if(route)return `<article class="resultRow supplierRow" data-company="${c.id}">
        <div class="rowInfo"><div class="identity"><span class="avatar a-${companies.indexOf(c)%4}">${clean(c.initials)}</span><div><button type="button" class="nameBtn" data-go="open" data-id="${c.id}">${clean(c.name)}</button><small>${clean(c.item)}</small></div></div>
        ${ship}</div>${rowActions(c)}
        <div class="rowMeta">${provenance(c)}${button('comments',`Комментарии · ${globalsNotes(c).length}`,'textBtn',`data-id="${c.id}" aria-label="Комментарии: ${clean(c.name)}, ${globalsNotes(c).length}"`)}</div>
        </article>`;
      return `<article class="resultRow"><div class="identity"><span class="avatar a-${companies.indexOf(c)%4}">${clean(c.initials)}</span><div><button type="button" class="nameBtn" data-go="open" data-id="${c.id}">${clean(c.name)}</button><small>${clean(c.item)}</small></div></div>${ship}${pick(c)}</article>`;
    }
    function quickFilters(){
      const f=state.filters;
      const quick=[['known','Зона подтверждена'],['pickup','Самовывоз']];
      return `<div class="quickShips" aria-label="Быстрые фильтры по доставке">${quick.map(([k,label])=>button('quickShip',(f.delivery===k?icon('check'):'')+label,'chip',`data-value="${k}" aria-pressed="${f.delivery===k}"`)).join('')}</div>`;
    }
    function activeCriteria(){
      const f=state.filters;
      const display={
        delivery:{known:'Зона подтверждена',unknown:'Уточнить доставку',pickup:'Самовывоз',free:'Опубликован порог бесплатной доставки'}[f.delivery],
        freeLimit:f.freeLimit&&`Порог бесплатной доставки ≤ ${number(f.freeLimit)} ₽`,
        max:f.max&&`Минимальный заказ ≤ ${number(f.max)} ${f.unit==='kg'?'кг':'₽'}`,
        price:f.price&&`Цена ≤ ${number(f.price)} ₽/кг`,
        priceState:{known:'Цена опубликована',unknown:'Цена не указана'}[f.priceState],
        docs:{known:'Документы заявлены',linked:'Документ по ссылке',unknown:'Нет сведений о документах'}[f.docs],
        area:f.area==='unknown'?'Регион не подтверждён':f.area,
        notes:{with:'Есть заметки',without:'Без заметок'}[f.notes],
        contact:contactStages.find(([key])=>key===f.contact)?.[1]
      };
      return `<div class="applied" aria-label="Применённые условия">${Object.entries(display).filter(([,label])=>label).map(([k,label])=>button('removeCriterion',clean(label)+icon('x'),'chip',`data-key="${k}" aria-label="Снять условие: ${clean(label)}"`)).join('')}</div>`;
    }
    function listing(){
      const list=result(), fc=filterCount(state.filters), picked=state.scope==='picked';
      let title=picked?'Подборка':mode==='desk'?state.appliedCat:mode==='route'?'Кандидаты':'Поставщики';
      return `<div class="listHead"><div>${mode==='desk'&&!picked?'<small class="brow">Поставщики категории</small>':''}<h2 data-focus tabindex="-1">${clean(title)}<span class="total">${list.length}</span></h2></div>
        <div class="listTools">${route?button('candidate',icon('plus')+' Добавить кандидата','soft')+button('addCategory',icon('layers')+' Добавить категорию','soft','aria-haspopup="dialog" aria-controls="route-category-dialog"'):''}${button('filters',icon('sliders-horizontal')+' Фильтры'+(fc?` · ${fc}`:''),state.filterOpen?'soft activeTool':'soft',`aria-expanded="${state.filterOpen}" ${route?'aria-controls="route-filters"':''}`)}${picked?button('compare',icon('columns-3')+' Сравнить','soft',list.length<2?'disabled':''):''}</div></div>
        ${!route&&state.filterOpen?facets():''}
        <div class="scopeLine">${picked?button('results',icon('arrow-left')+' В выдачу','textBtn'):`<span>${clean(state.appliedCat)} <span aria-hidden="true">/</span> ${clean(state.appliedLoc)}</span>`}${fc?button('resetFilters',`Снять фильтры · ${fc}`,'textBtn'):''}</div>
        ${fc?activeCriteria():''}${!state.filterOpen?quickFilters():''}
        ${list.length?`<div class="resultList">${list.map(row).join('')}</div>`:`<div class="zero"><h3>${picked&&!state.picked.size?'Пока нет выбранных компаний':'Совпадений нет'}</h3><p>${route && !picked && !fc?'Добавьте кандидата вручную или измените поиск.':picked&&!state.picked.size?'Откройте выдачу и добавьте компании в подборку.':fc?'Измените условия или снимите фильтры.':'Попробуйте другую категорию или территорию.'}</p>${fc?button('resetFilters','Снять все фильтры','soft'):''}</div>`}`;
    }
    function resultsPage(){
      const picked=state.scope==='picked';
      if(mode==='desk')return `<div class="deskLayout">${deskRail()}<div class="deskMain">${!picked?toolbar():''}${listing()}</div></div>`;
      if(route)return `<div class="routeIntro"><h1>Подбор поставщиков</h1>${toolbar()}</div><div class="routeCols" data-expanded="${state.filterOpen}"><div class="routeList">${listing()}</div><aside id="route-filters" class="filterRail" aria-label="Фильтры" ${state.filterOpen?'':'hidden'}>${state.filterOpen?facets():''}</aside></div>`;
      return `<div class="marketResults"><div class="marketChange">${button('home',icon('arrow-left')+' Категория и территория','textBtn')}</div>${listing()}</div>`;
    }
    const offerFacts=c=>[['Категория товара',c.category],['Минимальный заказ',minimum(c)],['Фасовка',c.pack],['Примерная цена',c.priceKg==null?'Числовая цена не указана':`${number(c.priceKg)} ₽/кг`],['Регион работы',c.area.length?c.area.join(', '):unknown],['Документы или сертификаты',c.docsText]];
    const detailFacts=c=>[...offerFacts(c),...deliveryFacts(c)];
    const factList=rows=>`<dl class="facts">${rows.map(([k,v])=>`<div><dt>${k}</dt><dd>${clean(v)}</dd></div>`).join('')}</dl>`;
    function comments(c){
      const entries=globalsNotes(c);
      return `<section class="commentsBlock" aria-label="Комментарии к поставщику"><h2>Комментарии <span class="total">${entries.length}</span></h2>
        ${entries.length?`<ul>${entries.map(n=>`<li>${clean(n)}</li>`).join('')}</ul>`:''}
        <form data-note class="note"><label class="field"><span>Публичный комментарий</span><textarea name="note" required maxlength="600" placeholder="Например, что договорились уточнить при следующем звонке">${clean(noteDrafts.get(c.id)||'')}</textarea></label>
        <button type="submit" class="gb soft">Добавить комментарий</button><small>В макете запись сохраняется до перезагрузки.</small></form></section>`;
    }
    function contactInfo(c){
      if(c.contactUrl)return link(c.contactUrl,'Открыть контакт поставщика');
      return `<span>Контакт: ${clean(c.contact || unknown)}</span>`;
    }
    function details(){
      const c=byId(state.detail), saved=globalsNotes(c);
      return `<div class="inside">${button('back',icon('arrow-left')+(state.origin==='compare'?' К сравнению':' Назад к списку'),'textBtn')}<header class="detailHero"><div><small>${clean(c.category)}</small><h1 data-focus tabindex="-1">${clean(c.name)}</h1>${c.item && c.item!==c.category?`<p>${clean(c.item)}</p>`:''}</div>${route?rowActions(c):pick(c)}</header>
        ${route?`<div class="detailWork">${contactInfo(c)}</div><div class="rowMeta">${provenance(c)}</div>`:contactInfo(c)}${factList(offerFacts(c))}<section class="deliverySection"><h2 tabindex="-1" data-delivery-title>Доставка</h2>${factList(deliveryFacts(c))}</section>
        <section class="evidence"><h3>Источники</h3>${c.sources.map(s=>link(s.url,s.label)).join('')}${c.checked?`<small>Проверено ${clean(c.checked)}</small>`:''}${c.originUrl?button('refresh','Обновить карточку','soft'):'<small>Источник для проверки не указан</small>'}<span role="status">${clean(state.feedback.get(c.id)||'')}</span></section>
        ${route?comments(c):`<form data-note class="note"><label class="field"><span>Публичные заметки (${saved.length})</span><textarea name="note" required maxlength="600" placeholder="Что уточнить у поставщика?"></textarea></label><button class="gb soft" type="submit">Добавить заметку</button><small>В макете запись сохраняется до перезагрузки.</small>${saved.length?`<ul>${saved.map(n=>`<li>${clean(n)}</li>`).join('')}</ul>`:''}</form>`}</div>`;
    }
    function comparison(){
      const picks=result();
      return `<div class="inside">${button('picked',icon('arrow-left')+' В подборку','textBtn')}<h1 data-focus tabindex="-1">Сравнение поставщиков</h1><div class="compareTable" tabindex="0" role="region" aria-label="Условия выбранных поставщиков"><table><thead><tr><th>Условие</th>${picks.map(c=>`<th>${button('open',clean(c.name),'textBtn',`data-id="${c.id}"`)}${route && !c.checked?'<small>Внесено вручную</small>':''}</th>`).join('')}</tr></thead><tbody>${detailFacts(picks[0]).map(([k],i)=>`<tr><th>${k}</th>${picks.map(c=>`<td>${clean(detailFacts(c)[i][1])}</td>`).join('')}</tr>`).join('')}<tr><th>Заметки</th>${picks.map(c=>`<td>${globalsNotes(c).length}</td>`).join('')}</tr></tbody></table></div></div>`;
    }
    function entryPage(){
      const field=(name,label,placeholder,attrs='')=>`<label class="field"><span>${label}</span><input name="${name}" maxlength="200" placeholder="${placeholder}" ${attrs}></label>`;
      return `<div class="inside entryPage">
        ${button('cancelEntry',icon('arrow-left')+' К списку','textBtn')}
        <h1>Добавить кандидата</h1>
        <form data-entry>
          <label class="field"><span>Название поставщика</span><input name="supplierName" maxlength="160" required></label>
          ${categoryPicker('entryCategory',state.scope==='picked'?state.cat:state.appliedCat)}
          ${field('contact','Контакт для связи <small>по желанию</small>','Телефон или рабочая почта')}
          <label class="field"><span>Ссылка на источник <small>по желанию</small></span><input name="source" type="url" maxlength="2048" placeholder="https://"></label>
          <details class="entryDelivery"><summary>Условия доставки <small>по желанию</small></summary><div class="deliveryInputs">
            ${field('destination','Куда доставляют','Город или регион','list="delivery-places"')}
            <datalist id="delivery-places">${places.filter(place=>place!=='Любая территория').map(place=>`<option value="${clean(place)}"></option>`).join('')}</datalist>
            ${field('origin','Откуда отгружают','Город или адрес склада')}
            ${field('method','Способ доставки','Например, транспортной компанией')}
            ${field('cost','Стоимость доставки','Например, 1 500 ₽ за рейс')}
            ${field('lead','Срок доставки','Например, до 2 дней после оплаты')}
            ${field('schedule','График доставки','Например, по будням')}
            <fieldset class="freeEntry"><legend>Бесплатная доставка от</legend><div><input name="freeValue" type="number" step="any" min="0" aria-label="Порог бесплатной доставки"><select name="freeUnit" aria-label="Единица порога">${opts([['₽','₽'],['кг','кг'],['т','т']],'₽')}</select></div></fieldset>
            <label class="field"><span>Самовывоз</span><select name="pickupState">${opts([['','Не указано'],['yes','Есть'],['no','Нет']],'')}</select></label>
            ${field('freeCondition','Условие бесплатной доставки','Например, в пределах города','disabled')}
            ${field('pickupInfo','Условия самовывоза','Адрес или часы выдачи','disabled')}
          </div></details>
          <div class="entryError" role="alert"></div>
          <footer><button type="submit" class="gb primary">Добавить в подборку</button>${button('cancelEntry','Отмена','textBtn')}</footer>
        </form></div>`;
    }
    function saveEntry(form,data){
      const value=key=>String(data.get(key)||'').trim();
      const error=(field,msg)=>{
        form.querySelector('.entryError').textContent=msg;
        form.elements[field].focus();
      };
      const category=value('entryCategory');
      const name=value('supplierName'), contact=value('contact');
      let source='';
      if(!name)return error('supplierName','Введите название поставщика.');
      if(value('source')){
        try{
          const url=new URL(value('source'));
          if(!['http:','https:'].includes(url.protocol) || url.username || url.password)throw Error();
          source=url.href;
        }catch{return error('source','Введите ссылку на публичную страницу с http:// или https://.');}
      }
      if(companies.some(c=>c.category===category && normalized(c.name)===normalized(name) && (c.originUrl||'')===source && normalized(c.contact||'')===normalized(contact)))return error('supplierName','Такая запись уже есть в этой категории.');
      const zone=value('destination').replace(/\s+/g,' ');
      const destination=places.find(place=>normalized(place)===normalized(zone)) || zone;
      if(destination==='Любая территория'){
        form.querySelector('.entryDelivery').open=true;
        return error('destination','Укажите территорию поставщика или оставьте поле пустым.');
      }
      const lane={zones:destination?[destination]:[],cost:value('cost'),lead:value('lead'),schedule:value('schedule')};
      if(value('freeValue'))lane.free={value:Number(value('freeValue')),unit:value('freeUnit'),condition:value('freeCondition')};
      const shipping={destination,origin:value('origin'),method:value('method'),lanes:[lane],
        pickup:value('pickupState')==='yes'?(value('pickupInfo') || 'Есть'):null,noPickup:value('pickupState')==='no'};
      if(destination && !places.includes(destination))places.splice(places.length-1,0,destination);
      const id='manual-'+(companies.length+1);
      companies.push({id, name, category, item:category, initials:[...name][0].toLocaleUpperCase('ru'),
        contact, originUrl:source, sources:source?[{label:'Страница, указанная закупщиком',url:source}]:[],
        cities:[], area:[], shipping, pack:unknown, docs:'unknown', docsText:unknown});
      state.picked.add(id);
      state.filters=emptyFilters();filterDraft=null;state.filterOpen=false;state.scope='picked';
      state.origin='results';state.detail=id;state.page='detail';draw('[data-focus]');
    }
    let previewTrigger=null;
    const preview=document.createElement('div');
    preview.className='deliveryPreview';preview.id='route-delivery-preview';
    preview.setAttribute('popover','manual');preview.setAttribute('role','tooltip');
    function hidePreview(){
      if(!previewTrigger)return;
      previewTrigger.removeAttribute('aria-describedby');previewTrigger=null;
      preview.hidePopover();
    }
    function showPreview(trigger){
      if(!preview.showPopover || trigger===previewTrigger)return;
      hidePreview();previewTrigger=trigger;
      const c=byId(trigger.dataset.id);
      const facts=deliveryFacts(c).filter(([,v])=>v!==unknown);
      preview.innerHTML=`<strong>${clean(c.name)}</strong>${facts.length?factList(facts):'<p>Сведения о доставке пока отсутствуют.</p>'}${c.checked?'':'<small>Сведения внесены вручную</small>'}`;
      trigger.setAttribute('aria-describedby',preview.id);preview.showPopover();
      const anchor=trigger.getBoundingClientRect(),box=preview.getBoundingClientRect();
      preview.style.left=Math.max(6,Math.min(anchor.left,innerWidth-box.width-6))+'px';
      const above=anchor.top-box.height;
      preview.style.top=Math.max(4,anchor.bottom+box.height>innerHeight && above>=0?above:Math.min(anchor.bottom,innerHeight-box.height-4))+'px';
    }
    if(route){
      stage.addEventListener('pointerover',e=>{
        const trigger=e.target.closest('[data-go=deliveryDetails]');
        if(trigger && e.pointerType==='mouse')showPreview(trigger);
      });
      stage.addEventListener('focusin',e=>{if(e.target.matches('[data-go=deliveryDetails]') && e.target.matches(':focus-visible'))showPreview(e.target);});
      const leave=e=>{
        if(!previewTrigger || !(previewTrigger.contains(e.target) || preview.contains(e.target)))return;
        if(!preview.contains(e.relatedTarget) && !previewTrigger.contains(e.relatedTarget))hidePreview();
      };
      stage.addEventListener('pointerout',leave);stage.addEventListener('focusout',leave);
      window.addEventListener('resize',hidePreview);
      window.addEventListener('scroll',e=>{if(e.target!==preview)hidePreview();},true);
      document.addEventListener('keydown',e=>{if(e.key==='Escape' && previewTrigger){e.preventDefault();e.stopPropagation();hidePreview();}},true);
    }
    function draw(focus=''){
      hidePreview();
      stage.innerHTML=mast()+(state.page==='candidate'?entryPage():state.page==='start'?marketStart():state.page==='detail'?details():state.page==='compare'?comparison():resultsPage());
      if(route){
        if(state.page==='results')stage.insertAdjacentHTML('beforeend',categoryDialog());
        stage.append(preview);
      }
      if(window.lucide)window.lucide.createIcons({attrs:{width:18,height:18}});
      if(focus){const el=stage.querySelector(focus);if(el){el.focus({preventScroll:true});const box=el.getBoundingClientRect();if(box.top<0||box.top>innerHeight-60)el.scrollIntoView({block:'nearest'});}}
    }
    function search(){
      filterDraft=null;
      state.appliedCat=state.cat;state.appliedLoc=state.loc;state.page='results';state.scope='results';state.filterOpen=false;state.filters=emptyFilters();draw('[data-focus]');
    }
    stage.addEventListener('change',e=>{
      if(e.target.name==='contactStage'){
        const field=e.target;
        contacts.set(field.dataset.id,field.value);
        field.dataset.stage=field.value;
        if(state.page==='results' && state.filters.contact)draw('[data-go=filters]');
      }
      if(e.target.name==='pickupState')e.target.form.elements.pickupInfo.disabled=e.target.value!=='yes';
      if(e.target.name==='category')state.cat=e.target.value;
      if(e.target.name==='place'){state.loc=e.target.value;if(state.page==='start')draw('[name=place]');}
    });
    stage.addEventListener('input',e=>{
      if(!route)return;
      if(e.target.name==='freeValue')e.target.form.elements.freeCondition.disabled=e.target.value==='';
      if(e.target.name==='note')noteDrafts.set(state.detail,e.target.value);
      if(e.target.closest('[data-filters]'))filterDraft=Object.fromEntries(new FormData(e.target.form));
    });
    stage.addEventListener('keydown',e=>{
      if(e.target.closest('.categoryDialog'))return;
      if(e.key==='Escape' && route && state.page==='results' && state.filterOpen){
        e.preventDefault();state.filterOpen=false;draw('[data-go=filters]');
      }
    });
    function applyForm(form){
      if(form.matches('[data-add-category]')){saveCategory(form);return;}
      const data=new FormData(form);
      if(form.matches('[data-entry]')){saveEntry(form,data);return;}
      if(form.matches('[data-search]')){search();return;}
      if(form.matches('[data-filters]')){for(const key of Object.keys(state.filters))state.filters[key]=String(data.get(key)??'');filterDraft=null;state.filterOpen=false;draw('[data-go=filters]');return;}
      if(form.matches('[data-note]')){
        const msg=String(data.get('note')).trim();
        if(!msg){form.elements.note.focus();return;}
        const c=byId(state.detail);notes.set(c.id,[...globalsNotes(c),msg]);noteDrafts.delete(c.id);draw('[name=note]');
      }
    }
    stage.addEventListener('submit',e=>{e.preventDefault();applyForm(e.target);});
    stage.addEventListener('click',e=>{
      // Встраиваемый просмотр разрешает локальные действия, но блокирует отправку форм.
      const submitter=e.target.closest('button[type=submit]');
      if(submitter){e.preventDefault();if(submitter.form.reportValidity())applyForm(submitter.form);return;}
      const b=e.target.closest('button[data-go]');if(!b)return;
      const id=b.dataset.id;
      const action=b.dataset.go;
      if(action==='addCategory'){
        const dialog=stage.querySelector('.categoryDialog');
        const form=dialog.querySelector('form');
        form.reset();form.querySelector('[role=alert]').textContent='';
        form.elements.categoryName.removeAttribute('aria-invalid');
        hidePreview();dialog.showModal();return;
      }
      if(action==='cancelCategory'){b.closest('dialog').close();return;}
      if(action==='deliveryDetails'){
        state.origin='delivery';state.page='detail';state.detail=id;draw('[data-delivery-title]');
        stage.querySelector('[data-delivery-title]').scrollIntoView({block:'start'});return;
      }
      if(action==='candidate'){state.page='candidate';draw('[name=supplierName]');return;}
      if(action==='cancelEntry'){
        state.page='results';draw('[data-go=candidate]');return;
      }
      if(action==='home'){if(mode==='market'){state.page='start';draw('[data-focus]');}else search();return;}
      if(action==='category'){state.cat=b.dataset.name;if(mode==='desk')search();else draw('[data-go=category][aria-pressed=true]');return;}
      if(action==='open'||action==='comments'){state.origin=state.page;state.page='detail';state.detail=id;draw(action==='comments'?'[name=note]':'[data-focus]');return;}
      if(action==='back'){state.page=state.origin==='compare'&&result().length>=2?'compare':'results';
        draw(state.origin==='delivery' && result().some(c=>c.id===state.detail)?`[data-go=deliveryDetails][data-id="${state.detail}"]`:'[data-focus]');return;}
      if(action==='pick'){
        if(state.picked.has(id))state.picked.delete(id);else state.picked.add(id);
        draw(`[data-go=pick][data-id="${id}"]`);return;
      }
      if(action==='picked'&&state.page==='compare'){state.page='results';draw('[data-focus]');return;}
      if(action==='picked'||action==='results'){
        filterDraft=null;
        state.page='results';state.scope=action==='picked'?'picked':'results';state.filterOpen=false;state.filters=emptyFilters();draw('[data-focus]');return;
      }
      if(action==='compare'&&result().length>=2){state.page='compare';draw('[data-focus]');return;}
      if(action==='removeCriterion'){state.filters[b.dataset.key]='';if(filterDraft)filterDraft[b.dataset.key]='';draw('[data-go=filters]');return;}
      if(action==='quickShip'){state.filters.delivery=state.filters.delivery===b.dataset.value?'':b.dataset.value;if(filterDraft)filterDraft.delivery=state.filters.delivery;draw(`[data-go=quickShip][data-value="${b.dataset.value}"]`);return;}
      if(action==='filters'||action==='closeFilters'){state.filterOpen=action==='filters'&&!state.filterOpen;draw(state.filterOpen?'[name=delivery]':'[data-go=filters]');return;}
      if(action==='resetFilters'){state.filters=emptyFilters();filterDraft=null;state.filterOpen=false;draw('[data-go=filters]');return;}
      if(action==='refresh'){
        const cid=state.detail,n=(state.attempts.get(cid)||0)+1;state.attempts.set(cid,n);
        state.feedback.set(cid,!byId(cid).checked?'Имитация проверки. Сведения ожидают подтверждения.':cid==='zerno'&&n===1?'Имитация сбоя источника. Прежние данные сохранены. Можно повторить.':'Проверка в макете завершена.');draw('[data-go=refresh]');
      }
    });
    draw();
    if(window.Tweak){const palette={accent:mode==='market'?'#ffba92':mode==='desk'?'#aab7ff':'#154e51'};const t=new Tweak({container:stage,onChange:()=>stage.style.setProperty('--accent',palette.accent)});t.addColorPicker(palette,'accent',{label:'Цвет основного действия',reference:'--accent'});}
  });
})();
