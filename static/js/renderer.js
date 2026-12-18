let spec,fields=[],page=1,sort=[],conditions=[],seq=0
function run(reset=true,dropdowns=[]){
  if(reset)page=1
  worker.postMessage({kind:'query',id:++seq,report:spec.report,filters:[...spec.filters,...conditions],sort,page,size:spec.pagination.pageSize,dropdowns})
}
function button(label,handler,disabled=false,cls=''){
  const b=el('button',label,cls)
  b.type='button'
  b.disabled=disabled
  b.onclick=handler
  return b
}
function render(next){
  const same=spec&&JSON.stringify(spec.searchFields)===JSON.stringify(next.searchFields)
  spec=next
  const st=spec.style
  $('view').className=st.theme+(st.striped?' striped':'')+(st.bordered?' bordered':'')+(st.sticky?' sticky':'')
  const css=$('view').style
  css.setProperty('--height',(st.rowHeight||({compact:32,normal:42,loose:54}[st.density]||42))+'px')
  css.setProperty('--head',st.headerColor||'')
  css.setProperty('--head-text',st.headerColor?(parseInt(st.headerColor.slice(3,5),16)>145?'#13243b':'white'):'')
  $('title').textContent=spec.title
  $('summary').textContent=(spec.report?spec.report.groupBy.length+spec.report.metrics.length:spec.columns.length)+' 个展示字段  ·  '+spec.searchFields.length+' 个搜索项  ·  每页 '+spec.pagination.pageSize+' 条'+spec.filters.map(f=>'  ·  固定条件 '+f.field+' '+({eq:'=',ne:'≠',gt:'>',gte:'≥',lt:'<',lte:'≤',contains:'包含'}[f.op])+' '+f.value).join('')
  const form=$('search')
  form.style.gridTemplateColumns='repeat('+st.perRow+',minmax(0,1fr))'
  form.hidden=!spec.searchFields.length
  sort=initialOrder()
  const dropdowns=[]
  if(!same){
    form.replaceChildren()
    conditions=[]
    const groups=spec.searchFields.map(s=>{
      const label=el('label',s.label||s.field)
      const wrap=el('div')
      if(s.width)wrap.style.maxWidth=s.width+'px'
      const inputs=[]
      const range=s.operator==='between'
      for(let i=0;i<(range?2:1);i++){
        const input=el(s.component==='select'?'select':'input')
        if(s.component==='select'){
          dropdowns.push(s.field)
          input.add(new Option('全部',''))
          input.dataset.field=s.field
        }else{
          input.type=s.component==='dateRange'?'date':range?'number':'text'
          input.step='any'
          input.placeholder=range?(i?'最大值':'最小值'):s.placeholder||'请输入'+(s.label||s.field)
        }
        if(i)wrap.append('至')
        inputs.push(input)
        wrap.append(input)
      }
      label.append(wrap)
      form.append(label)
      return {s,inputs}
    })
    const actions=el('div')
    actions.append(el('button','查询','primary'),button('重置',()=>{form.reset();conditions=[];sort=initialOrder();run()}))
    form.append(actions)
    form.onsubmit=e=>{
      e.preventDefault()
      conditions=[]
      for(const {s,inputs} of groups)inputs.forEach((input,i)=>{
        if(input.value!=='')conditions.push({field:s.field,op:inputs.length===2?(i?'lte':'gte'):s.operator,value:input.value})
      })
      run()
    }
  }
  $('view').hidden=false
  $('empty').hidden=true
  controls()
  run(true,dropdowns)
}
function formatValue(v,c){
  if(v==null)return '—'
  if(typeof v==='boolean')return v?'是':'否'
  if(typeof v==='number'&&(c.decimals!=null||c.thousands||c.currency)){
    return (c.currency||'')+v.toLocaleString('zh-CN',{useGrouping:c.thousands,minimumFractionDigits:c.decimals??0,maximumFractionDigits:c.decimals??15})
  }
  if(c.dateFormat&&c.dateFormat!=='YYYY-MM-DD'&&/^\d{4}-\d\d-\d\d$/.test(v)){
    const [y,m,d]=v.split('-')
    return c.dateFormat.replace('YYYY',y).replace('MM',m).replace('DD',d)
  }
  return v
}
function display({rows,total,options,id,summary}){
  if(id!==seq)return
  for(const [key,list] of options){
    const input=[...$('search').querySelectorAll('select')].find(s=>s.dataset.field===key)
    for(const item of list)input.add(new Option(typeof item==='boolean'?(item?'是':'否'):item,item))
  }
  const tr=el('tr')
  const columns=drawReport(summary,total)
  const indices=columns.map((c,j)=>{
    const th=el('th')
    const dir=sort.find(s=>s.field===c.field)?.direction
    th.append(button((c.label||c.field)+(dir==='asc'?' ↑':dir==='desc'?' ↓':' ↕'),()=>{
      sort=[{field:c.field,direction:dir==='asc'?'desc':'asc'}]
      run()
    }))
    th.style.textAlign=c.align
    if(c.width)th.style.minWidth=th.style.width=c.width+'px'
    tr.append(th)
    return spec.report?j:fields.findIndex(f=>f.name===c.field)
  })
  document.querySelector('thead').replaceChildren(tr)
  const tbody=document.querySelector('tbody')
  tbody.replaceChildren()
  for(const row of rows){
    const r=tbody.insertRow()
    columns.forEach((c,i)=>{
      const td=r.insertCell(),v=row[indices[i]]
      const value=el('span',formatValue(v,c))
      td.style.textAlign=c.align
      const rule=c.rules?.find(t=>passes(v,t))
      if(rule){
        value.style.color=rule.color
        if(rule.badge){
          value.className='badge'
          value.style.backgroundColor=rule.color+'1a'
        }
      }
      td.append(value)
    })
  }
  $('none').hidden=!!total
  $('scroll').scrollTop=0
  const last=Math.max(1,Math.ceil(total/spec.pagination.pageSize))
  const nav=el('div')
  const go=n=>()=>{page=n;run(false)}
  nav.append(button('‹',go(page-1),page===1))
  for(let i=1;i<=last;i++){
    if(i===1||i===last||Math.abs(i-page)<=2)nav.append(button(i,go(i),page===i,page===i?'selected':''))
    else if(i===2||i===last-1)nav.append('…')
  }
  nav.append(button('›',go(page+1),page===last))
  $('pages').replaceChildren(el('span',(summary?summary.count+' 条明细 · '+total+' 组':'共 '+total+' 条')+' · 第 '+page+' / '+last+' 页'),nav)
}
